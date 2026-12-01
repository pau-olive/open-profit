from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path

from app.ks_logs import get_log_dir

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int) -> int:
    raw = str(os.getenv(name, "")).strip()
    if not raw:
        return default
    try:
        return int(raw)
    except Exception:
        return default


def _safe_unlink(path: Path) -> bool:
    try:
        path.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def _trim_to_tail_bytes(path: Path, keep_bytes: int) -> bool:
    if keep_bytes <= 0:
        return False
    try:
        with path.open("rb") as src:
            src.seek(0, os.SEEK_END)
            size = src.tell()
            if size <= keep_bytes:
                return False
            src.seek(-keep_bytes, os.SEEK_END)
            tail = src.read(keep_bytes)
        with path.open("wb") as dst:
            dst.write(tail)
        return True
    except Exception:
        return False


def run_log_maintenance_once() -> dict[str, int]:
    stats = {
        "deleted_old": 0,
        "deleted_for_size": 0,
        "deleted_empty": 0,
        "ui_trimmed": 0,
    }

    if str(os.getenv("KS_LOG_CLEANUP_ENABLED", "1")).strip().lower() in {"0", "false", "no", "off"}:
        return stats

    log_dir = Path(get_log_dir())
    if not log_dir.exists() or not log_dir.is_dir():
        return stats

    now = time.time()
    retention_days = max(1, _env_int("KS_LOG_RETENTION_DAYS", 7))
    retention_seconds = retention_days * 86400
    max_total_mb = max(128, _env_int("KS_LOG_MAX_TOTAL_MB", 2048))
    max_total_bytes = max_total_mb * 1024 * 1024
    ui_max_mb = max(16, _env_int("KS_LOG_UI_MAX_MB", 256))
    ui_max_bytes = ui_max_mb * 1024 * 1024
    protect_recent_sec = max(60, _env_int("KS_LOG_CLEANUP_PROTECT_RECENT_SEC", 1800))

    job_prefixes = ("scraper_job_", "amazon_job_")

    files: list[Path] = []
    try:
        files = [p for p in log_dir.iterdir() if p.is_file()]
    except Exception:
        return stats

    for path in files:
        name = path.name
        if not name.endswith(".log"):
            continue
        try:
            st = path.stat()
        except Exception:
            continue

        age_sec = now - st.st_mtime
        if name.startswith(job_prefixes) and st.st_size == 0 and age_sec > 86400 and _safe_unlink(path):
            stats["deleted_empty"] += 1
            continue

        if name.startswith(job_prefixes) and age_sec > retention_seconds and _safe_unlink(path):
            stats["deleted_old"] += 1

    # Limitar tamano del log principal de UI sin borrarlo completo.
    ui_log = log_dir / "open_profit_ui.log"
    try:
        if ui_log.exists() and ui_log.stat().st_size > ui_max_bytes:
            keep_bytes = int(ui_max_bytes * 0.6)
            if _trim_to_tail_bytes(ui_log, keep_bytes):
                stats["ui_trimmed"] += 1
    except Exception:
        pass

    candidates: list[tuple[float, int, Path, bool]] = []
    total_size = 0

    try:
        for path in log_dir.iterdir():
            if not path.is_file() or not path.name.endswith(".log"):
                continue
            st = path.stat()
            total_size += st.st_size
            is_job_log = path.name.startswith(job_prefixes)
            candidates.append((st.st_mtime, st.st_size, path, is_job_log))
    except Exception:
        return stats

    if total_size <= max_total_bytes:
        return stats

    # Borrar primero logs de jobs antiguos; evita tocar logs recientes en uso.
    candidates.sort(key=lambda x: (0 if x[3] else 1, x[0]))

    for mtime, size, path, _is_job in candidates:
        if total_size <= max_total_bytes:
            break
        if (now - mtime) < protect_recent_sec:
            continue
        if _safe_unlink(path):
            total_size -= size
            stats["deleted_for_size"] += 1

    return stats


async def log_maintenance_loop() -> None:
    interval = max(300, _env_int("KS_LOG_CLEANUP_INTERVAL_SEC", 1800))
    while True:
        try:
            stats = run_log_maintenance_once()
            if any(stats.values()):
                logger.info("log_cleanup: %s", stats)
        except Exception as exc:
            logger.warning("log_cleanup_error: %s", exc)
        await asyncio.sleep(interval)


def start_log_maintenance_task() -> asyncio.Task:
    return asyncio.create_task(log_maintenance_loop())
