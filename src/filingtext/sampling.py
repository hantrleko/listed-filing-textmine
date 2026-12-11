"""大样本切分验收：全 A 股抽样框、分层随机抽样，以及与切分规则无关的标题核对。"""

from __future__ import annotations

import random
import re

CNINFO_STOCK_LIST = "http://www.cninfo.com.cn/new/data/szse_stock.json"

PERIODS = ((2010, 2014), (2015, 2019), (2020, 2024))
BOARD_START = {"沪主板": 1990, "深主板": 1991, "创业板": 2009, "科创板": 2019, "北交所": 2021}

_NUM = "一二三四五六七八九十"
_BODY_HEADING = re.compile(rf"^\s*第\s*[{_NUM}]{{1,3}}\s*[节章]\s*(?P<title>[^\d.…·\u201c\u201d\x22\u300c\u300d。]{{2,24}}?)\s*$")
_MDA_TITLES = ("管理层讨论与分析", "经营情况讨论与分析")
_BOARD_TITLE = "董事会报告"


def board_for_code(code: str) -> str:
    code = str(code).strip()
    if code.startswith(("688", "689")):
        return "科创板"
    if code.startswith(("300", "301")):
        return "创业板"
    if code.startswith("6"):
        return "沪主板"
    if code.startswith(("4", "8", "92")):
        return "北交所"
    return "深主板"


def load_frame(session=None):
    """巨潮当前 A 股名单。已退市公司不在名单里，结论只适用于现存上市公司。"""
    import pandas as pd
    import requests

    session = session or requests.Session()
    response = session.get(CNINFO_STOCK_LIST, headers={"User-Agent": "listed-filing-textmine research"}, timeout=60)
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("stockList", payload) if isinstance(payload, dict) else payload
    frame = pd.DataFrame(rows)
    frame = frame[frame["category"] == "A股"][["code", "orgId", "zwjc"]].copy()
    frame["code"] = frame["code"].astype(str).str.zfill(6)
    frame["board"] = frame["code"].map(board_for_code)
    return frame.sort_values("code").reset_index(drop=True)


def cells(start: int, end: int) -> list[tuple[str, int, int]]:
    out = []
    for board, first in BOARD_START.items():
        for lo, hi in PERIODS:
            lo, hi = max(lo, start, first), min(hi, end)
            if lo <= hi:
                out.append((board, lo, hi))
    return out


def candidate_order(frame, board: str, lo: int, hi: int, seed: int) -> list[tuple[str, int]]:
    """一个格子里全部「公司 × 年度」的固定随机顺序。名单快照和种子不变，顺序就不变。"""
    codes = sorted(frame.loc[frame["board"] == board, "code"])
    pairs = [(code, year) for code in codes for year in range(lo, hi + 1)]
    random.Random(f"{seed}|{board}|{lo}|{hi}").shuffle(pairs)
    return pairs


def split_pages(text: str) -> list[tuple[int, list[str]]]:
    pages, number, lines = [], 0, []
    for line in text.splitlines():
        marker = re.fullmatch(r"\[\[PAGE:(\d+)\]\]", line.strip())
        if marker:
            if number or lines:
                pages.append((number, lines))
            number, lines = int(marker.group(1)), []
        else:
            lines.append(line.replace("[[TABLE]]", "").strip())
    if number or lines:
        pages.append((number, lines))
    return pages


def body_headings(text: str) -> list[tuple[int, str]]:
    """正文里的「第X节」标题。目录页（同页四个以上节标题）和带页码、点线的行不算。"""
    found = []
    for number, lines in split_pages(text):
        hits = [(number, m.group("title").strip()) for m in map(_BODY_HEADING.match, lines) if m]
        if len(hits) >= 4:
            continue
        found.extend(hits)
    return found


_OLD_TOP = re.compile(rf"^\s*[{_NUM}]{{1,2}}\s*[、.．]\s*(?P<title>[^\d…·]{{2,20}}?)\s*$")
_OLD_TOP_TITLES = (
    "重要提示", "公司基本情况", "公司简介", "会计数据", "股本变动", "董事、监事", "董事监事", "公司治理",
    "股东大会", "董事会报告", "监事会报告", "重要事项", "财务报告", "财务会计报告", "备查文件",
)


def old_headings(text: str) -> list[tuple[int, str]]:
    """2012 年以前的年报常用「八、董事会报告」做一级标题，只认这些固定章名。"""
    found = []
    for number, lines in split_pages(text):
        hits = []
        for line in lines:
            m = _OLD_TOP.match(line)
            if m and any(m.group("title").startswith(name) for name in _OLD_TOP_TITLES):
                hits.append((number, m.group("title").strip()))
        if len(hits) >= 4:
            continue
        found.extend(hits)
    return found


def locate_mda(text: str) -> dict:
    result = _locate(body_headings(text))
    if result["check_method"] == "none":
        result = _locate(old_headings(text))
        if result["check_method"] != "none":
            result["check_method"] = "old_heading"
    return result


def _locate(headings: list[tuple[int, str]]) -> dict:
    """只看「第X节」标题定位管理层讨论，用来交叉核对切分结果，不是金标准。"""
    index = next((i for i, (_, title) in enumerate(headings) if any(key in title for key in _MDA_TITLES)), None)
    method = "mda_heading"
    if index is None:
        index = next((i for i, (_, title) in enumerate(headings) if _BOARD_TITLE in title), None)
        method = "board_heading"
    if index is None:
        return {"check_start": None, "check_end": None, "check_title": "", "check_next_title": "", "check_method": "none"}
    page, title = headings[index]
    following = next(((p, t) for p, t in headings[index + 1:] if p >= page and t != title), None)
    return {
        "check_start": page,
        "check_end": following[0] if following else None,
        "check_title": title,
        "check_next_title": following[1] if following else "",
        "check_method": method,
    }


def prose_pages(text: str) -> set[int]:
    """有正文段落（非表格行、至少 10 个汉字）的页。结束页按最后一页正文计，纯表格页不算。"""
    found, number = set(), 0
    for line in text.splitlines():
        stripped = line.strip()
        marker = re.fullmatch(r"\[\[PAGE:(\d+)\]\]", stripped)
        if marker:
            number = int(marker.group(1))
        elif not stripped.startswith("[[TABLE]]") and len(re.findall(r"[\u4e00-\u9fff]", stripped)) >= 10:
            found.add(number)
    return found


def _tables_only_gap(got, expected_end, prose: set[int]) -> bool:
    try:
        last, nxt = int(float(got)), int(float(expected_end))
    except (TypeError, ValueError):
        return False
    return last < nxt and not any(page in prose for page in range(last + 1, nxt))


def _within(got, lo, hi, tolerance: int = 1) -> bool | None:
    if got in (None, "") or lo in (None, ""):
        return None
    try:
        value = float(got)
        return float(lo) - tolerance <= value and (hi in (None, "") or value <= float(hi) + tolerance)
    except (TypeError, ValueError):
        return None


def pages_agree(got, expected, tolerance: int = 1) -> bool | None:
    if expected in (None, "") or got in (None, ""):
        return None
    try:
        return abs(float(got) - float(expected)) <= tolerance
    except (TypeError, ValueError):
        return None


def evaluate_document(job: dict) -> dict:
    """解析一份抽样年报，并用独立的标题定位做交叉核对。放在模块里以便多进程调用。"""
    from filingtext import __version__
    from filingtext.clean import normalize
    from filingtext.extract import read_filing
    from filingtext.parse_job import parse_path
    from filingtext.provenance import code_fingerprint, file_digest

    row = {key: job.get(key, "") for key in (
        "sample_id", "board", "period", "ticker", "firm_name", "fiscal_year",
        "filing_date", "filing_role", "source_url", "path",
    )}
    row.update({"app_version": __version__, "code_sha256": code_fingerprint(), "source_sha256": file_digest(job["path"])})
    parsed = parse_path({
        "path": job["path"], "market": "CN", "ticker": job["ticker"], "firm_name": job.get("firm_name", ""),
        "fiscal_year": int(job["fiscal_year"]), "report_type": "annual", "filing_date": job.get("filing_date", ""),
        "source_url": job.get("source_url", ""), "filing_role": job.get("filing_role", ""), "sections": ["mda", "risk"],
    })
    mda = next((item for item in parsed if item.get("section") == "mda"), {})
    risk = next((item for item in parsed if item.get("section") == "risk"), {})
    error = mda.get("error") or ""
    row.update({
        "status": "parse_fail" if error else ("ok" if mda.get("found") else "section_missing"),
        "error": error,
        "mda_found": int(mda.get("found") or 0),
        "mda_page_start": mda.get("page_start") or "",
        "mda_page_end": mda.get("page_end") or "",
        "mda_header": (mda.get("section_header") or "")[:60],
        "mda_match_method": mda.get("match_method") or "",
        "mda_n_chars": mda.get("n_chars") or 0,
        "mda_comparable": mda.get("comparable", 0),
        "mda_quality_flags": mda.get("quality_flags") or "",
        "risk_found": int(risk.get("found") or 0),
        "risk_status": risk.get("section_status") or "",
        "risk_page_start": risk.get("page_start") or "",
        "risk_page_end": risk.get("page_end") or "",
        "risk_header": (risk.get("section_header") or "")[:60],
    })
    if error:
        row.update({"n_pages": "", "check_start": "", "check_end": "", "check_title": "", "check_next_title": "",
                    "check_method": "none", "start_agree": "", "end_agree": "", "agree": ""})
        return row
    text = normalize(read_filing(job["path"]))
    pages = split_pages(text)
    check = locate_mda(text)
    if check["check_method"] == "mda_heading":
        start_ok = pages_agree(row["mda_page_start"], check["check_start"])
        end_ok = pages_agree(row["mda_page_end"], check["check_end"])
        if end_ok is False and check["check_end"] and row["mda_page_end"] not in ("", None):
            # 下一节常在新页开头，本节最后一页可以是下一节标题的前一页。
            end_ok = pages_agree(row["mda_page_end"], int(check["check_end"]) - 1)
        if end_ok is False and _tables_only_gap(row["mda_page_end"], check["check_end"], prose_pages(text)):
            # 章末的调研接待登记表等纯表格页不进入正文，结束页停在最后一页文字。
            end_ok = True
    else:
        # 旧版「董事会报告」包含管理层讨论和利润分配等小节，只能核对切分结果落在这一章里。
        start_ok = _within(row["mda_page_start"], check["check_start"], check["check_end"])
        end_ok = _within(row["mda_page_end"], check["check_start"], check["check_end"])
    agree = None if start_ok is None else bool(start_ok and end_ok is not False)
    row.update({k: ("" if v is None else v) for k, v in check.items()})
    row.update({
        "n_pages": max((n for n, _ in pages), default=0),
        "start_agree": "" if start_ok is None else int(start_ok),
        "end_agree": "" if end_ok is None else int(end_ok),
        "agree": "" if agree is None else int(agree),
    })
    return row


def score_review(sheet) -> dict:
    """用人工填写的核对表计分。true_mda_start/end 填真实起止页，或 mda_correct 填 yes/no。

    起止页都在 1 页误差内才算对。没填的行不计入，结果只描述已核对的样本。
    """
    from filingtext.audit import _wilson

    data = sheet.fillna("").astype(str)

    def verdict(row) -> int | None:
        flag = row.get("mda_correct", "").strip().lower()
        if row.get("true_mda_start", "").strip():
            start = pages_agree(row.get("parser_mda_start"), row["true_mda_start"])
            end = pages_agree(row.get("parser_mda_end"), row.get("true_mda_end")) if row.get("true_mda_end", "").strip() else True
            return int(bool(start) and bool(end))
        if flag in {"yes", "y", "1", "是", "对"}:
            return 1
        if flag in {"no", "n", "0", "否", "错"}:
            return 0
        return None

    data["_verdict"] = [verdict(row) for row in data.to_dict("records")]
    reviewed = data[data["_verdict"].notna()]

    def block(part) -> dict:
        n, k = int(len(part)), int(part["_verdict"].sum()) if len(part) else 0
        ci = _wilson(k, n)
        return {"n_reviewed": n, "n_correct": k, "accuracy": round(k / n, 4) if n else None,
                "ci95": [round(x, 4) for x in ci] if ci else None}

    result = {"n_rows": int(len(data)), "overall": block(reviewed)}
    for key in ("board", "period"):
        if key in reviewed:
            result[f"by_{key}"] = {name: block(part) for name, part in reviewed.groupby(key)}
    if "agree" in reviewed:
        result["by_heading_check"] = {
            {"1": "agree", "0": "disagree"}.get(name, "unavailable"): block(part) for name, part in reviewed.groupby("agree")
        }
    result["errors"] = reviewed[reviewed["_verdict"] == 0][
        [c for c in ("sample_id", "parser_mda_start", "parser_mda_end", "true_mda_start", "true_mda_end", "review_notes") if c in reviewed]
    ].to_dict("records")
    return result
