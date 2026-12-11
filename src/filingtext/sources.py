"""巨潮资讯年报与 SEC EDGAR 10-K/10-Q 抓取。

EDGAR 要求调用方设置 EDGAR_USER_AGENT，且其中包含联系邮箱。
"""

from __future__ import annotations

import time
import hashlib
import json
import os
import tempfile
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from filingtext.identity import fiscal_period
from filingtext.provenance import file_digest
from filingtext.storage import atomic_json, atomic_write, file_lock

from filingtext.config import (
    CNINFO_QUERY_URL,
    CNINFO_SEARCH_URL,
    CNINFO_STATIC,
    SEC_ARCHIVES,
    SEC_SUBMISSIONS,
    SEC_TICKERS,
    edgar_user_agent,
)


def cninfo_column(code: str) -> str:
    code = code.strip()
    if code.startswith("6"):
        return "sse"
    if code.startswith(("4", "8", "92")):
        return "bj"
    return "szse"


def filing_role_from_title(title: str) -> str:
    """修订稿不能覆盖首次披露，否则事件研究的可用日会被改掉。"""
    if any(key in title for key in ("修订", "更新后", "更正后")):
        return "restated"
    return "initial"


def is_full_annual_title(title: str) -> bool:
    if any(bad in title for bad in ("摘要", "英文", "取消", "更正公告", "修订说明")):
        return False
    return "年度报告" in title


def cninfo_pdf_url(adjunct_url: str) -> str:
    return CNINFO_STATIC + adjunct_url.lstrip("/")


def edgar_filing_url(cik: str, accession: str, filename: str) -> str:
    return SEC_ARCHIVES.format(
        cik=str(int(str(cik).lstrip("0") or "0")),
        accession=accession.replace("-", ""),
        filename=filename,
    )


def _cninfo_session() -> requests.Session:
    session = requests.Session()
    _configure_retries(session)
    session.headers.update(
        {
            "User-Agent": "listed-filing-textmine research",
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": "http://www.cninfo.com.cn",
            "Referer": "http://www.cninfo.com.cn/",
        }
    )
    return session


def _edgar_session() -> requests.Session:
    session = requests.Session()
    _configure_retries(session)
    session.headers.update(
        {
            "User-Agent": edgar_user_agent(),
            "Accept": "application/json, text/html, */*",
        }
    )
    return session


def _configure_retries(session: requests.Session) -> None:
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504],
                  allowed_methods={"GET", "POST"}, respect_retry_after_header=True)
    for scheme in ("http://", "https://"):
        session.mount(scheme, HTTPAdapter(max_retries=retry))


def search_cninfo_org(code: str, session: requests.Session | None = None) -> dict:
    session = session or _cninfo_session()
    response = session.post(
        CNINFO_SEARCH_URL,
        data={"keyWord": code, "maxNum": "10"},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    rows = payload if isinstance(payload, list) else payload.get("keyBoardList") or []
    target = code.zfill(6) if code.isdigit() else code
    for row in rows:
        if str(row.get("code", "")).zfill(6) == target or str(row.get("code")) == code:
            return row
    raise LookupError(f"巨潮资讯未找到证券代码 {code}")


def annual_announcement_window(start: int, end: int) -> str:
    """A 股年报在财政年度的次年 1–4 月披露，查询用公告日。"""
    return f"{int(start) + 1}-01-01~{int(end) + 1}-08-31"


def list_cninfo_annual(
    code: str,
    org_id: str,
    start: int,
    end: int,
    session: requests.Session | None = None,
) -> list[dict]:
    session = session or _cninfo_session()
    found: list[dict] = []
    page = 1
    while page <= 20:
        payload = {
            "pageNum": str(page),
            "pageSize": "30",
            "column": cninfo_column(code),
            "tabName": "fulltext",
            "plate": "",
            "stock": f"{code},{org_id}",
            "searchkey": "",
            "secid": "",
            "category": "category_ndbg_szsh;",
            "trade": "",
            "seDate": annual_announcement_window(start, end),
            "sortName": "announcementTime",
            "sortType": "desc",
            "isHLtitle": "true",
        }
        response = session.post(CNINFO_QUERY_URL, data=payload, timeout=30)
        response.raise_for_status()
        data = response.json()
        anns = data.get("announcements") or []
        found.extend(anns)
        if len(anns) < 30 or not data.get("hasMore", False):
            break
        page += 1
        time.sleep(0.4)
    return found


def _emit(on_event, stage: str, detail: str, state: str = "run") -> None:
    if on_event:
        on_event({"stage": stage, "detail": detail, "state": state})


def download_cninfo(
    codes: list[str],
    start: int,
    end: int,
    out_dir: str | Path,
    on_event=None,
) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    session = _cninfo_session()
    saved: list[Path] = []
    for code in codes:
        code = code.strip()
        if not code:
            continue
        _emit(on_event, "查找公告", code)
        try:
            org = search_cninfo_org(code, session)
            org_id = org.get("orgId") or ""
            name = org.get("zwjc") or ""
            anns = list_cninfo_annual(code, org_id, start, end, session)
        except Exception as exc:
            _emit(on_event, "查找公告", f"{code}：{exc}", "fail")
            continue
        _emit(on_event, "查找公告", f"{code} {name}，{len(anns)} 条", "ok")
        for ann in anns:
            title = str(ann.get("announcementTitle") or "")
            if not is_full_annual_title(title):
                continue
            year = _year_from_title(title) or _year_from_ms(ann.get("announcementTime"))
            if year is None or year < start or year > end:
                continue
            adjunct = ann.get("adjunctUrl") or ""
            if not adjunct:
                continue
            role = filing_role_from_title(title)
            url = cninfo_pdf_url(adjunct)
            stamp = filing_date_from_ms(ann.get("announcementTime"))
            version = hashlib.sha256(url.encode()).hexdigest()[:12]
            dest = out / f"{code}_{year}_annual_{role}_{stamp}_{version}.pdf"
            try:
                _acquire(session, url, dest, on_event)
            except Exception as exc:
                _emit(on_event, "下载", f"{dest.name}：{exc}", "fail")
                continue
            saved.append(dest)
            _emit(on_event, "下载", dest.name, "ok")
            _append_manifest(
                out,
                {
                    "path": dest.name,
                    "market": "CN",
                    "ticker": code,
                    "firm_name": name,
                    "fiscal_year": year,
                    "report_type": "annual",
                    "filing_date": filing_date_from_ms(ann.get("announcementTime")),
                    "source_url": cninfo_pdf_url(adjunct),
                    "exchange": exchange_for_code(code, "CN"),
                    "filing_role": role,
                    "report_date": f"{year}-12-31",
                    "fiscal_quarter": 4,
                    "source_sha1": _sha1(dest),
                    "fetched_at": _now_iso(),
                    "data_version": "",
                },
            )
            time.sleep(0.5)
    return saved


def lookup_cik(ticker: str, session: requests.Session | None = None) -> str:
    session = session or _edgar_session()
    response = session.get(SEC_TICKERS, timeout=30)
    response.raise_for_status()
    data = response.json()
    rows = data.values() if isinstance(data, dict) else data
    for row in rows:
        if str(row.get("ticker", "")).upper() == ticker.upper():
            return str(row["cik_str"]).zfill(10)
    raise LookupError(f"SEC 未找到 ticker {ticker}")


def download_edgar(
    tickers: list[str],
    ciks: list[str],
    start: int,
    end: int,
    out_dir: str | Path,
    forms: list[str] | None = None,
    include_amendments: bool = False,
    on_event=None,
) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    session = _edgar_session()
    want = {f.upper() for f in (forms or ["10-K"])}
    saved: list[Path] = []
    pairs: list[tuple[str, str]] = []
    for cik in ciks:
        if cik.strip():
            pairs.append(("", str(cik).zfill(10)))
    for ticker in tickers:
        if not ticker.strip():
            continue
        _emit(on_event, "查找公告", ticker.strip().upper())
        try:
            pairs.append((ticker.strip().upper(), lookup_cik(ticker.strip(), session)))
            _emit(on_event, "查找公告", ticker.strip().upper(), "ok")
        except Exception as exc:
            _emit(on_event, "查找公告", f"{ticker}：{exc}", "fail")
        time.sleep(0.2)
    for ticker, cik in pairs:
        url = SEC_SUBMISSIONS.format(cik=cik)
        response = session.get(url, timeout=60)
        response.raise_for_status()
        payload = response.json()
        firm = payload.get("name") or ticker or cik
        batches = [payload["filings"]["recent"]]
        for archive in payload["filings"].get("files", []):
            first = str(archive.get("filingFrom") or "")[:4]
            last = str(archive.get("filingTo") or "")[:4]
            if first.isdigit() and int(first) > end + 1:
                continue
            if last.isdigit() and int(last) < start:
                continue
            history = session.get(SEC_SUBMISSIONS.format(cik=cik).rsplit("/", 1)[0] + "/" + Path(archive["name"]).name, timeout=60)
            history.raise_for_status()
            batches.append(history.json())
            time.sleep(0.25)
        recent = {key: [value for batch in batches for value in batch.get(key, [])]
                  for key in ("form", "reportDate", "filingDate", "accessionNumber", "primaryDocument")}
        seen_accessions = set()
        for idx, form in enumerate(recent["form"]):
            form = str(form).upper()
            if form not in want and not (include_amendments and form.endswith("/A") and form[:-2] in want):
                continue
            if form.endswith("/A") and not include_amendments:
                continue
            report_date = recent["reportDate"][idx] or recent["filingDate"][idx]
            year, quarter = fiscal_period(report_date, form, payload.get("fiscalYearEnd") or "1231")
            if year is None or year < start or year > end:
                continue
            accession = recent["accessionNumber"][idx]
            if accession in seen_accessions:
                continue
            seen_accessions.add(accession)
            primary = recent["primaryDocument"][idx]
            file_url = edgar_filing_url(cik, accession, primary)
            ext = Path(primary).suffix.lower() or ".htm"
            label = ticker or cik
            kind = form.replace("-", "").replace("/", "")
            dest = out / f"{label}_{year}_{kind}_{report_date}_{accession}{ext}"
            try:
                _acquire(session, file_url, dest, on_event)
            except Exception as exc:
                _emit(on_event, "下载", f"{dest.name}：{exc}", "fail")
                continue
            saved.append(dest)
            _emit(on_event, "下载", dest.name, "ok")
            _append_manifest(
                out,
                {
                    "path": dest.name,
                    "market": "US",
                    "ticker": label,
                    "firm_name": firm,
                    "fiscal_year": year,
                    "report_type": form,
                    "report_date": str(report_date),
                    "fiscal_quarter": quarter,
                    "fiscal_year_end": payload.get("fiscalYearEnd") or "1231",
                    "accession": accession,
                    "filing_role": "restated" if form.endswith("/A") else "initial",
                    "cik": cik,
                    "source_sha1": _sha1(dest),
                    "filing_date": str(recent["filingDate"][idx] or ""),
                    "source_url": file_url,
                    "exchange": "SEC",
                    "fetched_at": _now_iso(),
                    "data_version": "",
                },
            )
            time.sleep(0.25)
    return saved


def exchange_for_code(code: str, market: str = "CN") -> str:
    if market.upper() == "US":
        return "SEC"
    code = str(code).strip()
    if code.startswith("6"):
        return "上交所"
    if code.startswith(("4", "8", "92")):
        return "北交所"
    return "深交所"


def filing_date_from_ms(value: object) -> str:
    if value is None or value == "":
        return ""
    try:
        from datetime import datetime, timezone

        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError, OSError):
        return ""


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _year_from_title(title: str) -> int | None:
    import re

    matched = re.search(r"(20\d{2}|19\d{2})", title)
    return int(matched.group(1)) if matched else None


def _year_from_ms(value: object) -> int | None:
    if value is None:
        return None
    try:
        from datetime import datetime, timezone

        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc).year
    except (TypeError, ValueError, OSError):
        return None


def _acquire(session: requests.Session, url: str, dest: Path, on_event=None) -> str:
    from filingtext.originals import remember_original, restore_original

    with file_lock(dest.with_name(dest.name + ".lock")):
        receipt = dest.with_name(dest.name + ".download.json")
        try:
            meta = json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        if dest.is_file() and meta.get("url") == url and meta.get("sha256") == file_digest(dest):
            return "exists"
        if restore_original(url, dest):
            state = "cached"
        else:
            _emit(on_event, "下载", dest.name)
            _stream(session, url, dest)
            state = "downloaded"
        remember_original(dest, url)
        atomic_json(receipt, {"url": url, "sha256": file_digest(dest)})
        return state


def _stream(session: requests.Session, url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(3):
        fd, name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".part", dir=dest.parent)
        try:
            received = 0
            with os.fdopen(fd, "wb") as handle, session.get(url, timeout=90, stream=True) as response:
                response.raise_for_status()
                for chunk in response.iter_content(chunk_size=1024 * 64):
                    if chunk:
                        handle.write(chunk)
                        received += len(chunk)
                length = response.headers.get("Content-Length")
                if not received or (length and not response.headers.get("Content-Encoding") and received != int(length)):
                    raise requests.ConnectionError("下载为空或长度不完整")
                handle.flush()
                os.fsync(handle.fileno())
            if dest.suffix.lower() == ".pdf":
                with Path(name).open("rb") as handle:
                    if not handle.read(1024).lstrip().startswith(b"%PDF-"):
                        raise ValueError("返回的内容不是 PDF")
                    handle.seek(max(0, received - 2048))
                    if b"%%EOF" not in handle.read():
                        raise requests.ConnectionError("PDF 缺少结束标记")
            elif dest.suffix.lower() in {".htm", ".html"}:
                import re
                with Path(name).open("rb") as handle:
                    if not re.search(br"<(?:html|body|document|!doctype)\b", handle.read(8192), re.I):
                        raise ValueError("返回的内容不是 HTML/SEC 文件")
            os.replace(name, dest)
            return
        except (requests.RequestException, ValueError):
            if attempt == 2:
                raise
            time.sleep(0.5 * (2 ** attempt))
        finally:
            Path(name).unlink(missing_ok=True)


def _sha1(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _append_manifest(out: Path, row: dict) -> None:
    import pandas as pd

    path = out / "manifest.csv"
    fields = [
        "path",
        "market",
        "ticker",
        "firm_name",
        "fiscal_year",
        "report_type",
        "filing_date",
        "source_url",
        "exchange",
        "fetched_at",
        "data_version",
        "report_date",
        "fiscal_quarter",
        "fiscal_year_end",
        "accession",
        "filing_role",
        "cik",
        "source_sha1",
    ]
    with file_lock(out / "manifest.lock"):
        rows = pd.read_csv(path, dtype=str).fillna("").to_dict("records") if path.exists() else []
        payload = {field: "" for field in fields}
        payload.update({key: "" if value is None else str(value) for key, value in row.items() if key in fields})
        rows = [item for item in rows if item.get("path") != payload["path"]]
        rows.append(payload)
        atomic_write(path, "\ufeff" + pd.DataFrame(rows, columns=fields).fillna("").to_csv(index=False))
