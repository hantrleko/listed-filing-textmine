import copy

import pandas as pd
import pytest

from filingtext.features import apply_corpus
from filingtext.identity import enrich_identity, fiscal_period
from filingtext.panel import to_factor, to_frame
from filingtext.parse_job import _base_record, _empty_scores, parse_text
from filingtext.quality import apply_yoy_quality


def row(year, *, counts=None, date="", kind="10-K", period="", quarter=None, role="initial"):
    counts = counts or {"alpha": 800, "beta": 200}
    record = _base_record({
        "market": "US", "ticker": "TEST", "fiscal_year": year, "report_type": kind,
        "filing_date": date, "available_date": date, "report_date": period,
        "fiscal_quarter": quarter, "filing_role": role,
    }, "mda", 1, "")
    record.update(_empty_scores())
    record.update(found=1, comparable=1, n_chars=sum(counts.values()) * 10,
                  n_tokens=sum(counts.values()), token_counts=counts, term_hits={},
                  section_text="A sufficiently long sentence about revenue.")
    return record


def test_future_text_does_not_change_any_historical_feature():
    original = [row(2022, date="2023-03-01"), row(2023, counts={"alpha": 200, "beta": 800}, date="2024-03-01")]
    prefix = copy.deepcopy(original)
    extended = copy.deepcopy(original) + [row(2024, counts={"alpha": 10000}, date="2025-03-01")]
    for records in (prefix, extended):
        apply_yoy_quality(records)
        apply_corpus(records)
    for before, after in zip(prefix, extended):
        for key in ("comparable", "yoy_similarity", "yoy_jaccard", "disclosure_drift", "new_sentence_share", "digital_tfidf"):
            assert before.get(key) == after.get(key), key
    descriptive = copy.deepcopy(original) + [row(2024, counts={"alpha": 10000}, date="2025-03-01")]
    apply_corpus(descriptive, mode="descriptive")
    assert descriptive[1]["disclosure_drift"] != prefix[1]["disclosure_drift"]


def test_future_long_report_does_not_disqualify_the_past():
    rows = [row(2022, counts={"alpha": 800}), row(2023), row(2024, counts={"alpha": 10000})]
    apply_yoy_quality(rows)
    assert rows[0]["comparable"] == 1


def test_versions_and_quarters_survive_factor_export():
    rows = [
        row(2023, date="2024-03-01"),
        row(2023, date="2024-06-01", role="restated", counts={"alpha": 2000}),
        row(2024, date="2024-05-01", kind="10-Q", period="2024-03-31", quarter=1),
        row(2024, date="2024-08-01", kind="10-Q", period="2024-06-30", quarter=2),
        row(2024, date="2024-11-01", kind="10-Q", period="2024-09-30", quarter=3),
    ]
    apply_corpus(rows)
    assert all(r["is_duplicate"] == 0 for r in rows)
    frame = to_frame(rows)
    factor = to_factor(frame)
    assert len(factor) == 5
    assert set(factor.loc[factor.report_family == "10Q", "fiscal_quarter"]) == {1, 2, 3}
    assert len(to_factor(frame, view="initial")) == 4
    latest = to_factor(frame, view="latest", as_of="2024-04-01")
    assert latest.available_date.tolist() == ["2024-03-01"]
    assert to_factor(frame, view="latest").query("report_family == '10K'").available_date.tolist() == ["2024-06-01"]
    assert not factor.duplicated(["report_id", "version_id"]).any()


def test_quarter_yoy_matches_same_quarter_and_known_version():
    rows = [
        row(2023, kind="10-Q", period="2023-03-31", quarter=1, date="2023-05-01"),
        row(2023, kind="10-Q", period="2023-06-30", quarter=2, date="2023-08-01"),
        row(2024, kind="10-Q", period="2024-03-31", quarter=1, date="2024-05-01"),
        row(2023, kind="10-Q", period="2023-03-31", quarter=1, date="2024-06-01", role="restated", counts={"gamma": 2000}),
    ]
    apply_corpus(rows)
    assert rows[2]["yoy_similarity"] == pytest.approx(1)
    assert rows[1]["yoy_similarity"] is None


def test_non_calendar_fiscal_year_and_quarter():
    assert fiscal_period("2023-12-30", "10-Q", "0930") == (2024, 1)
    assert fiscal_period("2024-03-30", "10-Q", "0930") == (2024, 2)
    assert fiscal_period("2024-09-28", "10-K", "0930") == (2024, 4)


def test_manifest_period_reaches_real_parser():
    text = "FORM 10-Q\nItem 2. Management's Discussion and Analysis\n" + ("Revenue increased and operations remained strong. " * 20) + "\nItem 3. Quantitative and Qualitative Disclosures\n"
    records = parse_text(text, {
        "path": "TEST_2024_10Q.htm", "market": "US", "ticker": "TEST",
        "fiscal_year": 2024, "report_type": "10-Q", "report_date": "2023-12-30",
        "fiscal_year_end": "0930", "filing_date": "2024-02-01", "accession": "a1",
        "sections": ["mda"],
    })
    assert records[0]["found"] == 1
    assert records[0]["fiscal_quarter"] == 1
    assert records[0]["report_date"] == "2023-12-30"
    assert records[0]["accession"] == "a1"
    assert enrich_identity(records[0])["version_id"] == records[0]["version_id"]


def test_descriptive_data_is_rejected_by_backtest():
    from filingtext.factor_eval import attach_text

    with pytest.raises(ValueError, match="descriptive"):
        attach_text(pd.DataFrame({"ticker": ["TEST"], "date": ["2024-01-31"]}),
                    pd.DataFrame({"corpus_mode": ["descriptive"]}), [])
