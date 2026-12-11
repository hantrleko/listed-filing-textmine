"""跑跨行业验收集。每份年报都留一行，失败不跳过。

用法：python scripts/run_validation.py
原文 PDF 写到 data/validation/raw，不进入 git。
"""

from __future__ import annotations

import sys
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd

from filingtext import __version__
from filingtext.cohort import cohort_jobs
from filingtext.features import evidence_sentences
from filingtext.lexicon import DICTIONARY_VERSION
from filingtext.parse_job import parse_path
from filingtext.sources import download_cninfo
from filingtext.provenance import code_fingerprint, dictionary_fingerprint, file_digest
from filingtext.storage import atomic_write

RAW = ROOT / "data" / "validation" / "raw"
REPORT = ROOT / "data" / "validation" / "validation_report.csv"

COLUMNS = [
    "industry",
    "firm_name",
    "stkcd",
    "fiscal_year",
    "status",
    "error",
    "filing_date",
    "source_url",
    "exchange",
    "fetched_at",
    "mda_found",
    "page_start",
    "page_end",
    "n_chars",
    "n_tokens",
    "n_dropped_lines",
    "esg_count",
    "esg_per_k",
    "esg_per_char_k",
    "digital_count",
    "digital_per_k",
    "digital_per_char_k",
    "geopol_count",
    "geopol_per_k",
    "geopol_per_char_k",
    "dictionary_version",
    "app_version",
    "code_sha256",
    "dictionary_sha256",
    "source_sha256",
    "risk_found",
    "risk_page_start",
    "risk_page_end",
    "mda_comparable",
    "risk_comparable",
    "section_status_mda",
    "section_status_risk",
    "quality_flags_mda",
    "quality_flags_risk",
]


def _blank(job: dict, status: str, error: str = "") -> dict:
    row = {column: "" for column in COLUMNS}
    row.update(
        {
            "industry": job["industry"],
            "firm_name": job["firm_name"],
            "stkcd": job["ticker"],
            "fiscal_year": job["fiscal_year"],
            "status": status,
            "error": error,
            "mda_found": 0,
            "dictionary_version": DICTIONARY_VERSION,
            "app_version": __version__,
            "code_sha256": code_fingerprint(),
            "dictionary_sha256": dictionary_fingerprint(),
        }
    )
    return row


def _manifest_row(ticker: str, year: int) -> dict:
    path = RAW / "manifest.csv"
    if not path.exists():
        return {}
    table = pd.read_csv(path, dtype=str).fillna("")
    hit = table[(table["ticker"] == ticker) & (table["fiscal_year"] == str(year))]
    if hit.empty:
        return {}
    if "filing_role" in hit:
        initial = hit[hit["filing_role"] != "restated"]
        if not initial.empty:
            hit = initial
    return hit.sort_values("filing_date", kind="stable").iloc[0].to_dict()


def validate_job(job: dict, offline: bool = False) -> dict:
    ticker = job["ticker"]
    year = int(job["fiscal_year"])
    dest = RAW / f"{ticker}_{year}_annual.pdf"
    meta = _manifest_row(ticker, year)
    if meta.get("path"):
        candidate = Path(meta["path"])
        dest = candidate if candidate.is_absolute() else RAW / candidate
    try:
        if not dest.exists():
            if offline:
                return _blank(job, "not_found", "离线验收未找到原文")
            saved = download_cninfo([ticker], year, year, RAW)
            if not saved and not dest.exists():
                return _blank(job, "not_found", "巨潮未返回该年全文年报")
    except Exception as exc:
        return _blank(job, "download_fail", f"{type(exc).__name__}: {exc}")
    meta = _manifest_row(ticker, year)
    if meta.get("path"):
        candidate = Path(meta["path"])
        dest = candidate if candidate.is_absolute() else RAW / candidate
    if not dest.exists():
        return _blank(job, "not_found", "下载后文件不存在")
    try:
        parsed = parse_path(
            {
                "path": str(dest),
                "market": "CN",
                "ticker": ticker,
                "firm_name": meta.get("firm_name") or job["firm_name"],
                "fiscal_year": year,
                "report_type": "annual",
                "filing_date": meta.get("filing_date", ""),
                "source_url": meta.get("source_url", ""),
                "exchange": meta.get("exchange", ""),
                "fetched_at": meta.get("fetched_at", ""),
                "sections": ["mda", "risk"],
            }
        )
    except Exception as exc:
        row = _blank(job, "parse_fail", f"{type(exc).__name__}: {exc}")
        row["source_url"] = meta.get("source_url", "")
        row["filing_date"] = meta.get("filing_date", "")
        return row
    section = next((item for item in parsed if item.get("section") == "mda"), None)
    if section is None:
        return _blank(job, "parse_fail", "解析结果里没有 mda 行")
    row = _blank(job, "ok" if section.get("found") else "section_missing", section.get("error") or "")
    if not section.get("found"):
        row["status"] = "section_missing"
        row["error"] = row["error"] or "未切出足够长的 MD&A"
    row.update(
        {
            "firm_name": section.get("firm_name") or job["firm_name"],
            "stkcd": section.get("stkcd") or ticker,
            "filing_date": section.get("filing_date") or meta.get("filing_date", ""),
            "source_url": section.get("source_url") or meta.get("source_url", ""),
            "exchange": section.get("exchange") or meta.get("exchange", ""),
            "fetched_at": section.get("fetched_at") or meta.get("fetched_at", ""),
            "mda_found": int(section.get("found") or 0),
            "page_start": section.get("page_start") or "",
            "page_end": section.get("page_end") or "",
            "n_chars": section.get("n_chars") if section.get("found") else "",
            "n_tokens": section.get("n_tokens") if section.get("found") else "",
            "n_dropped_lines": section.get("n_dropped_lines") or 0,
            "esg_count": section.get("esg_count") if section.get("found") else "",
            "esg_per_k": section.get("esg_per_k") if section.get("found") else "",
            "esg_per_char_k": section.get("esg_per_char_k") if section.get("found") else "",
            "digital_count": section.get("digital_count") if section.get("found") else "",
            "digital_per_k": section.get("digital_per_k") if section.get("found") else "",
            "digital_per_char_k": section.get("digital_per_char_k") if section.get("found") else "",
            "geopol_count": section.get("geopol_count") if section.get("found") else "",
            "geopol_per_k": section.get("geopol_per_k") if section.get("found") else "",
            "geopol_per_char_k": section.get("geopol_per_char_k") if section.get("found") else "",
            "source_sha256": file_digest(dest),
            "mda_comparable": section.get("comparable", 0),
            "section_status_mda": section.get("section_status", ""),
            "quality_flags_mda": section.get("quality_flags", ""),
        }
    )
    risk = next((item for item in parsed if item.get("section") == "risk"), {})
    row.update({
        "risk_found": risk.get("found", 0),
        "risk_page_start": risk.get("page_start") or "",
        "risk_page_end": risk.get("page_end") or "",
        "risk_comparable": risk.get("comparable", 0),
        "section_status_risk": risk.get("section_status", ""),
        "quality_flags_risk": risk.get("quality_flags", ""),
    })
    if section.get("found"):
        evidence = evidence_sentences(
            section.get("section_text") or "",
            section.get("section_raw") or "",
            ["绿色", "碳", "数字化", "人工智能", "关税", "制裁"],
            "zh",
            limit=1,
        )
        if evidence and not evidence[0].get("page") and row["page_start"]:
            row["error"] = row["error"]
    return row


def main() -> None:
    global RAW, REPORT
    parser = argparse.ArgumentParser(description="版本和原文指纹绑定的验收")
    parser.add_argument("--raw", type=Path, default=RAW)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    RAW, REPORT = args.raw, args.report
    RAW.mkdir(parents=True, exist_ok=True)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    jobs = cohort_jobs()[:args.limit or None]
    done = {}
    if REPORT.exists():
        old = pd.read_csv(REPORT, dtype=str).fillna("")
        for item in old.to_dict("records"):
            done[(item["stkcd"], item["fiscal_year"])] = item
    rows = []
    for index, job in enumerate(jobs, start=1):
        key = (job["ticker"], str(job["fiscal_year"]))
        previous = done.get(key)
        meta = _manifest_row(job["ticker"], int(job["fiscal_year"]))
        source = Path(meta.get("path") or f"{job['ticker']}_{job['fiscal_year']}_annual.pdf")
        if not source.is_absolute():
            source = RAW / source
        fresh = (
            previous and previous.get("status") == "ok"
            and previous.get("code_sha256") == code_fingerprint()
            and previous.get("dictionary_sha256") == dictionary_fingerprint()
            and source.is_file() and previous.get("source_sha256") == file_digest(source)
        )
        if not args.force and fresh:
            print(f"{index}/{len(jobs)} skip {job['ticker']} {job['fiscal_year']}", flush=True)
            rows.append(previous)
            continue
        print(f"{index}/{len(jobs)} {job['industry']} {job['firm_name']} {job['fiscal_year']}", flush=True)
        row = validate_job(job, offline=args.offline)
        rows.append(row)
        print(f"  {row['status']} {row['error'][:120]}", flush=True)
        merged = dict(done)
        merged.update({(str(item["stkcd"]), str(item["fiscal_year"])): item for item in rows})
        atomic_write(REPORT, "\ufeff" + pd.DataFrame(list(merged.values()), columns=COLUMNS).to_csv(index=False))
    frame = pd.read_csv(REPORT, dtype=str).fillna("")
    frame["status"] = frame["status"].astype(str)
    failures = frame[frame["status"] != "ok"]
    failures.to_csv(REPORT.with_name("validation_failures.csv"), index=False, encoding="utf-8-sig")
    current = frame["code_sha256"].eq(code_fingerprint()) & frame["dictionary_sha256"].eq(dictionary_fingerprint())
    print(f"current ok {int((current & frame['status'].eq('ok')).sum())} / {int(current.sum())}; total saved {len(frame)}", flush=True)
    print(REPORT, flush=True)


if __name__ == "__main__":
    main()
