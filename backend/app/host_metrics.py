from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import psutil


def _metrics_file_path() -> Path:
    return Path(os.getenv("KS_HOST_METRICS_FILE", "/app/host_metrics.json"))


def _metrics_ttl_seconds() -> int:
    raw = os.getenv("KS_HOST_METRICS_TTL_SEC", "20")
    try:
        value = int(str(raw).strip())
    except Exception:
        value = 20
    return max(5, value)


def _safe_float(value) -> float | None:
    try:
        result = float(value)
    except Exception:
        return None
    return result if result >= 0 else None


def _safe_int(value) -> int | None:
    try:
        result = int(value)
    except Exception:
        return None
    return result if result >= 0 else None


def _parse_timestamp(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except Exception:
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    match = re.match(r"^(.*?\.)(\d{6})\d+(.*)$", text)
    if match:
        text = f"{match.group(1)}{match.group(2)}{match.group(3)}"
    try:
        parsed = datetime.fromisoformat(text)
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def read_host_metrics_override() -> dict[str, float | int | str] | None:
    path = _metrics_file_path()
    try:
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None

    captured_at = _parse_timestamp(payload.get("captured_at") or payload.get("timestamp"))
    if captured_at is None:
        return None

    age_seconds = (datetime.now(timezone.utc) - captured_at).total_seconds()
    if age_seconds > _metrics_ttl_seconds():
        return None

    result: dict[str, float | int | str] = {
        "source": str(payload.get("source") or "host_override"),
        "captured_at": captured_at.isoformat(),
    }

    cpu_percent = _safe_float(payload.get("cpu_percent"))
    cpu_cores = _safe_int(payload.get("cpu_cores"))
    ram_percent = _safe_float(payload.get("ram_percent"))
    ram_used_mb = _safe_int(payload.get("ram_used_mb"))
    ram_total_mb = _safe_int(payload.get("ram_total_mb"))

    if cpu_percent is not None:
        result["cpu_percent"] = cpu_percent
    if cpu_cores is not None:
        result["cpu_cores"] = cpu_cores
    if ram_percent is not None:
        result["ram_percent"] = ram_percent
    if ram_used_mb is not None:
        result["ram_used_mb"] = ram_used_mb
    if ram_total_mb is not None:
        result["ram_total_mb"] = ram_total_mb

    return result


def get_local_system_metrics() -> dict[str, float | int | str | None]:
    override = read_host_metrics_override()

    cpu_percent = None
    cpu_cores = None
    ram_percent = None
    ram_used_mb = None
    ram_total_mb = None

    try:
        # interval=0 devuelve el valor del último interval sin bloquear el event loop
        cpu_percent = round(float(psutil.cpu_percent(interval=None) or 0.0), 2)
    except Exception:
        cpu_percent = None
    try:
        cpu_cores = int(psutil.cpu_count(logical=True) or 1)
    except Exception:
        cpu_cores = None
    try:
        vm = psutil.virtual_memory()
        ram_percent = float(vm.percent)
        ram_used_mb = int(vm.used / (1024 * 1024))
        ram_total_mb = int(vm.total / (1024 * 1024))
    except Exception:
        ram_percent = None
        ram_used_mb = None
        ram_total_mb = None

    metrics: dict[str, float | int | str | None] = {
        "source": "container",
        "cpu_percent": cpu_percent,
        "cpu_cores": cpu_cores,
        "ram_percent": ram_percent,
        "ram_used_mb": ram_used_mb,
        "ram_total_mb": ram_total_mb,
    }

    if override:
        metrics["source"] = str(override.get("source") or "host_override")
        if override.get("cpu_percent") is not None:
            metrics["cpu_percent"] = override.get("cpu_percent")
        if override.get("cpu_cores") is not None:
            metrics["cpu_cores"] = override.get("cpu_cores")
        if override.get("ram_percent") is not None:
            metrics["ram_percent"] = override.get("ram_percent")
        if override.get("ram_used_mb") is not None:
            metrics["ram_used_mb"] = override.get("ram_used_mb")
        if override.get("ram_total_mb") is not None:
            metrics["ram_total_mb"] = override.get("ram_total_mb")
        metrics["captured_at"] = override.get("captured_at")

    return metrics