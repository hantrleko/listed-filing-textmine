"""后台抓取。任务状态写在磁盘上，页面刷新后还能看到。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from filingtext.config import ROOT, WORKSPACE_DIR
from filingtext.storage import atomic_json, file_lock

JOB_DIR = WORKSPACE_DIR / "jobs"
ACTIVE = {"queued", "running", "cancelling"}


class JobCancelled(Exception):
    pass


def create_job(spec: dict) -> str:
    with file_lock(JOB_DIR / "queue.lock"):
        if active_job():
            raise RuntimeError("已有后台任务在运行，请等待、取消或恢复中断任务。")
        return _create_job(spec)


def _create_job(spec: dict) -> str:
    JOB_DIR.mkdir(parents=True, exist_ok=True)
    job_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    payload = {
        "id": job_id,
        "status": "queued",
        "spec": {key: value for key, value in spec.items() if key != "edgar_contact"},
        "summary": {},
        "error": "",
        "created_at": time.time(),
        "heartbeat": time.time(),
        "cancel_requested": False,
    }
    _write(job_id, payload)
    return job_id


def spawn(job_id: str, edgar_contact: str = "") -> None:
    env = os.environ.copy()
    src = str(ROOT / "src")
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    if edgar_contact.strip():
        env["EDGAR_USER_AGENT"] = f"filingtext-research {edgar_contact.strip()}"
    log_path = JOB_DIR / f"{job_id}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    try:
        with log_path.open("a", encoding="utf-8") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "filingtext.jobs", "run", job_id],
                cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
            )
        _update(job_id, {"pid": process.pid})
    except Exception as exc:
        _update(job_id, {"status": "failed", "error": str(exc)})
        raise


def execute(job_id: str) -> dict:
    from filingtext.workspace import build_from_codes

    job = read_job(job_id)
    if job.get("status") == "cancelled":
        return job
    if job.get("status") not in {"queued", "cancelling"}:
        raise RuntimeError("任务已执行；请创建恢复任务，不要重复运行同一任务。")
    if job.get("cancel_requested"):
        return _update(job_id, {"status": "cancelled"})
    _update(job_id, {"status": "running", "pid": os.getpid(), "heartbeat": time.time()})
    spec = job["spec"]
    stop = threading.Event()
    failed_events = []

    def heartbeat():
        while not stop.wait(5):
            _update(job_id, {"heartbeat": time.time()})

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()

    def _on_event(event: dict) -> None:
        if read_job(job_id).get("cancel_requested") and event.get("stage") != "完成":
            raise JobCancelled("用户取消任务")
        if event.get("state") == "fail":
            failed_events.append(event)
        with (JOB_DIR / f"{job_id}.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")

    try:
        result = build_from_codes(
            spec["market"],
            spec["codes"],
            int(spec["start"]),
            int(spec["end"]),
            edgar_contact=_contact_from_env(),
            forms=spec.get("forms") or None,
            confirm_large=bool(spec.get("confirm_large")),
            on_event=_on_event,
        )
    except JobCancelled:
        return _update(job_id, {"status": "cancelled", "error": "已取消；已完成的下载保留，可重新提交。"})
    except Exception as exc:
        _update(job_id, {"status": "failed", "error": str(exc)})
        raise
    finally:
        stop.set()
        thread.join(timeout=6)
    summary = result.get("summary") or {}
    job = _update(job_id, {"status": "partial" if failed_events or summary.get("n_errors") else "done", "summary": {
        "downloaded": len(result.get("downloaded") or []),
        "n_found": summary.get("n_found"),
        "n_firms": summary.get("n_firms"),
        "failed_events": len(failed_events),
    }})
    return job


def read_job(job_id: str) -> dict:
    if not job_id or any(ch not in "0123456789TZ" for ch in job_id):
        raise ValueError("无效任务编号")
    path = JOB_DIR / f"{job_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def read_events(job_id: str) -> list[dict]:
    path = JOB_DIR / f"{job_id}.jsonl"
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def latest_job() -> dict | None:
    if not JOB_DIR.exists():
        return None
    files = sorted(JOB_DIR.glob("*.json"))
    if not files:
        return None
    return _recover(read_job(files[-1].stem))


def _recover(job: dict) -> dict:
    if job.get("status") in ACTIVE and time.time() - job.get("heartbeat", job.get("created_at", 0)) > 300:
        return _update(job["id"], {"status": "interrupted", "error": "任务心跳已中断，可恢复。"})
    return job


def active_job() -> dict | None:
    for path in sorted(JOB_DIR.glob("*.json"), reverse=True):
        job = _recover(read_job(path.stem))
        if job.get("status") in ACTIVE:
            return job
    return None


def cancel_job(job_id: str) -> dict:
    job = read_job(job_id)
    if job.get("status") not in ACTIVE:
        return job
    return _update(job_id, {"cancel_requested": True, "status": "cancelled" if job.get("status") == "queued" else "cancelling"})


def resume_job(job_id: str) -> str:
    job = _recover(read_job(job_id))
    if job.get("status") in ACTIVE:
        raise RuntimeError("任务仍在运行，不能恢复。")
    return create_job(job["spec"])


def _update(job_id: str, changes: dict) -> dict:
    with file_lock(JOB_DIR / f"{job_id}.lock"):
        payload = read_job(job_id)
        payload.update(changes)
        _write(job_id, payload)
        return payload


def _contact_from_env() -> str:
    raw = os.environ.get("EDGAR_USER_AGENT") or ""
    parts = raw.split()
    return parts[-1] if parts else ""


def _write(job_id: str, payload: dict) -> None:
    JOB_DIR.mkdir(parents=True, exist_ok=True)
    atomic_json(JOB_DIR / f"{job_id}.json", payload)


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "run":
        execute(sys.argv[2])
        return
    raise SystemExit("用法：python -m filingtext.jobs run <job_id>")


if __name__ == "__main__":
    main()
