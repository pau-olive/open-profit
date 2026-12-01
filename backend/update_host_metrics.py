from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil


def _default_output_path() -> Path:
    return Path(__file__).resolve().parent / "host_metrics.json"


def _source_name() -> str:
    system = platform.system().strip().lower()
    if system == "darwin":
        return "macos-host"
    if system == "windows":
        return "windows-host"
    if system == "linux":
        return "linux-host"
    return f"{system or 'unknown'}-host"


def _safe_float(value) -> float | None:
    try:
        result = float(value)
    except Exception:
        return None
    if result < 0:
        return None
    return result


def _read_windows_cpu_utility() -> float | None:
    command = [
        "powershell",
        "-NoProfile",
        "-Command",
        "(Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation | "
        "Where-Object { $_.Name -eq '_Total' } | "
        "Select-Object -ExpandProperty PercentProcessorUtility -First 1)",
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
    except Exception:
        return None

    if completed.returncode != 0:
        return None

    value = _safe_float((completed.stdout or "").strip())
    if value is None:
        return None
    return round(min(100.0, value), 2)


def _read_host_cpu_percent() -> float:
    if platform.system().strip().lower() == "windows":
        windows_value = _read_windows_cpu_utility()
        if windows_value is not None:
            return windows_value
    return round(float(psutil.cpu_percent(interval=0.5) or 0.0), 2)


def _collect_metrics() -> dict[str, int | float | str]:
    vm = psutil.virtual_memory()
    return {
        "source": _source_name(),
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "cpu_percent": _read_host_cpu_percent(),
        "cpu_cores": int(psutil.cpu_count(logical=True) or 1),
        "ram_percent": round(float(vm.percent or 0.0), 2),
        "ram_used_mb": int(vm.used / (1024 * 1024)),
        "ram_total_mb": int(vm.total / (1024 * 1024)),
    }


def _write_metrics(output_path: Path) -> dict[str, int | float | str]:
    payload = _collect_metrics()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write host CPU/RAM metrics for the backend monitor")
    parser.add_argument("--output", default=str(_default_output_path()), help="Path to host_metrics.json")
    parser.add_argument("--interval", type=int, default=5, help="Seconds between writes in watch mode")
    parser.add_argument("--watch", action="store_true", help="Continuously refresh the metrics file")
    args = parser.parse_args(argv)

    output_path = Path(args.output).expanduser().resolve()
    interval = max(1, int(args.interval or 5))

    if not args.watch:
        _write_metrics(output_path)
        return 0

    while True:
        try:
            _write_metrics(output_path)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:
            print(f"[update_host_metrics] {exc}", file=sys.stderr)
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main())