from __future__ import annotations

import math
import os

import psutil

from app.host_metrics import read_host_metrics_override


def _env_positive_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(str(raw).strip())
    except Exception:
        return default
    return value if value > 0 else default


def estimate_capacity_limits(
    *,
    cpu_cores: int | None = None,
    ram_total_mb: int | None = None,
    ram_free_mb: int | None = None,
    autodetect: bool = False,
) -> dict[str, int]:
    detected_cores = None
    detected_ram_mb = None
    override = read_host_metrics_override() or {}

    if autodetect and (cpu_cores is None or ram_total_mb is None):
        try:
            detected_cores = int(override.get("cpu_cores") or psutil.cpu_count(logical=True) or 1)
        except Exception:
            detected_cores = 1
        try:
            if override.get("ram_total_mb") is not None:
                detected_ram_mb = int(override.get("ram_total_mb") or 0)
            else:
                vm = psutil.virtual_memory()
                detected_ram_mb = int(vm.total / (1024 * 1024))
        except Exception:
            detected_ram_mb = 8192

    cores = max(1, int(cpu_cores or detected_cores or 4))
    total_ram_mb = max(2048, int(ram_total_mb or detected_ram_mb or 8192))

    # Si tenemos RAM libre real del heartbeat, usarla directamente (más preciso).
    # Dejar solo 512 MB de margen de seguridad sobre la RAM libre reportada.
    if ram_free_mb is not None and ram_free_mb > 0:
        usable_ram_mb = max(1024, int(ram_free_mb) - 512)
    else:
        reserved_ram_floor_mb = _env_positive_int("KS_CAPACITY_RESERVED_RAM_MB", 512)
        reserved_ram_percent = _env_positive_int("KS_CAPACITY_RESERVED_RAM_PERCENT", 10)
        reserved_ram_mb = max(reserved_ram_floor_mb, int(total_ram_mb * (reserved_ram_percent / 100.0)))
        usable_ram_mb = max(1024, total_ram_mb - reserved_ram_mb)

    normal_per_core = _env_positive_int("KS_CAPACITY_SCRAPERS_PER_CORE", 6)
    amazon_per_core = _env_positive_int("KS_CAPACITY_AMAZON_PER_CORE", 2)
    normal_ram_mb = _env_positive_int("KS_CAPACITY_RAM_MB_PER_SCRAPER", 500)
    # Amazon: cada slot lanza async_playwright() = 1 proceso Node.js + 5 páginas (~2GB)
    amazon_ram_mb = _env_positive_int("KS_CAPACITY_RAM_MB_PER_AMAZON", 2000)
    hard_normal_max = _env_positive_int("KS_CAPACITY_HARD_MAX_SCRAPERS", 200)
    hard_amazon_max = _env_positive_int("KS_CAPACITY_HARD_MAX_AMAZON_SCRAPERS", 8)
    hard_combined_max = _env_positive_int("KS_CAPACITY_HARD_MAX_COMBINED_SLOTS", 200)

    normal_by_cpu = max(1, cores * normal_per_core)
    normal_by_ram = max(1, usable_ram_mb // normal_ram_mb)
    amazon_by_cpu = max(1, cores * amazon_per_core)
    amazon_by_ram = max(1, usable_ram_mb // amazon_ram_mb)

    normal_max = max(1, min(hard_normal_max, normal_by_cpu, normal_by_ram))
    amazon_max = max(1, min(hard_amazon_max, amazon_by_cpu, amazon_by_ram))
    amazon_slot_weight = max(
        2,
        int(math.ceil(amazon_ram_mb / max(1, normal_ram_mb))),
        int(math.ceil(normal_per_core / max(1, amazon_per_core))),
    )
    amazon_slot_weight = _env_positive_int("KS_CAPACITY_AMAZON_SLOT_WEIGHT", amazon_slot_weight)
    # combined_max = normal_max + amazon_max (cada uno ya está limitado por su propio CPU/RAM)
    # El peso amazon_slot_weight se aplica en el algoritmo de scheduling, no aquí
    combined_max = max(1, min(hard_combined_max, normal_max + amazon_max))

    return {
        "cpu_cores": cores,
        "ram_total_mb": total_ram_mb,
        "normal_max": normal_max,
        "amazon_max": amazon_max,
        "combined_max": combined_max,
        "amazon_slot_weight": amazon_slot_weight,
    }