"""用当前代码重跑 45 份验收集并更新 validation_report.csv（仅 MD&A 指标列，兼容旧表头）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd

from filingtext import __version__
from filingtext.cohort import cohort_jobs
from filingtext.lexicon import DICTIONARY_VERSION
from filingtext.pipeline import run

RAW = ROOT / "data" / "validation" / "raw"
OUT = ROOT / "data" / "validation" / "output"
TEXT = ROOT / "data" / "validation" / "text"
REPORT = ROOT / "data" / "validation" / "validation_report.csv"


def main() -> None:
    global RAW, OUT, TEXT, REPORT
    import argparse
    from filingtext.provenance import code_fingerprint, dictionary_fingerprint, file_digest
    from filingtext.storage import atomic_write

    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--raw", type=Path, default=RAW)
    parser.add_argument("--output", type=Path, default=OUT)
    parser.add_argument("--text", type=Path, default=TEXT)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    RAW, OUT, TEXT, REPORT = args.raw, args.output, args.text, args.report
    print(f"开始离线验收：{RAW}，workers={args.workers}", flush=True)
    paths = run(RAW, OUT, text_dir=TEXT, workers=max(1, args.workers), manifest=RAW / "manifest.csv", force=args.force,
                on_event=lambda event: print(f"{event['stage']} {event['detail']}", flush=True))
    frame = pd.read_parquet(paths["parquet"])
    industry = {job["ticker"]: job["industry"] for job in cohort_jobs()}
    rows = []
    for job in cohort_jobs():
        mda = frame[(frame["ticker"] == job["ticker"]) & (frame["fiscal_year"] == job["fiscal_year"]) & (frame["section"] == "mda")]
        risk = frame[(frame["ticker"] == job["ticker"]) & (frame["fiscal_year"] == job["fiscal_year"]) & (frame["section"] == "risk")]
        if "filing_role" in mda:
            mda = mda[mda["filing_role"] == "initial"].sort_values("available_date")
            risk = risk[risk["filing_role"] == "initial"].sort_values("available_date")
        m = mda.iloc[0] if len(mda) else None
        r = risk[risk["version_id"] == m["version_id"]].iloc[0] if m is not None and len(risk[risk["version_id"] == m["version_id"]]) else None
        status = "ok" if m is not None and int(m["found"]) == 1 else "section_missing"
        rows.append(
            {
                "industry": industry.get(job["ticker"], ""),
                "firm_name": job["firm_name"],
                "stkcd": job["ticker"],
                "fiscal_year": job["fiscal_year"],
                "status": status,
                "error": "" if status == "ok" else "未切出足够长的 MD&A",
                "filing_date": m["filing_date"] if m is not None else "",
                "source_url": m["source_url"] if m is not None else "",
                "exchange": m["exchange"] if m is not None else "",
                "fetched_at": m["fetched_at"] if m is not None else "",
                "mda_found": int(m["found"]) if m is not None else 0,
                "risk_found": int(r["found"]) if r is not None else 0,
                "mda_comparable": int(m["comparable"]) if m is not None else 0,
                "risk_comparable": int(r["comparable"]) if r is not None else 0,
                "quality_flags_mda": m["quality_flags"] if m is not None else "",
                "quality_flags_risk": r["quality_flags"] if r is not None else "",
                "section_status_mda": m.get("section_status", "") if m is not None else "",
                "section_status_risk": r.get("section_status", "") if r is not None else "",
                "section_title_mda": m.get("section_title", "") if m is not None else "",
                "section_title_risk": r.get("section_title", "") if r is not None else "",
                "match_method_mda": m.get("match_method", "") if m is not None else "",
                "match_method_risk": r.get("match_method", "") if r is not None else "",
                "page_start": m["page_start"] if m is not None else "",
                "page_end": m["page_end"] if m is not None else "",
                "risk_page_start": r["page_start"] if r is not None else "",
                "risk_page_end": r["page_end"] if r is not None else "",
                "n_tokens": m["n_tokens"] if m is not None else "",
                "risk_n_tokens": r["n_tokens"] if r is not None else "",
                "n_dropped_lines": m["n_dropped_lines"] if m is not None else "",
                "dictionary_version": DICTIONARY_VERSION,
                "app_version": __version__,
                "run_id": paths.get("run_id", ""),
                "code_sha256": code_fingerprint(),
                "dictionary_sha256": dictionary_fingerprint(),
                "source_sha256": file_digest(m["source_path"]) if m is not None and Path(m["source_path"]).is_file() else "",
            }
        )
    atomic_write(REPORT, "\ufeff" + pd.DataFrame(rows).to_csv(index=False))
    print("wrote", REPORT, "run", paths.get("run_id"))


if __name__ == "__main__":
    main()
