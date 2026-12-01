from __future__ import annotations

import os
from pathlib import Path


def _control_dir() -> Path:
    path = Path(os.getenv("KS_LOCAL_JOB_CONTROL_DIR", "/app/spool/local_jobs")).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def stop_file_path(job_id: str) -> Path:
    safe_job_id = "".join(ch for ch in str(job_id or "") if ch.isalnum() or ch in {"-", "_"}).strip() or "unknown"
    return _control_dir() / f"stop_{safe_job_id}.flag"


def clear_stop_request(job_id: str) -> None:
    try:
        stop_file_path(job_id).unlink(missing_ok=True)
    except Exception:
        pass


def request_stop(job_id: str) -> str:
    stop_file = stop_file_path(job_id)
    stop_file.write_text("stop\n", encoding="utf-8")
    return str(stop_file)


def stop_requested_from_env() -> bool:
    stop_file = str(os.getenv("KS_GRACEFUL_STOP_FILE") or "").strip()
    return bool(stop_file) and Path(stop_file).exists()