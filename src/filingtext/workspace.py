"""用户自己的披露面板。和样本案例分开，避免重新计算时改掉案例里的数字。"""

from __future__ import annotations

import os
import re
from pathlib import Path

from filingtext.config import WORKSPACE_OUT, WORKSPACE_RAW, WORKSPACE_TEXT
from filingtext.pipeline import run
from filingtext.sources import download_cninfo, download_edgar
from filingtext.storage import atomic_write, file_lock

LARGE_BATCH = 24
WEB_HARD_CAP = 200


def parse_codes(raw: str) -> list[str]:
    chosen = list(dict.fromkeys(item.strip() for item in re.split(r"[,，;\s]+", raw) if item.strip()))
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,19}", code) for code in chosen):
        raise ValueError("代码只能包含字母、数字、点和连字符。")
    return chosen


def build_from_codes(
    market: str,
    codes: str,
    start: int,
    end: int,
    edgar_contact: str = "",
    forms: list[str] | None = None,
    max_filings: int | None = None,
    confirm_large: bool = False,
    on_event=None,
) -> dict:
    with file_lock(WORKSPACE_RAW.parent.parent / "workspace.lock", timeout=0):
        return _build_from_codes(market, codes, start, end, edgar_contact, forms, max_filings, confirm_large, on_event)


def _build_from_codes(
    market, codes, start, end, edgar_contact="", forms=None,
    max_filings=None, confirm_large=False, on_event=None,
) -> dict:
    market = market.upper()
    chosen = parse_codes(codes)
    if not chosen:
        raise ValueError("请填写至少一个证券代码或 ticker。")
    start, end = int(start), int(end)
    if end < start:
        raise ValueError("结束年需要大于或等于起始年。")
    form_list = forms or (["10-K"] if market == "US" else ["annual"])
    if market not in {"CN", "US"}:
        raise ValueError("market 必须为 CN 或 US")
    estimate = len(chosen) * (end - start + 1) * sum(3 if form.upper().startswith("10-Q") else 1 for form in form_list)
    if estimate > WEB_HARD_CAP:
        raise ValueError(
            f"这次大约会下载 {estimate} 份，网页任务最多 {WEB_HARD_CAP} 份。请用 scripts/build_factor_panel.py。"
        )
    if estimate > LARGE_BATCH and not confirm_large:
        raise ValueError(f"这次大约会下载 {estimate} 份。确认后再提交。")
    if max_filings is not None and estimate > max_filings:
        raise ValueError(
            f"这次大约会下载 {estimate} 份文件，单次最多 {max_filings} 份。请减少代码或缩短年份。"
        )
    WORKSPACE_RAW.mkdir(parents=True, exist_ok=True)
    if market == "CN":
        saved = download_cninfo(chosen, start, end, WORKSPACE_RAW, on_event=on_event)
    else:
        contact = edgar_contact.strip()
        if "@" not in contact:
            raise RuntimeError("访问 SEC EDGAR 需要填写联系邮箱。邮箱只留在这次会话里，不会写入文件。")
        previous = os.environ.get("EDGAR_USER_AGENT")
        os.environ["EDGAR_USER_AGENT"] = f"filingtext-research {contact}"
        try:
            saved = download_edgar(chosen, [], start, end, WORKSPACE_RAW, forms=form_list, on_event=on_event)
        finally:
            if previous is None:
                os.environ.pop("EDGAR_USER_AGENT", None)
            else:
                os.environ["EDGAR_USER_AGENT"] = previous
    if not saved:
        raise RuntimeError("没有下载到符合条件的年报或 10-K/10-Q。")
    result = run(WORKSPACE_RAW, WORKSPACE_OUT, text_dir=WORKSPACE_TEXT, on_event=on_event)
    result["downloaded"] = saved
    if on_event:
        on_event({"stage": "完成", "detail": f"下载 {len(saved)} 份", "state": "ok"})
    return result


def save_upload(filename: str, data: bytes) -> Path:
    from filingtext.jobs import active_job
    if active_job():
        raise RuntimeError("后台任务仍在运行，暂不能上传。")
    with file_lock(WORKSPACE_RAW.parent.parent / "workspace.lock", timeout=0):
        WORKSPACE_RAW.mkdir(parents=True, exist_ok=True)
        dest = WORKSPACE_RAW / Path(filename).name
        if dest.suffix.lower() not in {".pdf", ".htm", ".html", ".txt"}:
            raise ValueError("只支持 PDF、HTML 和 TXT")
        if dest.exists() and dest.read_bytes() != data:
            import hashlib
            dest = dest.with_name(f"{dest.stem}_{hashlib.sha256(data).hexdigest()[:12]}{dest.suffix}")
        atomic_write(dest, data)
        return dest


def refresh_workspace(on_event=None) -> dict:
    if not WORKSPACE_RAW.exists() or not any(WORKSPACE_RAW.iterdir()):
        raise FileNotFoundError("我的面板里还没有文件。")
    with file_lock(WORKSPACE_RAW.parent.parent / "workspace.lock", timeout=0):
        return run(WORKSPACE_RAW, WORKSPACE_OUT, text_dir=WORKSPACE_TEXT, on_event=on_event)


def reset_workspace() -> None:
    import shutil

    from filingtext.jobs import active_job
    if active_job():
        raise RuntimeError("后台任务仍在运行，请先取消并等待结束，再清空面板。")
    with file_lock(WORKSPACE_RAW.parent.parent / "workspace.lock", timeout=0):
        root = WORKSPACE_RAW.parent
        if root.exists():
            shutil.rmtree(root)
