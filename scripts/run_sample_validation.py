"""全 A 股分层随机抽样的章节切分验收。

每个「板块 × 时期」格子按固定种子抽公司—年度，没有年报的候选记录后跳过。
每份年报跑一次切分，再用只看「第X节」标题的定位做交叉核对，并生成人工核对表。
原文 PDF 写到 --raw，不进入 git。

用法：python scripts/run_sample_validation.py --per-cell 25
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd

from filingtext import __version__
from filingtext.audit import _wilson
from filingtext.provenance import code_fingerprint, file_digest
from filingtext.sampling import candidate_order, cells, evaluate_document, load_frame
from filingtext.sources import (
    _acquire, _cninfo_session, _year_from_title, cninfo_pdf_url, filing_date_from_ms,
    filing_role_from_title, is_full_annual_title, list_cninfo_annual,
)
from filingtext.storage import atomic_json, atomic_write

ATTEMPT_COLUMNS = ["cell", "ticker", "fiscal_year", "outcome", "title", "source_url", "filing_date", "filing_role", "path", "tried_at"]


def _csv(path: Path, frame: pd.DataFrame) -> None:
    atomic_write(path, "\ufeff" + frame.to_csv(index=False))


def _read(path: Path, columns=None) -> pd.DataFrame:
    if path.is_file():
        return pd.read_csv(path, dtype=str).fillna("")
    return pd.DataFrame(columns=columns or [])


def _frame(out: Path) -> pd.DataFrame:
    path = out / "frame.csv"
    if path.is_file():
        return pd.read_csv(path, dtype=str).fillna("")
    frame = load_frame()
    _csv(path, frame)
    return frame


def _choose(anns: list[dict], year: int) -> dict | None:
    keep = []
    for ann in anns:
        title = str(ann.get("announcementTitle") or "")
        if not is_full_annual_title(title) or not ann.get("adjunctUrl"):
            continue
        if (_year_from_title(title) or 0) != year:
            continue
        keep.append(ann)
    if not keep:
        return None
    keep.sort(key=lambda a: (filing_role_from_title(str(a.get("announcementTitle"))) != "initial", a.get("announcementTime") or 0))
    return keep[0]


def fetch(out: Path, raw: Path, frame: pd.DataFrame, args) -> pd.DataFrame:
    attempts_path = out / "attempts.csv"
    attempts = _read(attempts_path, ATTEMPT_COLUMNS)
    tried = {(r["cell"], r["ticker"], r["fiscal_year"]) for r in attempts.to_dict("records")}
    org = dict(zip(frame["code"], frame["orgId"]))
    names = dict(zip(frame["code"], frame["zwjc"]))
    session = _cninfo_session()
    rows = attempts.to_dict("records")
    for board, lo, hi in cells(args.start, args.end):
        cell = f"{board}|{lo}-{hi}"
        accepted = sum(1 for r in rows if r["cell"] == cell and r["outcome"] == "accepted")
        for code, year in candidate_order(frame, board, lo, hi, args.seed):
            if accepted >= args.per_cell:
                break
            if (cell, code, str(year)) in tried:
                continue
            record = {"cell": cell, "ticker": code, "fiscal_year": str(year), "outcome": "", "title": "", "source_url": "",
                      "filing_date": "", "filing_role": "", "path": "", "tried_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            try:
                ann = _choose(list_cninfo_annual(code, org[code], year, year, session), year)
                if ann is None:
                    record["outcome"] = "no_report"
                else:
                    url = cninfo_pdf_url(ann["adjunctUrl"])
                    suffix = Path(ann["adjunctUrl"]).suffix.lower() or ".pdf"
                    title = str(ann.get("announcementTitle"))
                    role = filing_role_from_title(title)
                    date = filing_date_from_ms(ann.get("announcementTime"))
                    dest = raw / f"{code}_{year}_annual_{role}_{date}{suffix}"
                    record.update({"title": title, "source_url": url, "filing_date": date, "filing_role": role, "path": dest.name})
                    if suffix != ".pdf":
                        record["outcome"] = "not_pdf"
                    else:
                        _acquire(session, url, dest)
                        record["outcome"] = "accepted"
                        accepted += 1
                        time.sleep(0.4)
            except Exception as exc:
                record["outcome"] = f"error: {type(exc).__name__}: {exc}"[:200]
            rows.append(record)
            tried.add((cell, code, str(year)))
            _csv(attempts_path, pd.DataFrame(rows, columns=ATTEMPT_COLUMNS))
            print(f"{cell} {accepted}/{args.per_cell} {code} {year} {record['outcome'][:60]}", flush=True)
            time.sleep(0.3)
            if args.limit and sum(r["outcome"] == "accepted" for r in rows) >= args.limit:
                return pd.DataFrame(rows, columns=ATTEMPT_COLUMNS)
    return pd.DataFrame(rows, columns=ATTEMPT_COLUMNS)


def evaluate(out: Path, raw: Path, attempts: pd.DataFrame, frame: pd.DataFrame, workers: int, force: bool) -> pd.DataFrame:
    report_path = out / "sample_report.csv"
    old = _read(report_path)
    done = {r["sample_id"]: r for r in old.to_dict("records")} if not old.empty else {}
    fingerprint = code_fingerprint()
    names = dict(zip(frame["code"], frame["zwjc"]))
    jobs = []
    accepted = attempts[attempts["outcome"] == "accepted"]
    for item in accepted.to_dict("records"):
        board, period = item["cell"].split("|")
        sample_id = f"{item['ticker']}_{item['fiscal_year']}"
        path = raw / item["path"]
        previous = done.get(sample_id)
        if (not force and previous and previous.get("code_sha256") == fingerprint
                and path.is_file() and previous.get("source_sha256") == file_digest(path)):
            continue
        jobs.append({**item, "sample_id": sample_id, "board": board, "period": period,
                     "firm_name": names.get(item["ticker"], ""), "path": str(path)})
    print(f"解析 {len(jobs)} 份（已有 {len(done)} 份）", flush=True)
    keep = {f"{r['ticker']}_{r['fiscal_year']}" for r in accepted.to_dict("records")}
    done = {k: v for k, v in done.items() if k in keep}
    with ProcessPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(evaluate_document, job): job for job in jobs}
        for index, future in enumerate(as_completed(futures), start=1):
            job = futures[future]
            try:
                row = future.result()
            except Exception as exc:
                row = {**{k: job.get(k, "") for k in ("sample_id", "board", "period", "ticker", "firm_name", "fiscal_year",
                                                       "filing_date", "filing_role", "source_url", "path")},
                       "status": "parse_fail", "error": f"{type(exc).__name__}: {exc}"[:300], "code_sha256": fingerprint}
            row["path"] = Path(row.get("path", "")).name
            done[row["sample_id"]] = row
            print(f"{index}/{len(jobs)} {row['sample_id']} {row.get('status')} agree={row.get('agree')}", flush=True)
            if index % 10 == 0 or index == len(jobs):
                _csv(report_path, pd.DataFrame(list(done.values())).sort_values("sample_id"))
    report = pd.DataFrame(list(done.values()))
    if not report.empty:
        report = report.sort_values(["board", "period", "sample_id"]).reset_index(drop=True)
        _csv(report_path, report)
    return report


def _rate(part: pd.Series) -> dict:
    values = pd.to_numeric(part, errors="coerce").dropna()
    n, k = int(len(values)), int(values.sum())
    ci = _wilson(k, n)
    return {"n": n, "k": k, "rate": round(k / n, 4) if n else None, "ci95": [round(x, 4) for x in ci] if ci else None}


def summarize(out: Path, report: pd.DataFrame, attempts: pd.DataFrame, args) -> dict:
    def block(part: pd.DataFrame) -> dict:
        return {
            "n_reports": int(len(part)),
            "parse_fail": int((part["status"] == "parse_fail").sum()),
            "mda_found": _rate(part["mda_found"]),
            "risk_found": _rate(part["risk_found"]),
            "risk_confirmed_absent": int((part["risk_status"] == "absent").sum()) if "risk_status" in part else 0,
            "heading_check_agree": _rate(part["agree"]),
            "heading_check_unavailable": int((part["agree"].astype(str) == "").sum()),
            "heading_check_method": part["check_method"].value_counts().to_dict() if "check_method" in part else {},
        }

    summary = {
        "app_version": __version__,
        "code_sha256": code_fingerprint(),
        "frame_sha256": file_digest(out / "frame.csv"),
        "seed": args.seed, "years": [args.start, args.end], "per_cell": args.per_cell,
        "design": "板块 × 时期等量分层；格内按固定种子打乱全部公司—年度，没有年报的候选跳过。名单为巨潮当前 A 股，不含已退市公司。",
        "note": "heading_check_agree 是与独立标题定位的一致率，不是准确率。准确率要用人工核对表计算（scripts/score_sample_review.py）。",
        "attempts": attempts["outcome"].str.replace(r"^error:.*", "error", regex=True).value_counts().to_dict(),
        "overall": block(report),
        "by_board": {key: block(part) for key, part in report.groupby("board")},
        "by_period": {key: block(part) for key, part in report.groupby("period")},
        "by_cell": {f"{b}|{p}": block(part) for (b, p), part in report.groupby(["board", "period"])},
    }
    atomic_json(out / "summary.json", summary)
    return summary


def review_sheet(out: Path, report: pd.DataFrame) -> None:
    path = out / "review_sheet.csv"
    filled = _read(path)
    keep_cols = ["reviewer", "true_mda_start", "true_mda_end", "mda_correct", "review_notes"]
    previous = {r["sample_id"]: r for r in filled.to_dict("records")} if not filled.empty else {}
    rows = []
    for r in report.to_dict("records"):
        page = str(r.get("mda_page_start") or r.get("check_start") or "1")
        priority = 0 if str(r.get("agree")) == "0" or r.get("status") != "ok" else (1 if str(r.get("agree")) == "" else 2)
        row = {
            "priority": priority, "sample_id": r["sample_id"], "board": r["board"], "period": r["period"],
            "ticker": r["ticker"], "firm_name": r.get("firm_name", ""), "fiscal_year": r["fiscal_year"],
            "status": r.get("status", ""), "pdf_link": f"{r.get('source_url', '')}#page={page}",
            "parser_mda_start": r.get("mda_page_start", ""), "parser_mda_end": r.get("mda_page_end", ""),
            "parser_header": r.get("mda_header", ""), "check_mda_start": r.get("check_start", ""),
            "check_mda_end": r.get("check_end", ""), "check_title": r.get("check_title", ""),
            "check_next_title": r.get("check_next_title", ""), "agree": r.get("agree", ""),
        }
        row.update({key: previous.get(r["sample_id"], {}).get(key, "") for key in keep_cols})
        rows.append(row)
    sheet = pd.DataFrame(rows).sort_values(["priority", "board", "period", "sample_id"])
    _csv(path, sheet)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "validation" / "sample_v1")
    parser.add_argument("--raw", type=Path, default=ROOT / "data" / "validation" / "sample_raw")
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--start", type=int, default=2010)
    parser.add_argument("--end", type=int, default=2024)
    parser.add_argument("--per-cell", type=int, default=25)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--limit", type=int, default=0, help="试跑：累计接受这么多份后停止抓取")
    parser.add_argument("--offline", action="store_true", help="不抓取，只解析已有原文")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    args.raw.mkdir(parents=True, exist_ok=True)
    frame = _frame(args.out)
    attempts = _read(args.out / "attempts.csv", ATTEMPT_COLUMNS) if args.offline else fetch(args.out, args.raw, frame, args)
    report = evaluate(args.out, args.raw, attempts, frame, args.workers, args.force)
    if report.empty:
        raise SystemExit("没有可解析的样本")
    summary = summarize(args.out, report, attempts, args)
    review_sheet(args.out, report)
    print(json.dumps(summary["overall"], ensure_ascii=False))
    print(args.out)


if __name__ == "__main__":
    main()
