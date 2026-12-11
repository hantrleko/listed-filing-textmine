import json
import time
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import requests

from filingtext import jobs, originals, sources
from filingtext.storage import atomic_json


def submission():
    return {
        "name": "Test", "fiscalYearEnd": "0930",
        "filings": {"recent": {
            "form": ["10-Q"] * 3, "reportDate": ["2024-06-29", "2024-03-30", "2023-12-30"],
            "filingDate": ["2024-08-01", "2024-05-01", "2024-02-01"],
            "accessionNumber": ["a3", "a2", "a1"], "primaryDocument": ["q3.htm", "q2.htm", "q1.htm"],
        }, "files": []},
    }


class Response:
    def __init__(self, payload=None, chunks=(), headers=None):
        self.payload, self.chunks, self.headers = payload, chunks, headers or {}

    def json(self):
        return self.payload

    def raise_for_status(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_content(self, **kwargs):
        for item in self.chunks:
            if isinstance(item, Exception):
                raise item
            yield item


def test_three_quarters_and_repeat_download_are_idempotent(tmp_path, monkeypatch):
    session = SimpleNamespace(get=lambda *args, **kwargs: Response(submission()))
    monkeypatch.setattr(sources, "_edgar_session", lambda: session)
    monkeypatch.setattr(originals, "ORIGINAL_DIR", tmp_path / "cache")
    monkeypatch.setattr(sources.time, "sleep", lambda _: None)
    downloads = []

    def stream(session, url, dest):
        downloads.append(url)
        dest.write_text("<html>Quarterly report</html>")

    monkeypatch.setattr(sources, "_stream", stream)
    first = sources.download_edgar([], ["123"], 2024, 2024, tmp_path / "raw", forms=["10-Q"])
    again = sources.download_edgar([], ["123"], 2024, 2024, tmp_path / "raw", forms=["10-Q"])
    assert first == again and len(first) == 3 and len(downloads) == 3
    table = pd.read_csv(tmp_path / "raw" / "manifest.csv")
    assert len(table) == 3
    assert set(table.fiscal_quarter) == {1, 2, 3}
    assert set(table.fiscal_year) == {2024}
    assert set(table.filing_role) == {"initial"}
    assert table.accession.nunique() == 3


def test_sec_archives_and_amendments_are_included(tmp_path, monkeypatch):
    payload = submission()
    payload["filings"]["recent"] = {key: [] for key in payload["filings"]["recent"]}
    payload["filings"]["files"] = [{"name": "history.json", "filingFrom": "2024-01-01", "filingTo": "2024-12-31"}]
    archive = {key: value[:1] for key, value in submission()["filings"]["recent"].items()}
    archive["form"] = ["10-Q/A"]
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        return Response(archive if url.endswith("history.json") else payload)

    monkeypatch.setattr(sources, "_edgar_session", lambda: SimpleNamespace(get=get))
    monkeypatch.setattr(sources, "_stream", lambda session, url, dest: dest.write_text("<html>Amended report</html>"))
    monkeypatch.setattr(sources.time, "sleep", lambda _: None)
    monkeypatch.setattr(originals, "ORIGINAL_DIR", tmp_path / "cache")
    result = sources.download_edgar([], ["123"], 2024, 2024, tmp_path / "raw", forms=["10-Q"], include_amendments=True)
    assert len(result) == 1
    assert any(url.endswith("/history.json") for url in calls)
    assert pd.read_csv(tmp_path / "raw" / "manifest.csv").filing_role.tolist() == ["restated"]


def test_failed_stream_does_not_replace_valid_file(tmp_path, monkeypatch):
    dest = tmp_path / "report.htm"
    dest.write_bytes(b"previous complete file")
    monkeypatch.setattr(sources.time, "sleep", lambda _: None)
    session = SimpleNamespace(get=lambda *args, **kwargs: Response(chunks=[b"partial", requests.ConnectionError("interrupted")]))
    with pytest.raises(requests.ConnectionError):
        sources._stream(session, "https://example.test/report", dest)
    assert dest.read_bytes() == b"previous complete file"
    assert not list(tmp_path.glob("*.part"))


def test_length_mismatch_is_not_committed(tmp_path, monkeypatch):
    dest = tmp_path / "report.htm"
    monkeypatch.setattr(sources.time, "sleep", lambda _: None)
    session = SimpleNamespace(get=lambda *args, **kwargs: Response(chunks=[b"short"], headers={"Content-Length": "200"}))
    with pytest.raises(requests.ConnectionError):
        sources._stream(session, "https://example.test/report", dest)
    assert not dest.exists()


def test_corrupt_original_cache_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(originals, "ORIGINAL_DIR", tmp_path / "cache")
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.4 original")
    digest = originals.remember_original(source, "https://example.test/report.pdf")
    (originals.ORIGINAL_DIR / f"{digest}.pdf").write_bytes(b"corrupted")
    assert not originals.restore_original("https://example.test/report.pdf", tmp_path / "again.pdf")


def test_wrong_cninfo_code_is_not_silently_substituted():
    session = SimpleNamespace(post=lambda *args, **kwargs: Response([{"code": "600519", "orgId": "other"}]))
    with pytest.raises(LookupError):
        sources.search_cninfo_org("999999", session)


def test_task_cancel_resume_and_stale_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "JOB_DIR", tmp_path)
    spec = {"market": "CN", "codes": "600519", "start": 2023, "end": 2023}
    job_id = jobs.create_job(spec)
    with pytest.raises(RuntimeError, match="已有"):
        jobs.create_job(spec)
    jobs.cancel_job(job_id)
    assert jobs.execute(job_id)["status"] == "cancelled"
    resumed = jobs.resume_job(job_id)
    assert resumed != job_id
    stale = jobs.read_job(resumed)
    stale["heartbeat"] = time.time() - 301
    atomic_json(tmp_path / f"{resumed}.json", stale)
    assert jobs.active_job() is None
    assert jobs.read_job(resumed)["status"] == "interrupted"
    assert not any("edgar_contact" in row for row in (jobs.read_job(job_id)["spec"], jobs.read_job(resumed)["spec"]))


def test_task_events_ignore_incomplete_last_line(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "JOB_DIR", tmp_path)
    job_id = jobs.create_job({"market": "CN"})
    (tmp_path / f"{job_id}.jsonl").write_text(json.dumps({"state": "ok"}) + '\n{"state":')
    assert jobs.read_events(job_id) == [{"state": "ok"}]


def test_upload_keeps_conflicting_original_and_rejects_bad_codes(tmp_path, monkeypatch):
    from filingtext import workspace

    monkeypatch.setattr(jobs, "JOB_DIR", tmp_path / "jobs")
    monkeypatch.setattr(workspace, "WORKSPACE_RAW", tmp_path / "workspace" / "raw")
    original = workspace.save_upload("600519_2023_annual.txt", b"first")
    second = workspace.save_upload("600519_2023_annual.txt", b"second")
    assert original != second
    assert original.read_bytes() == b"first"
    assert second.read_bytes() == b"second"
    with pytest.raises(ValueError):
        workspace.parse_codes("../not-a-code")
    jobs.create_job({"market": "CN"})
    with pytest.raises(RuntimeError, match="后台任务"):
        workspace.reset_workspace()
    assert original.exists()
