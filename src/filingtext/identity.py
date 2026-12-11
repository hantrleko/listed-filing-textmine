"""报告期、披露版本和历史可见性的统一身份规则。"""

from __future__ import annotations

import hashlib
import re
from datetime import date


def iso_date(value) -> str:
    raw = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        return ""


def fiscal_period(report_date: str, form: str, year_end: str = "1231") -> tuple[int | None, int | None]:
    day = iso_date(report_date)
    if not day:
        return None, None
    stamp = date.fromisoformat(day)
    if form.upper().replace("/A", "") in {"ANNUAL", "10-K", "10K"}:
        return stamp.year, 4
    end = re.sub(r"\D", "", year_end or "1231")
    month = int(end[:2]) if len(end) == 4 and 1 <= int(end[:2]) <= 12 else 12
    quarter = ((stamp.month - month - 1) % 12) // 3 + 1
    year = stamp.year + int(stamp.month > month)
    return year, quarter


def enrich_identity(meta: dict) -> dict:
    row = dict(meta)
    for key in ("report_type", "form", "report_date", "fiscal_year", "fiscal_quarter", "filing_role", "accession", "filing_date", "available_date", "source_sha1"):
        if str(row.get(key)) in {"nan", "<NA>", "NaT", "None"}:
            row[key] = None
    kind = str(row.get("report_type") or row.get("form") or "annual").upper()
    family = kind.replace("/A", "").replace("-", "")
    annual = family in {"ANNUAL", "10K"}
    report_date = iso_date(row.get("report_date"))
    year = row.get("fiscal_year")
    if year not in ("", None):
        year = int(year)
    if not report_date and annual and year:
        report_date = f"{year}-12-31"
    inferred_year, quarter = fiscal_period(report_date, kind, str(row.get("fiscal_year_end") or "1231"))
    row["fiscal_year"] = year or inferred_year
    raw_quarter = row.get("fiscal_quarter") or (4 if annual else quarter)
    row["fiscal_quarter"] = int(raw_quarter) if raw_quarter else None
    row["report_date"] = report_date
    row["report_family"] = family
    row["filing_role"] = row.get("filing_role") or ("restated" if "/A" in kind else "initial")
    row["accession"] = str(row.get("accession") or "")
    period = report_date or f"{row.get('fiscal_year') or 'NA'}Q{row.get('fiscal_quarter') or 'NA'}"
    row["report_id"] = f"{row.get('market', '')}_{row.get('ticker', '')}_{period}_{family}"
    version = row["accession"] or "|".join(str(value or "") for value in (
        row.get("filing_date") or row.get("available_date"), row["filing_role"], row.get("source_sha1"),
    ))
    row["version_id"] = hashlib.sha256(f"{row['report_id']}|{version}".encode()).hexdigest()[:20]
    return row


def section_key(row: dict) -> tuple:
    identity = enrich_identity(row)
    return identity["report_id"], identity["version_id"], row.get("section")


def series_key(row: dict) -> tuple:
    identity = enrich_identity(row)
    return (
        row.get("market"), row.get("ticker"), row.get("section"),
        identity["report_family"], identity["fiscal_quarter"],
    )


def available_key(row: dict) -> str:
    day = iso_date(row.get("available_date")) or iso_date(row.get("filing_date"))
    if day:
        return day
    year = row.get("fiscal_year")
    return f"{int(year) + 1:04d}-12-31" if year else "9999-12-31"


def select_versions(frame, view: str = "all", as_of: str | None = None):
    if view not in {"all", "initial", "latest"}:
        raise ValueError("view 必须为 all、initial 或 latest")
    data = frame.copy()
    if as_of:
        day = iso_date(as_of)
        if not day:
            raise ValueError("as_of 必须是 YYYY-MM-DD")
        data = data[(data["available_date"] != "") & (data["available_date"] <= day)]
    if view == "all" or data.empty:
        return data
    data = data.sort_values(["available_date", "filing_role", "accession", "version_id"], kind="stable")
    if view == "initial":
        data = data[data["filing_role"] == "initial"]
    versions = data.drop_duplicates("report_id", keep="first" if view == "initial" else "last")
    return data[data["version_id"].isin(versions["version_id"])]
