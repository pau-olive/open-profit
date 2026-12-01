from __future__ import annotations

import asyncio
import hashlib
import math
import os
import secrets
import csv
import re
from pathlib import Path
from urllib.parse import quote_plus
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, select, update, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_async_session
from app.models import (
    WorkerCommand,
    WorkerDevice,
    WorkerReportReceipt,
    ProductoScrapeado,
    ProductoEnProceso,
    ComparacionAmazon,
    ComparacionEvento,
    UrlEnProceso,
    ParejaProductoBaneada,
)
from app.routers.admin_users import require_admin

from app.scraping_state import (
    claim_url,
    release_url,
    registrar_estado_scraping,
    registrar_progreso_url,
    marcar_url_en_proceso,
)

from app.links_manager import eliminar_url_por_valor
from app.incidencias_manager import registrar_incidencia_url_eliminada
from app.rentabilidad_calculator import calcular_rentabilidad, calcular_fba_fee
from app.scraper_jobs import scraper_job_manager
from app.amazon_scraper_jobs import amazon_scraper_job_manager
from app.amazon_url_utils import normalize_amazon_url
from app.amazon_scraper import _run_price_check_for_comparacion
import psutil

from sqlalchemy import insert, func

from app.capacity_utils import estimate_capacity_limits
from app.host_metrics import get_local_system_metrics
from app.worker_runtime_manifest import compute_worker_runtime_revision
from app.worker_update_settings import (
    get_published_worker_version,
    get_worker_update_url as get_worker_update_url_setting,
)


router = APIRouter(tags=["workers"])


_WORKER_RUNTIME_ACTIVITY: dict[str, dict[str, Any]] = {}
# Acumula conteos por device sumando todos los remote_worker que comparten device_id.
# Estructura: {device_id: {"normal": int, "amazon": int, "updated_at": datetime}}
_WORKER_SCRAPER_TOTALS: dict[str, dict[str, Any]] = {}
_AUTOMATION_RUNTIME_FEEDBACK: dict[str, dict[str, Any]] = {}
_WORKER_RUNTIME_REV_CACHE: dict[str, Any] = {"value": None, "expires_at": None}


def _hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.utcnow()


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except Exception:
        return default


def _worker_runtime_revision() -> str:
    """Revisión objetivo para workers remotos.

    Prioridad:
    1) KS_WORKER_RUNTIME_REV explícita.
    2) Hash estable de archivos clave del runtime.
    """
    return get_published_worker_version(_compute_worker_runtime_revision)


def _compute_worker_runtime_revision() -> str:
    now = _now()
    cached_value = _WORKER_RUNTIME_REV_CACHE.get("value")
    cached_exp = _WORKER_RUNTIME_REV_CACHE.get("expires_at")
    if cached_value and isinstance(cached_exp, datetime) and now < cached_exp:
        return str(cached_value)

    value = compute_worker_runtime_revision(__file__)
    _WORKER_RUNTIME_REV_CACHE["value"] = value
    _WORKER_RUNTIME_REV_CACHE["expires_at"] = now + timedelta(seconds=10)
    return value


def _worker_update_url() -> str | None:
    return get_worker_update_url_setting()


def _worker_command_lease_seconds() -> int:
    heartbeat_seconds = max(15, _env_int("KS_WORKER_HEARTBEAT_SEC", 15))
    default_lease = max(180, heartbeat_seconds * 8)
    return max(60, _env_int("KS_WORKER_COMMAND_LEASE_SEC", default_lease))


async def _requeue_stale_worker_commands(
    session: AsyncSession,
    *,
    device_id: str,
    now: datetime | None = None,
) -> int:
    lease_seconds = _worker_command_lease_seconds()
    cutoff = (now or _now()) - timedelta(seconds=lease_seconds)
    note = f"Lease expirado tras {lease_seconds}s sin keepalive; reencolado automáticamente."

    result = await session.execute(
        update(WorkerCommand)
        .where(
            and_(
                WorkerCommand.device_id == device_id,
                WorkerCommand.status == "sent",
                WorkerCommand.finished_at.is_(None),
                WorkerCommand.sent_at.is_not(None),
                WorkerCommand.sent_at < cutoff,
            )
        )
        .values(
            status="queued",
            sent_at=None,
            finished_at=None,
            result=None,
            error=note,
        )
    )
    return int(result.rowcount or 0)


async def _refresh_worker_command_leases(
    session: AsyncSession,
    *,
    device_id: str,
    active_command_ids: list[int] | None,
    now: datetime | None = None,
) -> int:
    command_ids: list[int] = []
    for raw_value in active_command_ids or []:
        try:
            command_id = int(raw_value)
        except Exception:
            continue
        if command_id > 0:
            command_ids.append(command_id)

    unique_ids = sorted(set(command_ids))
    if not unique_ids:
        return 0

    result = await session.execute(
        update(WorkerCommand)
        .where(
            and_(
                WorkerCommand.device_id == device_id,
                WorkerCommand.status == "sent",
                WorkerCommand.finished_at.is_(None),
                WorkerCommand.id.in_(unique_ids),
            )
        )
        .values(sent_at=(now or _now()))
    )
    return int(result.rowcount or 0)


async def _start_local_scrapers(target: int) -> None:
    target_num = max(0, int(target or 0))
    if target_num <= 0:
        return
    job_id = await scraper_job_manager.create_job(target_num)
    await scraper_job_manager.start_job(job_id)


async def _resume_scrapers_after_discover(session: AsyncSession, device: WorkerDevice, cmd: WorkerCommand) -> None:
    """Fuerza reanudación del modo automático de scrapers al finalizar discover_provider."""
    if str(cmd.command or "").strip().lower() != "discover_provider":
        return
    if str(cmd.status or "").strip().lower() != "done":
        return

    result = cmd.result if isinstance(cmd.result, dict) else {}
    state = str(result.get("state") or "done").strip().lower()
    if state != "done":
        return

    profile = _normalize_automation_profile(getattr(device, "automation_profile", None))
    if profile in {"manual", "apagado"}:
        device.automation_profile = "medio"

    if str(getattr(device, "mode", "off") or "off").strip().lower() == "off":
        device.mode = "normal"

    await _apply_device_automation(session, device, force=True)

    # Si el discover lo ejecutó el dispositivo local, levantar scrapers locales ya ajustados.
    if _is_local_device_name(str(getattr(device, "name", "") or "")):
        desired = int(getattr(device, "normal_concurrency", 0) or 0)
        running = int(scraper_job_manager.get_running_count() or 0)
        if desired > running:
            await _start_local_scrapers(desired - running)


def _local_device_name() -> str:
    return os.getenv("KS_LOCAL_WORKER_NAME", "Local").strip() or "Local"


def _normalize_device_name(value: str | None) -> str:
    return str(value or "").strip().lower()


def _is_local_device_name(value: str | None) -> bool:
    return _normalize_device_name(value) == _normalize_device_name(_local_device_name())


def _local_device_sql_filter():
    return func.lower(func.trim(WorkerDevice.name)) == _normalize_device_name(_local_device_name())


_AUTOMATION_PROFILES = {
    "apagado": {"scale": None, "cpu_target": None, "ram_target": None, "sleep_seconds": 60, "cpu_band": 0.0, "ram_band": 0.0, "sleep_step": 0, "cooldown_seconds": 0, "both_slot_cap": None},
    "manual": {"scale": None, "cpu_target": None, "ram_target": None, "sleep_seconds": 60, "cpu_band": 0.0, "ram_band": 0.0, "sleep_step": 0, "cooldown_seconds": 0, "both_slot_cap": None},
    "ligero": {"scale": 0.15, "cpu_target": 22.0, "ram_target": 22.0, "sleep_seconds": 90, "cpu_band": 6.0, "ram_band": 6.0, "sleep_step": 15, "cooldown_seconds": 45, "both_slot_cap": 4, "min_normal_per_amazon": 0.30, "opportunistic_slot_bonus": 1, "flow_bonus_max": 1},
    "medio":  {"scale": 0.15, "cpu_target": 45.0, "ram_target": 50.0, "sleep_seconds": 35, "cpu_band":  8.0, "ram_band":  8.0, "sleep_step": 10, "cooldown_seconds": 0,  "both_slot_cap": None, "min_normal_per_amazon": 2.5,  "opportunistic_slot_bonus": 0, "flow_bonus_max": 1},
    "alto":   {"scale": 0.65, "cpu_target": 68.0, "ram_target": 70.0, "sleep_seconds": 20, "cpu_band":  7.0, "ram_band":  7.0, "sleep_step":  8, "cooldown_seconds": 20, "both_slot_cap": None, "min_normal_per_amazon": 2.0,  "opportunistic_slot_bonus": 1, "flow_bonus_max": 1},
    "extremo":{"scale": 1.00, "cpu_target": 88.0, "ram_target": 88.0, "sleep_seconds": 10, "cpu_band":  5.0, "ram_band":  5.0, "sleep_step":  5, "cooldown_seconds": 15, "both_slot_cap": None, "min_normal_per_amazon": 2.0,  "opportunistic_slot_bonus": 0, "flow_bonus_max": 1},
}


_LOAD_BANDS = (
    (48.0, "estable"),
    (58.0, "cautela"),
    (70.0, "presion"),
    (82.0, "critico"),
    (float("inf"), "emergencia"),
)


def _normalize_automation_profile(value: str | None) -> str:
    profile = str(value or "manual").strip().lower()
    if profile not in _AUTOMATION_PROFILES:
        return "manual"
    return profile


def _current_system_capacity() -> dict[str, float | int | None]:
    metrics = get_local_system_metrics()

    return {
        "cpu_cores": int(metrics.get("cpu_cores") or 1),
        "cpu_percent": float(metrics.get("cpu_percent")) if metrics.get("cpu_percent") is not None else None,
        "ram_total_mb": int(metrics.get("ram_total_mb")) if metrics.get("ram_total_mb") is not None else None,
        "ram_percent": float(metrics.get("ram_percent")) if metrics.get("ram_percent") is not None else None,
    }


def _clamp_int(value: int, min_value: int, max_value: int) -> int:
    return max(min_value, min(max_value, int(value)))


def _classify_load_band(
    load_percent: float,
    *,
    cpu_target: float | None = None,
    cpu_band: float | None = None,
) -> str:
    current = max(0.0, float(load_percent or 0.0))
    if cpu_target is not None and cpu_band is not None and float(cpu_band) > 0:
        T = float(cpu_target)
        B = float(cpu_band)
        if current < max(0.0, T - B / 2.0):
            return "estable"
        if current < T:
            return "cautela"
        if current < T + B / 2.0:
            return "presion"
        if current < T + B:
            return "critico"
        return "emergencia"
    for limit, label in _LOAD_BANDS:
        if current < limit:
            return label
    return "emergencia"


def _resolve_device_capacity_limits(
    *,
    device: WorkerDevice | None = None,
    cpu_cores: int | None = None,
    ram_total_mb: int | None = None,
) -> dict[str, int]:
    detected_cpu = cpu_cores if cpu_cores is not None else getattr(device, "cpu_cores", None)
    detected_ram = ram_total_mb if ram_total_mb is not None else getattr(device, "ram_total_mb", None)
    autodetect = bool(device is not None and _is_local_device_name(getattr(device, "name", None)) and (detected_cpu is None or detected_ram is None))
    # Calcular RAM libre del heartbeat para límites dinámicos precisos
    ram_free: int | None = None
    if device is not None:
        _ram_total = getattr(device, "ram_total_mb", None)
        _ram_used = getattr(device, "ram_used_mb", None)
        if _ram_total and _ram_used and int(_ram_total) > 0:
            ram_free = max(0, int(_ram_total) - int(_ram_used))
    return estimate_capacity_limits(cpu_cores=detected_cpu, ram_total_mb=detected_ram, ram_free_mb=ram_free, autodetect=autodetect)


def _mode_min_slots(mode: str, *, amazon_slot_weight: int = 1) -> int:
    mode_norm = str(mode or "off").strip().lower()
    if mode_norm == "both":
        return 1 + max(1, int(amazon_slot_weight or 1))
    return 1


def _mode_current_slots(
    mode: str,
    current_normal: int,
    current_amazon: int,
    *,
    max_normal: int,
    max_amazon: int,
    amazon_slot_weight: int = 1,
) -> int:
    mode_norm = str(mode or "off").strip().lower()
    if mode_norm == "normal":
        return _clamp_int(current_normal, 1, max_normal)
    if mode_norm == "amazon":
        return _clamp_int(current_amazon, 1, max_amazon)
    return max(
        _mode_min_slots(mode_norm, amazon_slot_weight=amazon_slot_weight),
        _clamp_int(current_normal, 1, max_normal)
        + (_clamp_int(current_amazon, 1, max_amazon) * max(1, int(amazon_slot_weight or 1))),
    )


def _mode_max_slots(mode: str, *, max_normal: int, max_amazon: int, amazon_slot_weight: int = 1) -> int:
    mode_norm = str(mode or "off").strip().lower()
    if mode_norm == "normal":
        return max(1, int(max_normal))
    if mode_norm == "amazon":
        return max(1, int(max_amazon))
    return max(
        _mode_min_slots(mode_norm, amazon_slot_weight=amazon_slot_weight),
        int(max_normal) + (int(max_amazon) * max(1, int(amazon_slot_weight or 1))),
    )


def _fit_mode_capacity_budget(
    *,
    mode: str,
    normal: int,
    amazon: int,
    capacity_limits: dict[str, int],
) -> tuple[int, int]:
    mode_norm = str(mode or "off").strip().lower()
    max_normal = max(1, int(capacity_limits["normal_max"]))
    max_amazon = max(1, int(capacity_limits["amazon_max"]))
    amazon_slot_weight = max(1, int(capacity_limits.get("amazon_slot_weight") or 1))

    if mode_norm == "normal":
        return _clamp_int(normal, 1, max_normal), amazon
    if mode_norm == "amazon":
        return normal, _clamp_int(amazon, 1, max_amazon)
    if mode_norm != "both":
        return normal, amazon

    budget = max(
        _mode_min_slots(mode_norm, amazon_slot_weight=amazon_slot_weight),
        int(capacity_limits["combined_max"]),
    )
    fitted_normal = _clamp_int(normal, 1, max_normal)
    fitted_amazon = _clamp_int(amazon, 1, max_amazon)

    while fitted_normal + (fitted_amazon * amazon_slot_weight) > budget and fitted_normal > 1:
        fitted_normal -= 1
    while fitted_normal + (fitted_amazon * amazon_slot_weight) > budget and fitted_amazon > 1:
        fitted_amazon -= 1

    return fitted_normal, fitted_amazon


def _distribute_slots_for_mode(
    *,
    mode: str,
    total_slots: int,
    max_normal: int,
    max_amazon: int,
    current_normal: int,
    current_amazon: int,
    min_normal_slots: int = 1,
    min_amazon_slots: int = 1,
    min_normal_per_amazon: float | None = None,
    amazon_slot_weight: int = 1,
) -> tuple[int, int]:
    mode_norm = str(mode or "off").strip().lower()
    amazon_weight = max(1, int(amazon_slot_weight or 1))
    slots = max(_mode_min_slots(mode_norm, amazon_slot_weight=amazon_weight), int(total_slots))

    if mode_norm == "amazon":
        return current_normal, _clamp_int(slots, 1, max_amazon)
    if mode_norm == "normal":
        return _clamp_int(slots, 1, max_normal), current_amazon

    # En modo mixto, los comparadores/Amazon tienen prioridad sobre scraping general.
    amazon_cap = max_amazon
    if min_normal_per_amazon is not None:
        try:
            ratio = max(0.0, float(min_normal_per_amazon))
        except Exception:
            ratio = 0.0
        if ratio > 0.0:
            amazon_cap = min(amazon_cap, max(0, int(math.floor(slots / (float(amazon_weight) + ratio)))))

    amazon = _clamp_int(min(min_amazon_slots, amazon_cap), 0, max_amazon)
    normal = _clamp_int(min_normal_slots, 0, max_normal)
    remaining = max(0, slots - (normal + (amazon * amazon_weight)))

    amazon_extra_capacity = max(0, amazon_cap - amazon)
    amazon_extra = min(amazon_extra_capacity, remaining // amazon_weight)
    amazon += amazon_extra
    remaining -= amazon_extra * amazon_weight

    normal_extra_capacity = max(0, max_normal - normal)
    normal_extra = min(remaining, normal_extra_capacity)
    normal += normal_extra
    remaining -= normal_extra

    if remaining >= amazon_weight and amazon < amazon_cap:
        extra = min(amazon_cap - amazon, remaining // amazon_weight)
        amazon += extra
        remaining -= extra * amazon_weight

    if remaining > 0 and normal < max_normal:
        extra = min(remaining, max_normal - normal)
        normal += extra
    return normal, amazon


async def _collect_device_recent_feedback(
    session: AsyncSession,
    device: WorkerDevice,
    *,
    now: datetime | None = None,
    window_minutes: int = 5,
) -> dict[str, float | int | bool]:
    now_dt = now or _now()
    current_start = now_dt - timedelta(minutes=window_minutes)
    previous_start = current_start - timedelta(minutes=window_minutes)

    rows = (
        await session.execute(
            select(WorkerReportReceipt)
            .where(
                WorkerReportReceipt.device_id == device.id,
                WorkerReportReceipt.status == "done",
                WorkerReportReceipt.finished_at.is_not(None),
                WorkerReportReceipt.finished_at >= previous_start,
            )
            .order_by(WorkerReportReceipt.finished_at.desc())
            .limit(500)
        )
    ).scalars().all()

    recent_units = 0.0
    previous_units = 0.0
    recent_done = 0
    previous_done = 0
    recent_normal_units = 0.0
    previous_normal_units = 0.0
    recent_normal_done = 0
    previous_normal_done = 0
    recent_amazon_units = 0.0
    previous_amazon_units = 0.0
    recent_amazon_done = 0
    previous_amazon_done = 0
    recent_guardadas = 0.0
    previous_guardadas = 0.0
    recent_rentables = 0.0
    previous_rentables = 0.0

    for row in rows:
        finished_at = row.finished_at
        if finished_at is None:
            continue
        response = row.response or {}

        if row.kind == "normal":
            products = int(response.get("productos") or 0)
            units = float(max(1, products))
            if finished_at >= current_start:
                recent_normal_units += units
                recent_normal_done += 1
            else:
                previous_normal_units += units
                previous_normal_done += 1
        else:
            guardadas = int(response.get("guardadas") or 0)
            rentables = int(response.get("rentables") or 0)
            units = float(max(1, guardadas, rentables))
            if finished_at >= current_start:
                recent_amazon_units += units
                recent_amazon_done += 1
                recent_guardadas += float(guardadas)
                recent_rentables += float(rentables)
            else:
                previous_amazon_units += units
                previous_amazon_done += 1
                previous_guardadas += float(guardadas)
                previous_rentables += float(rentables)

        if finished_at >= current_start:
            recent_units += units
            recent_done += 1
        else:
            previous_units += units
            previous_done += 1

    window_span = max(1.0, float(window_minutes))
    recent_rate = recent_units / window_span
    previous_rate = previous_units / window_span
    recent_normal_rate = recent_normal_units / window_span
    previous_normal_rate = previous_normal_units / window_span
    recent_amazon_rate = recent_amazon_units / window_span
    previous_amazon_rate = previous_amazon_units / window_span
    recent_guardadas_rate = recent_guardadas / window_span
    previous_guardadas_rate = previous_guardadas / window_span
    recent_rentables_rate = recent_rentables / window_span
    previous_rentables_rate = previous_rentables / window_span
    throughput_ratio = (recent_rate / previous_rate) if previous_rate > 0.0 else 1.0
    amazon_throughput_ratio = (recent_amazon_rate / previous_amazon_rate) if previous_amazon_rate > 0.0 else 1.0
    normal_throughput_ratio = (recent_normal_rate / previous_normal_rate) if previous_normal_rate > 0.0 else 1.0
    slowdown = previous_rate > 0.0 and recent_rate < (previous_rate * 0.85)
    recovery = previous_rate <= 0.0 or recent_rate > (previous_rate * 1.10)
    stalled = recent_done == 0 and previous_done > 0
    amazon_profit_yield = (recent_rentables / recent_amazon_done) if recent_amazon_done > 0 else 0.0
    amazon_save_yield = (recent_guardadas / recent_amazon_done) if recent_amazon_done > 0 else 0.0
    flow_balance = (recent_normal_rate / max(0.25, recent_amazon_rate)) if recent_amazon_rate > 0.0 else recent_normal_rate

    return {
        "recent_units": recent_units,
        "previous_units": previous_units,
        "recent_rate": recent_rate,
        "previous_rate": previous_rate,
        "recent_normal_units": recent_normal_units,
        "previous_normal_units": previous_normal_units,
        "recent_normal_rate": recent_normal_rate,
        "previous_normal_rate": previous_normal_rate,
        "recent_amazon_units": recent_amazon_units,
        "previous_amazon_units": previous_amazon_units,
        "recent_amazon_rate": recent_amazon_rate,
        "previous_amazon_rate": previous_amazon_rate,
        "recent_guardadas": recent_guardadas,
        "previous_guardadas": previous_guardadas,
        "recent_guardadas_rate": recent_guardadas_rate,
        "previous_guardadas_rate": previous_guardadas_rate,
        "recent_rentables": recent_rentables,
        "previous_rentables": previous_rentables,
        "recent_rentables_rate": recent_rentables_rate,
        "previous_rentables_rate": previous_rentables_rate,
        "throughput_ratio": throughput_ratio,
        "amazon_throughput_ratio": amazon_throughput_ratio,
        "normal_throughput_ratio": normal_throughput_ratio,
        "recent_done": recent_done,
        "previous_done": previous_done,
        "recent_normal_done": recent_normal_done,
        "previous_normal_done": previous_normal_done,
        "recent_amazon_done": recent_amazon_done,
        "previous_amazon_done": previous_amazon_done,
        "amazon_profit_yield": amazon_profit_yield,
        "amazon_save_yield": amazon_save_yield,
        "flow_balance": flow_balance,
        "slowdown": slowdown,
        "recovery": recovery,
        "stalled": stalled,
    }


async def _compute_device_recommended_capacity(
    session: AsyncSession,
    *,
    device: WorkerDevice,
    profile: str,
    mode: str,
    cpu_cores: int | None,
    ram_total_mb: int | None,
    cpu_percent: float | None,
    ram_percent: float | None,
    current_normal: int | None,
    current_amazon: int | None,
    current_sleep_seconds: int | None,
    force: bool = False,
) -> tuple[int, int, int, datetime | None]:
    # Valor por defecto defensivo para evitar referencias sin asignación
    # en rutas inesperadas durante ajustes automáticos.
    target_load = 1.0
    normalized_profile = _normalize_automation_profile(profile)
    capacity_limits = _resolve_device_capacity_limits(device=device, cpu_cores=cpu_cores, ram_total_mb=ram_total_mb)
    max_normal = int(capacity_limits["normal_max"])
    max_amazon = int(capacity_limits["amazon_max"])
    max_combined = int(capacity_limits["combined_max"])
    amazon_slot_weight = max(1, int(capacity_limits.get("amazon_slot_weight") or 1))

    mode_norm = str(mode or "off").strip().lower()
    current_normal_floor = 0 if mode_norm == "both" else 1
    current_normal_int = max(current_normal_floor, min(max_normal, int(current_normal if current_normal is not None else 1)))
    current_amazon_int = max(1, min(max_amazon, int(current_amazon if current_amazon is not None else 1)))
    current_sleep_int = max(5, min(3600, int(current_sleep_seconds or 60)))

    if normalized_profile == "manual":
        return current_normal_int, current_amazon_int, current_sleep_int, None

    if mode_norm == "off":
        return current_normal_int, current_amazon_int, current_sleep_int, None

    profile_cfg = _AUTOMATION_PROFILES[normalized_profile]
    base_normal = max(1, int(math.ceil(max_normal * float(profile_cfg["scale"] or 0.0))))
    base_amazon = max(1, int(math.ceil(max_amazon * float(profile_cfg["scale"] or 0.0))))
    if mode_norm == "normal":
        hardware_base_slots = base_normal
    elif mode_norm == "amazon":
        hardware_base_slots = base_amazon
    else:
        hardware_base_slots = min(max_combined, base_normal + (base_amazon * amazon_slot_weight))

    cpu_now = float(cpu_percent) if cpu_percent is not None else 0.0
    ram_now = float(ram_percent) if ram_percent is not None else 0.0
    cpu_target = float(profile_cfg["cpu_target"] or 0.0)
    ram_target = float(profile_cfg["ram_target"] or 0.0)
    cpu_band = float(profile_cfg["cpu_band"] or 0.0)
    ram_band = float(profile_cfg["ram_band"] or 0.0)
    # Scrapers web son I/O bound — CPU siempre baja aunque haya 200 Chromiums.
    # Usar solo RAM como métrica de presión real; ignorar CPU en la evaluación.
    load_percent = ram_now
    load_target = ram_target
    load_band_size = ram_band
    base_sleep = max(5, min(3600, int(profile_cfg["sleep_seconds"] or current_sleep_int)))
    sleep_step = max(5, int(profile_cfg["sleep_step"] or 5))
    cooldown_seconds = max(0, int(profile_cfg["cooldown_seconds"] or 0))
    current_total_slots = _mode_current_slots(
        mode_norm,
        current_normal_int,
        current_amazon_int,
        max_normal=max_normal,
        max_amazon=max_amazon,
        amazon_slot_weight=amazon_slot_weight,
    )
    mode_slots_max = _mode_max_slots(
        mode_norm,
        max_normal=max_normal,
        max_amazon=max_amazon,
        amazon_slot_weight=amazon_slot_weight,
    )
    mode_min_slots = _mode_min_slots(mode_norm, amazon_slot_weight=amazon_slot_weight)
    desired_sleep = current_sleep_int

    now_dt = _now()
    feedback = await _collect_device_recent_feedback(session, device, now=now_dt)
    last_adjusted_at = getattr(device, "automation_last_adjusted_at", None)
    can_adjust = force or last_adjusted_at is None or (now_dt - last_adjusted_at) >= timedelta(seconds=cooldown_seconds)

    # Solo RAM — scrapers son I/O bound, CPU irrelevante para scaling
    high_pressure = ram_now >= (ram_target + (ram_band / 2.0))
    severe_pressure = ram_now >= (ram_target + ram_band)
    low_pressure = ram_now <= max(0.0, ram_target - (ram_band / 2.0))
    very_low_pressure = ram_now <= max(0.0, ram_target - ram_band)
    slowdown = bool(feedback.get("slowdown"))
    stalled = bool(feedback.get("stalled"))
    recovery = bool(feedback.get("recovery"))
    throughput_ratio = float(feedback.get("throughput_ratio") or 1.0)
    recent_normal_rate = float(feedback.get("recent_normal_rate") or 0.0)
    recent_amazon_rate = float(feedback.get("recent_amazon_rate") or 0.0)
    recent_guardadas_rate = float(feedback.get("recent_guardadas_rate") or 0.0)
    recent_rentables_rate = float(feedback.get("recent_rentables_rate") or 0.0)
    amazon_profit_yield = float(feedback.get("amazon_profit_yield") or 0.0)
    amazon_save_yield = float(feedback.get("amazon_save_yield") or 0.0)
    amazon_throughput_ratio = float(feedback.get("amazon_throughput_ratio") or 1.0)
    normal_throughput_ratio = float(feedback.get("normal_throughput_ratio") or 1.0)
    flow_balance = float(feedback.get("flow_balance") or 0.0)
    # Scrapers web son I/O bound — usar solo RAM para medir presión real.
    # CPU siempre está baja aunque haya 200 Chromiums esperando respuesta de red.
    load_percent = ram_now
    target_load = max(1.0, ram_target)
    load_utilization = (load_percent / target_load) if target_load > 0.0 else 0.0
    load_band = _classify_load_band(load_percent, cpu_target=ram_target, cpu_band=ram_band)
    mild_pressure_band = load_band in {"cautela", "presion", "critico", "emergencia"}
    medium_pressure_band = load_band in {"presion", "critico", "emergencia"}
    high_pressure_band = load_band in {"critico", "emergencia"}
    severe_pressure_band = load_band == "emergencia"
    severe_slowdown = slowdown and throughput_ratio <= 0.60
    moderate_slowdown = slowdown and throughput_ratio <= 0.80
    fine_step = 1
    profitable_amazon_flow = recent_rentables_rate > 0.0 or amazon_profit_yield >= 0.15
    productive_amazon_flow = profitable_amazon_flow or recent_guardadas_rate >= 0.20 or amazon_save_yield >= 0.35
    strong_profitability = recent_rentables_rate >= 0.10 or amazon_profit_yield >= 0.20
    strong_normal_supply = recent_normal_rate >= max(1.0, recent_amazon_rate * 1.20)
    weak_normal_supply = recent_normal_rate < max(0.75, recent_amazon_rate * 0.60)
    comparator_priority_ready = productive_amazon_flow or strong_normal_supply or flow_balance >= 1.15
    comparator_fast_lane = productive_amazon_flow and not slowdown and amazon_throughput_ratio >= 0.85

    activity_samples = int(feedback.get("recent_done") or 0) + int(feedback.get("previous_done") or 0)
    measured_slots = hardware_base_slots
    if current_total_slots > 0 and load_percent > 0.0:
        load_ratio = load_percent / max(1.0, float(target_load or 0.0))
        inferred_slots = int(round(current_total_slots / max(0.35, load_ratio)))
        measured_slots = _clamp_int(inferred_slots, mode_min_slots, mode_slots_max)
        # Peso del hardware_base vs inferred depende de en qué lado del target estamos:
        # - Sobrepresión (lr>=1):  hw_base casi sin peso → baja rápido hacia el inferred
        # - Por debajo del target: hw_base con peso decreciente según lr → deja subir
        if load_ratio >= 1.0:
            # Sobrepresión: confiar casi totalmente en el inferred para bajar rápido
            hw_weight = max(0.0, 0.15 * (1.0 - min(1.0, (load_ratio - 1.0) * 2.0)))
        else:
            # Por debajo del target: a menor lr (más margen disponible) menos ancla el hw_base
            # lr=0 → hw_weight=0.10 (inferred domina, sube agresivo)
            # lr=0.5 → hw_weight=0.40
            # lr=0.9 → hw_weight=0.60
            hw_weight = 0.10 + 0.55 * load_ratio

        measured_slots = _clamp_int(
            int(round((hardware_base_slots * hw_weight) + (inferred_slots * (1.0 - hw_weight)))),
            mode_min_slots,
            mode_slots_max,
        )

    if severe_slowdown:
        measured_slots = max(mode_min_slots, measured_slots - 1)
    elif moderate_slowdown and measured_slots > mode_min_slots:
        measured_slots = max(mode_min_slots, measured_slots)

    target_slots = _clamp_int(measured_slots, mode_min_slots, mode_slots_max)
    flow_bonus_slots = 0
    if mode_norm == "both":
        if low_pressure and comparator_priority_ready:
            flow_bonus_slots += 1
        if very_low_pressure and comparator_fast_lane:
            flow_bonus_slots += 1
        if very_low_pressure and strong_profitability:
            flow_bonus_slots += 1
        flow_bonus_slots = min(max(0, int(profile_cfg.get("flow_bonus_max") or 0)), flow_bonus_slots)
        if flow_bonus_slots > 0:
            target_slots = min(mode_slots_max, target_slots + flow_bonus_slots)

    both_slot_cap = profile_cfg.get("both_slot_cap")
    if mode_norm == "both" and both_slot_cap is not None:
        weighted_both_cap = max(mode_min_slots, int(both_slot_cap) + max(0, amazon_slot_weight - 1))
        target_slots = min(target_slots, weighted_both_cap)

    opportunistic_slot_bonus = 0
    if mode_norm == "both":
        opportunistic_slot_bonus = max(0, int(profile_cfg.get("opportunistic_slot_bonus") or 0))
        if opportunistic_slot_bonus > 0:
            if very_low_pressure and not slowdown and throughput_ratio >= 0.95:
                target_slots = min(mode_slots_max, target_slots + opportunistic_slot_bonus)
            elif low_pressure and not slowdown and throughput_ratio >= 0.90:
                target_slots = min(mode_slots_max, target_slots + 1)

    slot_step = max(1, int(math.ceil(target_slots * 0.05)))
    severe_slot_step = max(slot_step + 1, int(math.ceil(target_slots * 0.12)))
    ramp_up_step = fine_step
    sleep_recovery_step = max(5, sleep_step // 2)

    if normalized_profile == "alto":
        ramp_up_step = max(1, int(math.ceil(target_slots * 0.08)))
        slot_step = max(slot_step, 2)
        severe_slot_step = max(severe_slot_step, int(math.ceil(target_slots * 0.16)))
        sleep_recovery_step = sleep_step
    elif normalized_profile == "extremo":
        ramp_up_step = max(2, int(math.ceil(target_slots * 0.15)))
        slot_step = max(slot_step + 1, int(math.ceil(target_slots * 0.12)))
        severe_slot_step = max(severe_slot_step, int(math.ceil(target_slots * 0.22)))
        sleep_recovery_step = sleep_step

    slot_gap = max(0, target_slots - current_total_slots)
    fill_up_step = ramp_up_step
    if slot_gap > 0:
        if very_low_pressure and load_utilization <= 0.45:
            fill_up_step = max(fill_up_step, min(slot_gap, max(2, int(math.ceil(slot_gap * 0.60)))))
        elif low_pressure and load_utilization <= 0.70:
            fill_up_step = max(fill_up_step, min(slot_gap, max(1, int(math.ceil(slot_gap * 0.40)))))

    desired_total_slots = min(target_slots, current_total_slots)

    if can_adjust:
        desired_total_slots = current_total_slots
        desired_sleep = current_sleep_int

        if severe_pressure or load_band == "emergencia" or (stalled and high_pressure):
            # Ir directo al target calculado (que ya es bajo porque measured_slots usa inferred)
            desired_total_slots = max(mode_min_slots, min(target_slots, current_total_slots - severe_slot_step))
            desired_sleep = min(3600, max(base_sleep, current_sleep_int + sleep_step))
        elif high_pressure or load_band == "critico" or (severe_slowdown and medium_pressure_band):
            desired_total_slots = max(mode_min_slots, min(target_slots, current_total_slots - slot_step))
            desired_sleep = min(3600, max(base_sleep, current_sleep_int + max(5, sleep_step // 2)))
        elif normalized_profile == "extremo" and load_band == "cautela" and not slowdown and current_total_slots < target_slots and throughput_ratio >= 0.90:
            desired_total_slots = min(target_slots, current_total_slots + fine_step)
            desired_sleep = max(base_sleep, current_sleep_int - sleep_recovery_step)
        elif load_band == "presion":
            desired_total_slots = max(mode_min_slots, current_total_slots - fine_step)
            desired_sleep = min(3600, max(base_sleep, current_sleep_int + max(5, sleep_step // 2)))
        elif load_band == "cautela" and moderate_slowdown:
            desired_total_slots = max(mode_min_slots, current_total_slots - fine_step)
            desired_sleep = min(3600, max(base_sleep, current_sleep_int + max(5, sleep_step // 2)))
        elif normalized_profile in {"alto", "extremo"} and moderate_slowdown and mild_pressure_band:
            desired_total_slots = max(mode_min_slots, current_total_slots - fine_step)
        elif mode_norm == "both" and comparator_priority_ready and load_band in {"estable", "cautela"} and current_total_slots < target_slots and amazon_throughput_ratio >= 0.85 and normal_throughput_ratio >= 0.80:
            desired_total_slots = min(target_slots, current_total_slots + max(fill_up_step, 1 + int(comparator_fast_lane)))
            desired_sleep = max(base_sleep, current_sleep_int - sleep_recovery_step)
        elif load_band == "estable" and low_pressure and current_total_slots < target_slots and (recovery or not slowdown):
            desired_total_slots = min(target_slots, current_total_slots + fill_up_step)
            desired_sleep = max(base_sleep, current_sleep_int - sleep_recovery_step)
        elif load_band == "estable" and very_low_pressure and current_total_slots < target_slots and throughput_ratio >= 0.95:
            desired_total_slots = min(target_slots, current_total_slots + fill_up_step)
            desired_sleep = base_sleep
        elif not high_pressure and current_sleep_int != base_sleep:
            if current_sleep_int > base_sleep:
                desired_sleep = max(base_sleep, current_sleep_int - 5)
            else:
                desired_sleep = min(base_sleep, current_sleep_int + 5)

        desired_total_slots = min(target_slots, desired_total_slots)

    mixed_min_normal_slots = 1
    mixed_min_normal_per_amazon = None
    if mode_norm == "both":
        # Ratio dinámico: cuántos scrapers normales por cada slot Amazon,
        # proporcional al backlog pendiente (scrape_ratio / amazon_ratio).
        scrape_ratio = float(getattr(device, "_dynamic_scrape_ratio", None) or 0.0)
        amazon_ratio = float(getattr(device, "_dynamic_amazon_ratio", None) or 0.0)
        if scrape_ratio > 0 and amazon_ratio > 0:
            # normal_per_amazon = scrape_ratio / amazon_ratio
            # Si hay 10% scraping y 90% Amazon → 0.11 normales por cada Amazon
            # Si hay 50/50 → 1.0 normal por Amazon
            dynamic_ratio = scrape_ratio / amazon_ratio
            mixed_min_normal_per_amazon = max(0.1, min(5.0, dynamic_ratio))
        else:
            mixed_min_normal_per_amazon = float(profile_cfg.get("min_normal_per_amazon") or 0.0) or None
        if mixed_min_normal_per_amazon is not None and comparator_priority_ready:
            if mixed_min_normal_per_amazon < 1.0:
                mixed_min_normal_per_amazon *= 0.75
        if mixed_min_normal_per_amazon is not None and comparator_fast_lane:
            if mixed_min_normal_per_amazon < 1.0:
                mixed_min_normal_per_amazon *= 0.75
        if mixed_min_normal_per_amazon is not None and strong_profitability and very_low_pressure:
            if mixed_min_normal_per_amazon < 1.0:
                mixed_min_normal_per_amazon = min(mixed_min_normal_per_amazon, 0.18)
        elif mixed_min_normal_per_amazon is not None and productive_amazon_flow and low_pressure:
            if mixed_min_normal_per_amazon < 1.0:
                mixed_min_normal_per_amazon = min(mixed_min_normal_per_amazon, 0.25)
        elif mixed_min_normal_per_amazon is not None and weak_normal_supply and not productive_amazon_flow:
            mixed_min_normal_per_amazon = max(mixed_min_normal_per_amazon, 0.85)
        if mixed_min_normal_per_amazon is not None and very_low_pressure and not slowdown and throughput_ratio >= 0.95:
            if mixed_min_normal_per_amazon < 1.0:
                mixed_min_normal_per_amazon = min(mixed_min_normal_per_amazon, 0.25)

    normal, amazon = _distribute_slots_for_mode(
        mode=mode_norm,
        total_slots=desired_total_slots,
        max_normal=max_normal,
        max_amazon=max_amazon,
        current_normal=current_normal_int,
        current_amazon=current_amazon_int,
        min_normal_slots=mixed_min_normal_slots,
        min_normal_per_amazon=mixed_min_normal_per_amazon,
        amazon_slot_weight=amazon_slot_weight,
    )
    normal, amazon = _fit_mode_capacity_budget(
        mode=mode_norm,
        normal=normal,
        amazon=amazon,
        capacity_limits=capacity_limits,
    )
    _AUTOMATION_RUNTIME_FEEDBACK[str(device.id)] = {
        "updated_at": now_dt.isoformat(),
        "profile": normalized_profile,
        "mode": mode_norm,
        "amazon_slot_weight": amazon_slot_weight,
        "load_band": load_band,
        "cpu_percent": cpu_now,
        "ram_percent": ram_now,
        "throughput_ratio": throughput_ratio,
        "amazon_throughput_ratio": amazon_throughput_ratio,
        "normal_throughput_ratio": normal_throughput_ratio,
        "recent_normal_rate": recent_normal_rate,
        "recent_amazon_rate": recent_amazon_rate,
        "recent_guardadas_rate": recent_guardadas_rate,
        "recent_rentables_rate": recent_rentables_rate,
        "amazon_profit_yield": amazon_profit_yield,
        "amazon_save_yield": amazon_save_yield,
        "flow_balance": flow_balance,
        "productive_amazon_flow": productive_amazon_flow,
        "strong_profitability": strong_profitability,
        "comparator_priority_ready": comparator_priority_ready,
        "target_slots": int(target_slots),
        "desired_total_slots": int(desired_total_slots),
        "flow_bonus_slots": int(flow_bonus_slots),
        "fill_up_step": int(fill_up_step),
        "min_normal_per_amazon": mixed_min_normal_per_amazon,
        "recommended_normal": int(normal),
        "recommended_amazon": int(amazon),
        "recommended_sleep_seconds": int(_clamp_int(desired_sleep, 5, 3600)),
    }
    return normal, amazon, _clamp_int(desired_sleep, 5, 3600), (now_dt if (force or can_adjust) and (desired_total_slots != current_total_slots or desired_sleep != current_sleep_int or force) else last_adjusted_at)


async def _apply_device_automation(session: AsyncSession, device: WorkerDevice, *, force: bool = False) -> bool:
    profile = _normalize_automation_profile(getattr(device, "automation_profile", None))
    if profile == "apagado":
        changed = False
        if getattr(device, "automation_profile", None) != "apagado":
            device.automation_profile = "apagado"
            changed = True
        if str(device.mode or "off").strip().lower() != "off":
            device.mode = "off"
            changed = True
        if getattr(device, "automation_last_adjusted_at", None) is not None:
            device.automation_last_adjusted_at = None
            changed = True
        return changed

    if profile == "manual":
        changed = False
        if getattr(device, "automation_profile", None) != "manual":
            device.automation_profile = "manual"
            changed = True
        if getattr(device, "automation_last_adjusted_at", None) is not None:
            device.automation_last_adjusted_at = None
            changed = True
        return changed

    cpu_cores = getattr(device, "cpu_cores", None)
    cpu_percent = getattr(device, "cpu_percent", None)
    ram_total_mb = getattr(device, "ram_total_mb", None)
    ram_percent = getattr(device, "ram_percent", None)

    if _is_local_device_name(device.name):
        # Para el worker local preferimos las métricas del heartbeat del worker
        # (que mide el host real vía psutil), no las del container backend.
        # Solo usamos _current_system_capacity() como fallback cuando no hay
        # datos de heartbeat recientes (worker recién arrancado o sin datos).
        heartbeat_fresh = (
            getattr(device, "last_heartbeat", None) is not None
            and (_now() - device.last_heartbeat).total_seconds() < 120
        )
        has_heartbeat_metrics = (
            heartbeat_fresh
            and cpu_percent is not None
            and ram_percent is not None
        )
        if not has_heartbeat_metrics:
            local_capacity = _current_system_capacity()
            # Sólo sobreescribimos las métricas ausentes, no las que ya vienen del heartbeat
            if cpu_cores is None:
                cpu_cores = local_capacity.get("cpu_cores")
            if cpu_percent is None:
                cpu_percent = local_capacity.get("cpu_percent")
            if ram_total_mb is None:
                ram_total_mb = local_capacity.get("ram_total_mb")
            if ram_percent is None:
                ram_percent = local_capacity.get("ram_percent")

    # Ajuste de demanda: si el algoritmo de demanda indica urgencia crítica,
    # forzamos un perfil mínimo "ligero" para no apagar scrapers cuando hacen falta.
    # Si la demanda es abundante (stock para muchos días), permitimos reducir.
    demand_profile_override: str | None = None
    try:
        from app.demand_algorithm import compute_demand
        demand = await compute_demand(session)
        global_data = demand.get("global", {})
        by_prov = demand.get("by_provider", [])
        critical_provs = sum(1 for p in by_prov if p.get("demand_state") == "critica")
        low_provs = sum(1 for p in by_prov if p.get("demand_state") == "baja")
        abundant_provs = sum(1 for p in by_prov if p.get("demand_state") == "abundante")
        total_provs = max(1, len(by_prov))
        # Si >30% de proveedores en estado crítico o bajo → subir mínimo a ligero
        urgent_ratio = (critical_provs + low_provs) / total_provs
        abundant_ratio = abundant_provs / total_provs
        if urgent_ratio >= 0.30 and profile in {"ligero"}:
            demand_profile_override = "medio"
        elif urgent_ratio >= 0.50 and profile in {"medio"}:
            demand_profile_override = "alto"
        elif abundant_ratio >= 0.80 and profile in {"extremo"}:
            demand_profile_override = "alto"
        # El algoritmo de demanda solo puede SUBIR el perfil, nunca bajarlo.
        # El perfil configurado por el usuario es el mínimo garantizado.
        _PROFILE_ORDER = ["ligero", "medio", "alto", "extremo"]
        if demand_profile_override:
            orig_idx = _PROFILE_ORDER.index(profile) if profile in _PROFILE_ORDER else 0
            over_idx = _PROFILE_ORDER.index(demand_profile_override) if demand_profile_override in _PROFILE_ORDER else 0
            if over_idx > orig_idx:
                profile = demand_profile_override
    except Exception:
        pass

    # ── Balance dinámico scrapers vs comparadores ────────────────────────────────
    # Calcula cuánto trabajo hay de cada tipo y ajusta el modo del dispositivo
    # si está en "both" para que el reparto de slots sea proporcional al backlog.
    effective_mode = str(device.mode or "off")
    if effective_mode == "both":
        try:
            from sqlalchemy import text as _t2
            r_urls = await session.execute(_t2("""
                SELECT COUNT(*) FROM scraper_url_catalog c
                LEFT JOIN scraping_state s ON s.url = c.url AND s.estado IN ('completado','fallido')
                WHERE c.activa = TRUE AND s.url IS NULL
            """))
            urls_pending = int(r_urls.scalar() or 0)
            r_amz = await session.execute(_t2("""
                SELECT COUNT(*) FROM productos_scrapeados p
                WHERE NOT EXISTS (
                    SELECT 1 FROM comparaciones_amazon ca WHERE ca.producto_id = p.id
                ) AND (p.nombre IS NOT NULL AND p.nombre != '')
            """))
            amazon_pending = int(r_amz.scalar() or 0)
            # Ratio: qué fracción del trabajo total es scraping vs comparación
            total_pending = max(1, urls_pending + amazon_pending)
            scrape_ratio = urls_pending / total_pending   # 0..1
            amazon_ratio = amazon_pending / total_pending  # 0..1
            # Si casi todo el trabajo es comparación (>90%) y hay poca URL nueva → modo amazon
            if scrape_ratio < 0.05 and amazon_pending > 1000:
                effective_mode = "amazon"
            # Si casi todo es URL nueva (>80%) → modo normal
            elif scrape_ratio > 0.80 and urls_pending > 500:
                effective_mode = "normal"
            # En caso contrario: both — ajustar min_normal_per_amazon según ratio
            # Si Amazon tiene 10x más trabajo, necesita 10x más slots relativos
            # Lo guardamos en device para que _compute_device_recommended_capacity lo use
            if scrape_ratio > 0 and amazon_ratio > 0:
                device._dynamic_scrape_ratio = scrape_ratio
                device._dynamic_amazon_ratio = amazon_ratio
        except Exception:
            pass

    normal, amazon, sleep_seconds, adjusted_at = await _compute_device_recommended_capacity(
        session,
        device=device,
        profile=profile,
        mode=effective_mode,
        cpu_cores=cpu_cores,
        ram_total_mb=ram_total_mb,
        cpu_percent=cpu_percent,
        ram_percent=ram_percent,
        current_normal=getattr(device, "normal_concurrency", None),
        current_amazon=getattr(device, "amazon_processes", None),
        current_sleep_seconds=getattr(device, "sleep_seconds", None),
        force=force,
    )

    changed = False
    if getattr(device, "automation_profile", None) != profile:
        device.automation_profile = profile
        changed = True
    if int(device.normal_concurrency if device.normal_concurrency is not None else 1) != int(normal):
        device.normal_concurrency = int(normal)
        changed = True
    if int(device.amazon_processes if device.amazon_processes is not None else 1) != int(amazon):
        device.amazon_processes = int(amazon)
        changed = True
    if int(device.sleep_seconds or 60) != int(sleep_seconds):
        device.sleep_seconds = int(sleep_seconds)
        changed = True
    if getattr(device, "automation_last_adjusted_at", None) != adjusted_at:
        device.automation_last_adjusted_at = adjusted_at
        changed = True
    return changed


def _pick_metric_float(live: dict | None, key: str, db_val: Any) -> float | None:
    """Devuelve live[key] si está disponible, si no el valor de DB, si no None."""
    if live is not None and live.get(key) is not None:
        return float(live[key])
    if db_val is not None:
        return float(db_val)
    return None


def _pick_metric_int(live: dict | None, key: str, db_val: Any) -> int | None:
    """Devuelve live[key] si está disponible, si no el valor de DB, si no None."""
    if live is not None and live.get(key) is not None:
        return int(live[key])
    if db_val is not None:
        return int(db_val)
    return None


def _serialize_device(d: WorkerDevice, *, include_sensitive: bool = False) -> dict[str, Any]:
    capacity_limits = _resolve_device_capacity_limits(device=d)
    online = _is_online(d.last_seen)
    is_local_device = _is_local_device_name(d.name)
    # Para el dispositivo local fusionamos métricas en vivo (procesos del backend) con los datos del heartbeat
    # del contenedor worker (que puede correr en un proceso/contenedor separado). Tomamos el máximo de ambas fuentes.
    # Para workers remotos usamos únicamente lo último reportado por heartbeat.
    if is_local_device:
        local_act = _get_local_runtime_activity()
        worker_act = _get_worker_runtime_activity(d.id, online=online)
        if worker_act:
            runtime_activity: dict[str, Any] | None = {
                "active_normal_scrapers": max(
                    int(local_act.get("active_normal_scrapers") or 0),
                    int(worker_act.get("active_normal_scrapers") or 0),
                ),
                "active_amazon_scrapers": max(
                    int(local_act.get("active_amazon_scrapers") or 0),
                    int(worker_act.get("active_amazon_scrapers") or 0),
                ),
                "updated_at": worker_act.get("updated_at") or local_act.get("updated_at"),
            }
        else:
            runtime_activity = local_act
    else:
        runtime_activity = _get_worker_runtime_activity(d.id, online=online)
    live = get_local_system_metrics() if is_local_device else None
    payload: dict[str, Any] = {
        "id": d.id,
        "name": d.name,
        "enabled": bool(d.enabled),
        "mode": d.mode,
        "automation_profile": _normalize_automation_profile(getattr(d, "automation_profile", None)),
        "normal_concurrency": int(d.normal_concurrency if d.normal_concurrency is not None else 1),
        "amazon_processes": int(d.amazon_processes if d.amazon_processes is not None else 1),
        "sleep_seconds": int(d.sleep_seconds or 60),
        "url_order": str(getattr(d, "url_order", None) or "mixto"),
        "url_order_mode": str(getattr(d, "url_order_mode", None) or "manual"),
        "region": getattr(d, "region", None) or None,
        "normal_capacity_max": int(capacity_limits["normal_max"]),
        "amazon_capacity_max": int(capacity_limits["amazon_max"]),
        "combined_capacity_max": int(capacity_limits["combined_max"]),
        "amazon_slot_weight": int(capacity_limits.get("amazon_slot_weight") or 1),
        "created_at": d.created_at.isoformat() if d.created_at else None,
        "synced_at": d.synced_at.isoformat() if getattr(d, "synced_at", None) else None,
        "automation_last_adjusted_at": d.automation_last_adjusted_at.isoformat() if getattr(d, "automation_last_adjusted_at", None) else None,
        "automation_feedback": _AUTOMATION_RUNTIME_FEEDBACK.get(str(d.id)),
        "synced": bool(getattr(d, "synced_at", None)),
        "last_seen": d.last_seen.isoformat() if d.last_seen else None,
        "last_heartbeat": d.last_heartbeat.isoformat() if getattr(d, "last_heartbeat", None) else None,
        "online": online,
        "os_platform": getattr(d, "os_platform", None),
        "cpu_percent": _pick_metric_float(live, "cpu_percent", getattr(d, "cpu_percent", None)),
        "cpu_cores": _pick_metric_int(live, "cpu_cores", getattr(d, "cpu_cores", None)),
        "ram_mb": int(d.ram_mb) if include_sensitive and getattr(d, "ram_mb", None) is not None else None,
        "ram_used_mb": _pick_metric_int(live, "ram_used_mb", getattr(d, "ram_used_mb", None)),
        "ram_total_mb": _pick_metric_int(live, "ram_total_mb", getattr(d, "ram_total_mb", None)),
        "ram_percent": _pick_metric_float(live, "ram_percent", getattr(d, "ram_percent", None)),
        "uptime_seconds": int(d.uptime_seconds) if getattr(d, "uptime_seconds", None) is not None else None,
        "active_normal_scrapers": int(runtime_activity.get("active_normal_scrapers") or 0) if runtime_activity else 0,
        "active_amazon_scrapers": int(runtime_activity.get("active_amazon_scrapers") or 0) if runtime_activity else 0,
        "active_scrapers_updated_at": runtime_activity.get("updated_at").isoformat() if runtime_activity and runtime_activity.get("updated_at") else None,
        "protected": is_local_device,
    }
    if include_sensitive:
        payload["last_ip"] = d.last_ip
        payload["last_error"] = d.last_error
    return payload


async def _cleanup_stale_locks(session: AsyncSession) -> None:
    """Elimina locks antiguos para evitar bloqueos eternos si un worker cae.

    Ajustable con:
    - KS_URL_LOCK_TTL_SECONDS (default 21600 = 6h)
    - KS_PRODUCT_LOCK_TTL_SECONDS (default 43200 = 12h)
    """

    now = _now()
    url_ttl = max(60, _env_int("KS_URL_LOCK_TTL_SECONDS", 300))
    prod_ttl = max(60, _env_int("KS_PRODUCT_LOCK_TTL_SECONDS", 600))

    try:
        await session.execute(delete(UrlEnProceso).where(UrlEnProceso.fecha_inicio < (now - timedelta(seconds=url_ttl))))
    except Exception:
        pass

    try:
        await session.execute(
            delete(ProductoEnProceso).where(ProductoEnProceso.fecha_inicio < (now - timedelta(seconds=prod_ttl)))
        )
    except Exception:
        pass


def _is_online(last_seen: datetime | None) -> bool:
    if not last_seen:
        return False
    return (_now() - last_seen) <= timedelta(seconds=int(os.getenv("KS_WORKER_ONLINE_SEC", "120")))


def _record_worker_runtime_activity(
    device_id: str,
    *,
    active_normal_scrapers: int | None,
    active_amazon_scrapers: int | None,
) -> None:
    if active_normal_scrapers is None and active_amazon_scrapers is None:
        return

    now = _now()
    normal = max(0, int(active_normal_scrapers or 0))
    amazon = max(0, int(active_amazon_scrapers or 0))

    _WORKER_RUNTIME_ACTIVITY[device_id] = {
        "active_normal_scrapers": normal,
        "active_amazon_scrapers": amazon,
        "updated_at": now,
    }

    # Guardar el pico máximo observado en una ventana de 60s.
    # Varios remote_worker comparten device_id y mandan heartbeats desfasados;
    # el pico de la ventana es la mejor aproximación del total real activo.
    _window = 60
    prev = _WORKER_SCRAPER_TOTALS.get(device_id, {})
    prev_upd = prev.get("updated_at")
    if isinstance(prev_upd, datetime) and (now - prev_upd).total_seconds() < _window:
        new_normal = max(int(prev.get("normal") or 0), normal)
        new_amazon = max(int(prev.get("amazon") or 0), amazon)
    else:
        new_normal = normal
        new_amazon = amazon

    _WORKER_SCRAPER_TOTALS[device_id] = {
        "normal": new_normal,
        "amazon": new_amazon,
        "updated_at": now,
    }


def _count_local_processes_by_cmd_substrings(substrings: list[str]) -> int:
    count = 0
    try:
        for proc in psutil.process_iter(attrs=["cmdline"]):
            cmd_list = proc.info.get("cmdline") or []
            if not cmd_list:
                continue

            first = str(cmd_list[0] or "").lower()
            if "xvfb-run" in first or first.endswith("/xvfb-run"):
                continue
            if first in {"bash", "/bin/bash", "sh", "/bin/sh"}:
                continue
            if "python" not in first:
                continue

            cmdline = " ".join(str(part) for part in cmd_list)
            if any(token in cmdline for token in substrings):
                count += 1
    except Exception:
        return 0
    return count


def _get_local_runtime_activity() -> dict[str, Any]:
    general_mgr = int(scraper_job_manager.get_running_count() or 0)
    amazon_mgr = int(amazon_scraper_job_manager.get_running_count() or 0)

    general_ps = _count_local_processes_by_cmd_substrings([
        "-m app.run_scraper_batch",
        "app.run_scraper_batch",
        "run_scraper_batch",
    ])
    amazon_ps = _count_local_processes_by_cmd_substrings([
        "-m app.amazon_scraper",
        "app.amazon_scraper",
        "amazon_scraper",
    ])

    return {
        "active_normal_scrapers": max(general_mgr, general_ps),
        "active_amazon_scrapers": max(amazon_mgr, amazon_ps),
        "updated_at": _now(),
    }


def _get_worker_runtime_activity(device_id: str, *, online: bool) -> dict[str, Any] | None:
    if not online:
        _WORKER_RUNTIME_ACTIVITY.pop(device_id, None)
        return None

    entry = _WORKER_RUNTIME_ACTIVITY.get(device_id)
    if not entry:
        return None

    ttl_seconds = max(15, int(os.getenv("KS_WORKER_ONLINE_SEC", "120")))
    updated_at = entry.get("updated_at")
    if not isinstance(updated_at, datetime) or (_now() - updated_at) > timedelta(seconds=ttl_seconds):
        _WORKER_RUNTIME_ACTIVITY.pop(device_id, None)
        return None
    return entry


class DeviceCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class DeviceUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    enabled: bool | None = None
    mode: str | None = None  # off|normal|amazon|both
    automation_profile: str | None = Field(default=None)
    normal_concurrency: int | None = Field(default=None, ge=0, le=500)
    amazon_processes: int | None = Field(default=None, ge=1, le=500)
    sleep_seconds: int | None = Field(default=None, ge=5, le=3600)
    url_order: str | None = Field(default=None, max_length=2048)  # mixto|proveedor:<name>|personalizado:<json>
    url_order_mode: str | None = Field(default=None, pattern=r"^(manual|demand)$")  # manual|demand
    region: str | None = Field(default=None, max_length=10)  # "es"|"pt"|"se"|"be"|… o None/vacío para sin filtro
    synced: bool | None = None


class CommandCreateIn(BaseModel):
    command: str = Field(pattern=r"^(run_normal_once|run_amazon_once|run_both_once|stop_now|update_worker)$")
    payload: dict[str, Any] | None = None


class WorkerCommandDoneIn(BaseModel):
    status: str = Field(pattern=r"^(done|failed)$")
    result: dict[str, Any] | None = None
    error: str | None = None


class WorkerNextUrlOut(BaseModel):
    url: str


class WorkerNormalReportIn(BaseModel):
    idempotency_key: str = Field(min_length=8, max_length=128)
    url: str
    productos: list[dict] = Field(default_factory=list)
    fuente: str | None = None
    error: str | None = None
    collected_at: str | None = None  # ISO8601 opcional


class WorkerNextProductOut(BaseModel):
    producto_id: str
    nombre: str
    precio_proveedor: float | None = None


class WorkerAmazonReportIn(BaseModel):
    idempotency_key: str = Field(min_length=8, max_length=128)
    producto_id: str
    resultados: list[dict] = Field(default_factory=list)  # {nombre,url,imagen,precio}
    error: str | None = None
    collected_at: str | None = None  # ISO8601 opcional


class WorkerHeartbeatIn(BaseModel):
    cpu_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    cpu_cores: int | None = Field(default=None, ge=1, le=1024)
    ram_mb: int | None = Field(default=None, ge=0)
    ram_used_mb: int | None = Field(default=None, ge=0)
    ram_total_mb: int | None = Field(default=None, ge=1)
    ram_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    uptime_seconds: int | None = Field(default=None, ge=0)
    active_normal_scrapers: int | None = Field(default=None, ge=0, le=500)
    active_amazon_scrapers: int | None = Field(default=None, ge=0, le=500)
    active_command_ids: list[int] = Field(default_factory=list)
    os_platform: str | None = None  # "Windows", "Linux", "Darwin"


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    s = str(value).strip()
    if not s:
        return None
    # soporta sufijo Z
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(s)
    except Exception:
        return None
    # Normalizar a UTC naive para almacenamiento en DB (evita offset incorrecto si viene +01:00 etc.)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


# ------------------------
# Admin endpoints (panel)
# ------------------------


@router.get("/monitor/providers")
async def list_providers(session: AsyncSession = Depends(get_async_session)):
    """Devuelve la lista de dominios/proveedores distintos en scraper_url_catalog."""
    from sqlalchemy import text as _text
    try:
        result = await session.execute(_text(
            "SELECT DISTINCT regexp_replace(url, '^https?://(www\\.)?([^/]+).*', '\\2') AS domain "
            "FROM scraper_url_catalog WHERE activa = TRUE ORDER BY domain"
        ))
        return [r[0] for r in result.fetchall()]
    except Exception:
        return []


@router.get("/monitor/devices")
async def list_devices(
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
    include_unsynced: bool = Query(default=False),
):
    q = select(WorkerDevice)
    if not include_unsynced:
        # Only show devices that have successfully completed sync.
        # Exception: always show the local "Servidor" device.
        q = q.where(or_(WorkerDevice.synced_at.is_not(None), _local_device_sql_filter()))

    res = await session.execute(q.order_by(WorkerDevice.created_at.desc()).limit(500))
    rows = res.scalars().all()
    changed = False
    for d in rows:
        if await _apply_device_automation(session, d):
            changed = True
    if changed:
        await session.commit()
    return [_serialize_device(d, include_sensitive=True) for d in rows]


# ------------------------
# Public endpoints (monitor UI)
# ------------------------


@router.get("/monitor/devices-public")
async def list_devices_public(
    session: AsyncSession = Depends(get_async_session),
):
    """Lista dispositivos para el monitor sin requerir admin.

    IMPORTANTE: no expone claves de acceso ni datos sensibles (IP/errores).
    Se usa para que el monitor pueda sumar "TODOS" incluso cuando la UI
    no tiene authFetch disponible.
    """
    q = select(WorkerDevice).where(
        or_(WorkerDevice.synced_at.is_not(None), _local_device_sql_filter())
    )
    res = await session.execute(q.order_by(WorkerDevice.created_at.desc()).limit(500))
    rows = res.scalars().all()
    changed = False
    for d in rows:
        if await _apply_device_automation(session, d):
            changed = True
    if changed:
        await session.commit()
    return [_serialize_device(d, include_sensitive=False) for d in rows]


@router.get("/monitor/devices/{device_id}")
async def get_device(
    device_id: str,
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    res = await session.execute(select(WorkerDevice).where(WorkerDevice.id == device_id))
    d = res.scalar_one_or_none()
    if d is None:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado")
    if await _apply_device_automation(session, d):
        await session.commit()
    return _serialize_device(d, include_sensitive=True)


@router.post("/monitor/devices")
async def create_device(
    payload: DeviceCreateIn,
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    access_key = secrets.token_urlsafe(32)
    device = WorkerDevice(
        name=payload.name.strip(),
        access_key_hash=_hash_key(access_key),
        access_key_plain=None,
        access_key_plain_temp=access_key,
        access_key_plain_temp_expires=None,  # sin expiración
        enabled=True,
        mode="off",
        automation_profile="manual",
    )

    session.add(device)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="No se pudo crear el dispositivo (clave duplicada)")

    return {
        "device": {
            "id": device.id,
            "name": device.name,
            "enabled": device.enabled,
            "mode": device.mode,
            "automation_profile": device.automation_profile,
            "normal_concurrency": device.normal_concurrency,
            "amazon_processes": device.amazon_processes,
            "sleep_seconds": device.sleep_seconds,
            "created_at": device.created_at.isoformat() if device.created_at else None,
        },
        "access_key": access_key,
    }


@router.patch("/monitor/devices/{device_id}")
async def update_device(
    device_id: str,
    payload: DeviceUpdateIn,
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    res = await session.execute(select(WorkerDevice).where(WorkerDevice.id == device_id))
    device = res.scalar_one_or_none()
    if device is None:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado")

    if payload.name is not None:
        new_name = str(payload.name or "").strip()
        if not new_name:
            raise HTTPException(status_code=400, detail="name inválido")
        device.name = new_name

    if payload.enabled is not None:
        device.enabled = bool(payload.enabled)
    if payload.mode is not None:
        mode = str(payload.mode).strip().lower()
        if mode not in {"off", "normal", "amazon", "both"}:
            raise HTTPException(status_code=422, detail="mode inválido")
        device.mode = mode
    if payload.automation_profile is not None:
        device.automation_profile = _normalize_automation_profile(payload.automation_profile)
    capacity_limits = _resolve_device_capacity_limits(device=device)
    if payload.normal_concurrency is not None:
        device.normal_concurrency = _clamp_int(int(payload.normal_concurrency), 0, int(capacity_limits["normal_max"]))
    if payload.amazon_processes is not None:
        device.amazon_processes = _clamp_int(int(payload.amazon_processes), 1, int(capacity_limits["amazon_max"]))
    if payload.sleep_seconds is not None:
        device.sleep_seconds = int(payload.sleep_seconds)

    fitted_normal, fitted_amazon = _fit_mode_capacity_budget(
        mode=str(device.mode or "off"),
        normal=int(device.normal_concurrency or 0),
        amazon=int(device.amazon_processes or 0),
        capacity_limits=capacity_limits,
    )
    if str(device.mode or "off").strip().lower() == "both":
        device.normal_concurrency = fitted_normal
        device.amazon_processes = fitted_amazon

    if payload.url_order is not None:
        device.url_order = str(payload.url_order).strip()

    if payload.url_order_mode is not None:
        device.url_order_mode = str(payload.url_order_mode).strip().lower()

    if "region" in payload.model_fields_set:
        device.region = (str(payload.region).strip().lower() or None) if payload.region else None

    if payload.synced:
        device.synced_at = _now()

    await _apply_device_automation(session, device, force=True)

    await session.commit()
    return {"ok": True, "device": _serialize_device(device, include_sensitive=True)}


@router.get("/monitor/devices/{device_id}/commands/{command_id}")
async def get_command_status(
    device_id: str,
    command_id: int,
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    if await _requeue_stale_worker_commands(session, device_id=device_id):
        await session.commit()

    res = await session.execute(
        select(WorkerCommand).where(and_(WorkerCommand.id == command_id, WorkerCommand.device_id == device_id))
    )
    cmd = res.scalar_one_or_none()
    if cmd is None:
        raise HTTPException(status_code=404, detail="Comando no encontrado")

    return {
        "id": cmd.id,
        "device_id": cmd.device_id,
        "command": cmd.command,
        "status": cmd.status,
        "created_at": cmd.created_at.isoformat() if cmd.created_at else None,
        "sent_at": cmd.sent_at.isoformat() if cmd.sent_at else None,
        "finished_at": cmd.finished_at.isoformat() if cmd.finished_at else None,
        "error": cmd.error,
    }


@router.delete("/monitor/devices/{device_id}")
async def delete_device(
    device_id: str,
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    res = await session.execute(select(WorkerDevice).where(WorkerDevice.id == device_id))
    device = res.scalar_one_or_none()
    if device is None:
        return {"ok": True}

    if _is_local_device_name(device.name) and os.getenv("KS_LOCAL_WORKER_PROTECT", "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "y",
    }:
        raise HTTPException(status_code=403, detail="No se puede borrar el dispositivo local del servidor")

    # Cascades worker_commands via FK
    await session.execute(delete(WorkerDevice).where(WorkerDevice.id == device_id))
    await session.commit()
    return {"ok": True}


@router.post("/monitor/devices/{device_id}/commands")
async def enqueue_command(
    device_id: str,
    payload: CommandCreateIn,
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    # Ensure device exists
    res = await session.execute(select(WorkerDevice.id).where(WorkerDevice.id == device_id))
    if res.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado")

    cmd = WorkerCommand(device_id=device_id, command=payload.command, status="queued", payload=payload.payload)
    session.add(cmd)
    await session.commit()
    return {"ok": True, "command_id": cmd.id}


@router.post("/monitor/workers/update-all")
async def enqueue_update_all_workers(
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    """Encola actualización de runtime para todos los workers sincronizados."""
    rows = (
        await session.execute(
            select(WorkerDevice).where(WorkerDevice.synced_at.is_not(None)).order_by(WorkerDevice.created_at.asc())
        )
    ).scalars().all()

    command_ids: list[int] = []
    for device in rows:
        cmd = WorkerCommand(device_id=device.id, command="update_worker", status="queued", payload=None)
        session.add(cmd)
        await session.flush()
        command_ids.append(int(cmd.id))

    await session.commit()
    return {
        "ok": True,
        "revision": _worker_runtime_revision(),
        "queued": len(command_ids),
        "command_ids": command_ids,
    }


# ------------------------
# Worker endpoints (remote PCs)
# ------------------------


async def _get_device_by_key(
    *,
    worker_key: str | None,
    request: Request,
    session: AsyncSession,
) -> WorkerDevice:
    if not worker_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Falta X-Worker-Key")

    key_hash = _hash_key(worker_key)
    res = await session.execute(select(WorkerDevice).where(WorkerDevice.access_key_hash == key_hash))
    device = res.scalar_one_or_none()
    if device is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Worker key inválida")

    # update last seen
    device.last_seen = _now()
    try:
        device.last_ip = request.client.host if request.client else None
    except Exception:
        device.last_ip = None

    # Consider the device "synced" once it has successfully authenticated at least once.
    # This makes the onboarding flow smoother (device appears in monitor lists) while
    # still keeping unsynced junk out unless a real worker connects.
    if getattr(device, "synced_at", None) is None:
        device.synced_at = _now()

    return device


@router.get("/worker/config")
async def worker_get_config(
    request: Request,
    x_worker_key: str | None = Header(default=None, alias="X-Worker-Key"),
    session: AsyncSession = Depends(get_async_session),
):
    device = await _get_device_by_key(worker_key=x_worker_key, request=request, session=session)
    await _apply_device_automation(session, device)
    await session.commit()

    url_order_mode = str(getattr(device, "url_order_mode", None) or "manual").lower()
    device_region = (getattr(device, "region", None) or "").strip().lower() or None

    # Si el modo es demand, calcular los proveedores ordenados por demanda y región
    demand_providers: list[str] = []
    if url_order_mode == "demand":
        try:
            from app.demand_algorithm import compute_demand
            from app.links_manager import obtener_proveedores as _get_provs
            demand_result = await compute_demand(session)
            demand_map = {p["proveedor"]: p["score"] for p in demand_result.get("by_provider", [])}

            all_provs = _get_provs()
            # Filtrar por región del worker si está configurada
            if device_region:
                all_provs = [p for p in all_provs if (p.get("region") or "").lower() == device_region]
                # Si la región no tiene usuarios activos, reducir la urgencia a mínima para todos
                # (el score ya refleja esto porque UserProductView filtra por proveedor/region)

            # Ordenar por score de demanda descendente
            all_provs.sort(key=lambda p: -demand_map.get(str(p.get("dominio") or ""), 0.0))
            demand_providers = [str(p["dominio"]) for p in all_provs if p.get("dominio")]
        except Exception:
            pass

    cap = _resolve_device_capacity_limits(device=device)
    return {
        "device": {
            "id": device.id,
            "name": device.name,
            "enabled": bool(device.enabled),
            "mode": device.mode,
            "automation_profile": _normalize_automation_profile(getattr(device, "automation_profile", None)),
            "normal_concurrency": int(device.normal_concurrency if device.normal_concurrency is not None else 1),
            "amazon_processes": int(device.amazon_processes if device.amazon_processes is not None else 1),
            "normal_capacity_max": int(cap["normal_max"]),
            "amazon_capacity_max": int(cap["amazon_max"]),
            "sleep_seconds": int(device.sleep_seconds or 60),
            "url_order": str(getattr(device, "url_order", None) or "mixto"),
            "url_order_mode": url_order_mode,
            "region": device_region,
            # Lista de proveedores a usar cuando url_order_mode=demand (vacía si es manual)
            "demand_providers": demand_providers,
            "worker_runtime_revision": _worker_runtime_revision(),
            "worker_update_url": _worker_update_url(),
        }
    }


@router.post("/worker/heartbeat")
async def worker_heartbeat(
    payload: WorkerHeartbeatIn,
    request: Request,
    x_worker_key: str | None = Header(default=None, alias="X-Worker-Key"),
    session: AsyncSession = Depends(get_async_session),
):
    device = await _get_device_by_key(worker_key=x_worker_key, request=request, session=session)

    if payload.cpu_percent is not None:
        try:
            device.cpu_percent = float(payload.cpu_percent)
        except Exception:
            pass
    if payload.cpu_cores is not None:
        try:
            device.cpu_cores = int(payload.cpu_cores)
        except Exception:
            pass
    if payload.ram_mb is not None:
        try:
            device.ram_mb = int(payload.ram_mb)
        except Exception:
            pass
    if payload.ram_used_mb is not None:
        try:
            device.ram_used_mb = int(payload.ram_used_mb)
        except Exception:
            pass
    if payload.ram_total_mb is not None:
        try:
            device.ram_total_mb = int(payload.ram_total_mb)
        except Exception:
            pass
    if payload.ram_percent is not None:
        try:
            device.ram_percent = float(payload.ram_percent)
        except Exception:
            pass
    if payload.uptime_seconds is not None:
        try:
            device.uptime_seconds = int(payload.uptime_seconds)
        except Exception:
            pass
    if payload.os_platform is not None:
        try:
            device.os_platform = str(payload.os_platform)[:32]
        except Exception:
            pass

    _record_worker_runtime_activity(
        device.id,
        active_normal_scrapers=payload.active_normal_scrapers,
        active_amazon_scrapers=payload.active_amazon_scrapers,
    )

    await _refresh_worker_command_leases(
        session,
        device_id=device.id,
        active_command_ids=payload.active_command_ids,
    )

    device.last_heartbeat = _now()
    await _apply_device_automation(session, device)
    await session.commit()
    return {"ok": True}


@router.get("/worker/commands/next")
async def worker_next_command(
    request: Request,
    x_worker_key: str | None = Header(default=None, alias="X-Worker-Key"),
    session: AsyncSession = Depends(get_async_session),
):
    device = await _get_device_by_key(worker_key=x_worker_key, request=request, session=session)

    # Claim atómico: evita que dos workers tomen el mismo comando en paralelo.
    cmd_row: Any | None = None
    now = _now()

    await _requeue_stale_worker_commands(session, device_id=device.id, now=now)

    try:
        claim_subquery = (
            select(WorkerCommand.id)
            .where(and_(WorkerCommand.device_id == device.id, WorkerCommand.status == "queued"))
            .order_by(WorkerCommand.created_at.asc())
            .with_for_update(skip_locked=True)
            .limit(1)
            .scalar_subquery()
        )

        claim_stmt = (
            update(WorkerCommand)
            .where(and_(WorkerCommand.id == claim_subquery, WorkerCommand.status == "queued"))
            .values(status="sent", sent_at=now, finished_at=None, result=None, error=None)
            .returning(
                WorkerCommand.id,
                WorkerCommand.command,
                WorkerCommand.payload,
                WorkerCommand.created_at,
            )
        )
        claimed = await session.execute(claim_stmt)
        cmd_row = claimed.first()
    except Exception:
        # Fallback para motores sin soporte completo de FOR UPDATE SKIP LOCKED.
        res = await session.execute(
            select(WorkerCommand)
            .where(and_(WorkerCommand.device_id == device.id, WorkerCommand.status == "queued"))
            .order_by(WorkerCommand.created_at.asc())
            .limit(1)
        )
        cmd = res.scalar_one_or_none()
        if cmd is not None:
            cmd.status = "sent"
            cmd.sent_at = now
            cmd.finished_at = None
            cmd.result = None
            cmd.error = None
            cmd_row = (cmd.id, cmd.command, cmd.payload, cmd.created_at)

    if cmd_row is None:
        await session.commit()
        return {"command": None}

    await session.commit()

    cmd_id, cmd_name, cmd_payload, created_at = cmd_row
    return {
        "command": {
            "id": cmd_id,
            "command": cmd_name,
            "payload": cmd_payload,
            "created_at": created_at.isoformat() if created_at else None,
        }
    }


@router.post("/worker/commands/{command_id}/done")
async def worker_command_done(
    command_id: int,
    payload: WorkerCommandDoneIn,
    request: Request,
    x_worker_key: str | None = Header(default=None, alias="X-Worker-Key"),
    session: AsyncSession = Depends(get_async_session),
):
    device = await _get_device_by_key(worker_key=x_worker_key, request=request, session=session)

    res = await session.execute(
        select(WorkerCommand).where(and_(WorkerCommand.id == command_id, WorkerCommand.device_id == device.id))
    )
    cmd = res.scalar_one_or_none()
    if cmd is None:
        raise HTTPException(status_code=404, detail="Comando no encontrado")

    cmd.status = payload.status
    cmd.finished_at = _now()
    cmd.result = payload.result
    cmd.error = payload.error

    if payload.status == "failed" and payload.error:
        device.last_error = payload.error

    if payload.status == "done":
        try:
            await _resume_scrapers_after_discover(session, device, cmd)
        except Exception:
            # No romper ACK del comando por un fallo de reanudación.
            pass

    await session.commit()
    return {"ok": True}


def _urls_csv_path() -> str:
    from app.run_scraper_batch import CSV_PATH as DEFAULT

    # Respeta la misma variable env que el scraper local
    return os.getenv("KS_URLS_CSV_PATH", DEFAULT)


def _load_urls_from_csv(path: str) -> list[str]:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, newline="", encoding=enc) as f:
                r = csv.reader(f)
                return [row[0].strip() for row in r if row and row[0].strip()]
        except FileNotFoundError:
            return []
        except UnicodeDecodeError:
            continue
    return []


def _parse_price_to_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value)
    if not s:
        return None
    # soporta "12,34 €" o "12.34"
    s = s.replace("€", "").replace("EUR", "").strip()
    s = s.replace(".", "").replace(",", ".") if re.search(r"\d+\.\d{3}", s) else s.replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except Exception:
        return None


async def _load_pruebamodelo_compare():
    import importlib.util
    from difflib import SequenceMatcher
    from pathlib import Path

    def _fallback_compare(a: str, b: str) -> dict:
        def _norm(s: str) -> str:
            s = str(s or "").lower().strip()
            s = re.sub(r"\s+", " ", s)
            s = re.sub(r"[^a-z0-9\s]", " ", s)
            s = re.sub(r"\s+", " ", s).strip()
            return s

        na = _norm(a)
        nb = _norm(b)
        score = float(SequenceMatcher(a=na, b=nb).ratio())
        # Conservador: solo marcar como mismo si la similitud es alta.
        return {"son_mismo": bool(score >= 0.82), "score": score, "metodo": "fallback"}

    # Permite override por env (útil en docker/volúmenes)
    env_path = (os.getenv("KS_PRUEBAMODELO_PATH") or os.getenv("KS_PRUEBAMODELO_FILE") or "").strip()

    here = Path(__file__).resolve()  # .../backend/app/routers/worker_devices.py
    backend_dir = here.parents[2]  # .../backend
    candidates: list[Path] = []
    if env_path:
        candidates.append(Path(env_path))
    # Layout actual del repo: backend/modelo_matching/pruebamodelo.py
    candidates.append(backend_dir / "modelo_matching" / "pruebamodelo.py")
    # Compatibilidad con layout antiguo (si existiera bajo backend/app/...)
    candidates.append(here.parents[1] / "modelo_matching" / "pruebamodelo.py")

    module_path: Path | None = next((p for p in candidates if p.exists() and p.is_file()), None)
    if module_path is None:
        return _fallback_compare

    try:
        spec = importlib.util.spec_from_file_location("pruebamodelo", str(module_path))
        if spec is None or spec.loader is None:
            return _fallback_compare
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fn = getattr(mod, "comparar_productos", None)
        if not callable(fn):
            return _fallback_compare
        return fn
    except Exception:
        return _fallback_compare


_comparar_productos_cached = None


async def _comparar_productos(producto_base: str, producto_amazon: str) -> dict:
    global _comparar_productos_cached
    if _comparar_productos_cached is None:
        _comparar_productos_cached = await _load_pruebamodelo_compare()
    return _comparar_productos_cached(producto_base, producto_amazon)


_url_cache: list[str] = []
_url_cache_ts: float = 0.0
_url_cache_lock = None  # se inicializa en el primer uso


async def _get_pending_urls(session: AsyncSession, provider_filter: str) -> list[str]:  # noqa: ARG001 — session unused, kept for API compat
    """Devuelve la lista de URLs pendientes, con caché de 10s para reducir carga en BD."""
    import time as _time
    import asyncio as _asyncio
    global _url_cache, _url_cache_ts, _url_cache_lock

    if _url_cache_lock is None:
        _url_cache_lock = _asyncio.Lock()

    now = _time.monotonic()
    if not provider_filter and now - _url_cache_ts < 30.0 and _url_cache:
        return _url_cache

    async with _url_cache_lock:
        # Doble check dentro del lock
        now = _time.monotonic()
        if not provider_filter and now - _url_cache_ts < 30.0 and _url_cache:
            return _url_cache

        try:
            from sqlalchemy import text as _text
            from app.database import async_session_maker as _asm
            q = """
                SELECT c.url
                FROM scraper_url_catalog c
                LEFT JOIN scraping_state s ON s.url = c.url AND s.estado IN ('completado','fallido')
                LEFT JOIN urls_en_proceso u ON u.url = c.url
                WHERE c.activa = TRUE AND u.url IS NULL
            """
            params: dict = {}
            if provider_filter:
                q += " AND c.url ILIKE :pat"
                params["pat"] = f"%{provider_filter}%"
            q += " ORDER BY CASE WHEN s.url IS NULL THEN 0 ELSE 1 END, c.id"
            async with _asm() as _s:
                result = await _s.execute(_text(q), params)
                urls = [row[0] for row in result.fetchall()]
        except Exception:
            # Error transitorio de BD (p.ej. pgbouncer cierra la conexión a
            # media query). NO devolver [] aquí: eso haría que next-url
            # respondiera 204 y el worker creyera que no queda nada que
            # scrapear, quedándose parado pese a haber miles de URLs.
            # Si tenemos un cache bueno previo, lo reutilizamos; si no,
            # propagamos para que el endpoint responda 503 (reintentar).
            if not provider_filter and _url_cache:
                return _url_cache
            raise

        if not provider_filter:
            # Rotar por dominio: intercalar una URL de cada dominio para no bloquear en uno solo
            from urllib.parse import urlparse as _urlparse
            from collections import defaultdict as _dd
            import itertools as _it
            by_domain: dict = _dd(list)
            for u in urls:
                try:
                    dom = _urlparse(u).netloc.replace("www.", "")
                except Exception:
                    dom = "other"
                by_domain[dom].append(u)
            # zip_longest intercala: decathlon[0], carrefour[0], mediamarkt[0], decathlon[1], ...
            urls = [u for u in _it.chain.from_iterable(
                _it.zip_longest(*by_domain.values())
            ) if u is not None]
            _url_cache = urls
            _url_cache_ts = _time.monotonic()
        return urls


@router.get("/worker/normal/next-url")
async def worker_next_url(
    request: Request,
    x_worker_key: str | None = Header(default=None, alias="X-Worker-Key"),
    provider: str | None = None,
    session: AsyncSession = Depends(get_async_session),
):
    device = await _get_device_by_key(worker_key=x_worker_key, request=request, session=session)
    if not device.enabled:
        await session.commit()
        raise HTTPException(status_code=403, detail="Dispositivo deshabilitado")

    await _cleanup_stale_locks(session)
    await session.commit()

    provider_filter = (provider or "").strip().lower()

    try:
        pendientes = await _get_pending_urls(session, provider_filter)
    except Exception:
        # Fallo temporal consultando la BD. Respondemos 503 para que el worker
        # reintente pronto, en lugar de un 204 que interpretaría como "no hay
        # trabajo" y le haría dormir como si la lista estuviera agotada.
        raise HTTPException(status_code=503, detail="Error temporal consultando URLs; reintentar")

    if not pendientes:
        path = _urls_csv_path()
        todas = _load_urls_from_csv(path)
        if provider_filter:
            todas = [u for u in todas if provider_filter in u.lower()]
        if not todas:
            if provider_filter:
                # Este proveedor concreto no tiene URLs ahora mismo (p.ej. está en
                # la lista de demanda pero sin URLs en el catálogo). Devolvemos 204
                # para que el worker pase al siguiente proveedor o al general, NO un
                # 404 que trataría como error y abortaría todo el prefetch.
                raise HTTPException(status_code=204, detail="Sin URLs para el proveedor")
            raise HTTPException(status_code=404, detail="No se encontraron URLs configuradas")
        pendientes = todas

    for url in pendientes:
        if await claim_url(url=url, scraper_id=device.id):
            try:
                await marcar_url_en_proceso(url=url)
            except Exception:
                pass
            return {"url": url}

    raise HTTPException(status_code=204, detail="No hay URLs disponibles")


@router.get("/worker/normal/plan")
async def worker_normal_plan(
    url: str,
    request: Request,
    x_worker_key: str | None = Header(default=None, alias="X-Worker-Key"),
    session: AsyncSession = Depends(get_async_session),
):
    device = await _get_device_by_key(worker_key=x_worker_key, request=request, session=session)
    if not device.enabled:
        await session.commit()
        raise HTTPException(status_code=403, detail="Dispositivo deshabilitado")

    from app.models import DomainConfig
    from sqlalchemy import select
    from urllib.parse import urlparse
    import json

    dominio = urlparse(url).netloc.replace("www.", "").strip().lower()
    config = (await session.execute(select(DomainConfig).where(DomainConfig.domain == dominio))).scalar_one_or_none()

    # Tiendas que viven en un subdominio: la URL es "tienda.makro.es/..." pero la
    # configuracion esta guardada como "makro.es". Sin esto el worker recibia 404
    # y la URL no se scrapeaba nunca. Casos reales: tienda.makro.es, shop.tatino.es,
    # shop.suonostore.com, de.trotec.com, eu.puma.com.
    if config is None and dominio.count(".") >= 2:
        partes = dominio.split(".")
        for i in range(1, len(partes) - 1):
            padre = ".".join(partes[i:])
            config = (await session.execute(
                select(DomainConfig).where(DomainConfig.domain == padre)
            )).scalar_one_or_none()
            if config is not None:
                break

    await session.commit()

    from app.links_manager import obtener_plan_por_url

    fallback_payload = obtener_plan_por_url(url) or {}

    response = {
        "provider": fallback_payload.get("provider", dominio),
        "plan": fallback_payload.get("plan", None),
        "python_script": "",
        "normalize_json": "{}"
    }

    if config:
        script = config.scrape_script.strip()
        response["normalize_json"] = config.normalize_json

        # Si parece un JSON antiguo de selectores, lo mandamos como plan
        if script.startswith("{") and "selectores" in script:
            try:
                response["plan"] = json.loads(script)
            except Exception:
                response["python_script"] = script
        else:
            response["python_script"] = script

    if not response["plan"] and not response["python_script"]:
        raise HTTPException(status_code=404, detail="No existe plan ni script para esa URL")
        
    return response


@router.post("/worker/normal/report")
async def worker_report_normal(
    payload: WorkerNormalReportIn,
    request: Request,
    x_worker_key: str | None = Header(default=None, alias="X-Worker-Key"),
    session: AsyncSession = Depends(get_async_session),
):
    device = await _get_device_by_key(worker_key=x_worker_key, request=request, session=session)
    device_id = device.id
    url = payload.url.strip()

    # Idempotencia: si ya procesamos este reporte, no duplicar contadores/eventos.
    receipt = None
    try:
        receipt = WorkerReportReceipt(
            idempotency_key=payload.idempotency_key,
            device_id=device_id,
            kind="normal",
            status="started",
        )
        session.add(receipt)
        await session.flush()
    except IntegrityError:
        await session.rollback()
        existing = (
            await session.execute(
                select(WorkerReportReceipt).where(WorkerReportReceipt.idempotency_key == payload.idempotency_key)
            )
        ).scalar_one_or_none()
        if existing and existing.status == "done":
            return {"ok": True, "duplicate": True}
        # Si estaba started/failed, reintentar procesar.
        receipt = existing
        if receipt is None:
            # caso raro: no se encuentra tras conflicto
            receipt = WorkerReportReceipt(
                idempotency_key=payload.idempotency_key,
                device_id=device_id,
                kind="normal",
                status="started",
            )
            session.add(receipt)
            await session.flush()

    # Guardar productos en BD (servidor)
    from app.scrape_script import guardar_producto_en_db

    collected_dt = _parse_iso_dt(payload.collected_at)
    persistence_error: str | None = None

    productos_reportados = 0
    try:
        productos_reportados = sum(1 for p in (payload.productos or []) if isinstance(p, dict))
    except Exception:
        productos_reportados = 0

    try:
        proveedor = ""
        for p in payload.productos or []:
            if not isinstance(p, dict):
                continue
            proveedor = str(p.get("proveedor") or proveedor or "")
            await guardar_producto_en_db(
                {
                    "nombre": p.get("nombre") or "",
                    "precio": p.get("precio") or "",
                    "imagen": p.get("imagen") or "",
                    "url": p.get("url") or "",
                    "ean": p.get("ean") or "",
                },
                proveedor=proveedor,
                fecha_scraping=collected_dt,
            )
    except Exception as e:
        persistence_error = f"Error guardando productos: {e}"
        device.last_error = persistence_error

    reported_error = str(payload.error).strip() if payload.error else ""
    effective_error = reported_error or None
    if persistence_error:
        effective_error = f"{effective_error} | {persistence_error}" if effective_error else persistence_error

    ok = effective_error is None

    if persistence_error is None:
        estado = "completado" if ok else "fallido"
        await registrar_estado_scraping(
            url,
            estado=estado,
            error=effective_error,
            fecha=_parse_iso_dt(payload.collected_at),
        )
        await registrar_progreso_url(url=url, estado=estado)

        # Nota: no eliminamos URLs del catálogo cuando el worker falla.
        # Los fallos son transitorios (red, JS, Playwright) y la URL debe reintentarse.

        # Liberar lock solo cuando el reporte quedó aceptado por el servidor.
        try:
            await release_url(url=url, scraper_id=device_id)
        except Exception:
            pass

    # Marcar recibo como procesado dentro del mismo commit
    if receipt is not None:
        receipt.status = "done" if persistence_error is None else "failed"
        receipt.finished_at = _now()
        receipt.response = {
            "ok": ok,
            "productos": int(productos_reportados),
            "persisted": persistence_error is None,
        }
        receipt.error = effective_error

    await session.commit()
    if persistence_error is not None:
        raise HTTPException(status_code=500, detail=persistence_error)
    return {"ok": ok}


@router.get("/worker/amazon/next-product")
async def worker_next_amazon_product(
    request: Request,
    provider: str | None = Query(default=None),
    x_worker_key: str | None = Header(default=None, alias="X-Worker-Key"),
    session: AsyncSession = Depends(get_async_session),
):
    device = await _get_device_by_key(worker_key=x_worker_key, request=request, session=session)
    device_id = device.id
    if not device.enabled:
        await session.commit()
        raise HTTPException(status_code=403, detail="Dispositivo deshabilitado")

    # Limpieza de locks caducados (por si algún worker se cayó)
    await _cleanup_stale_locks(session)

    # Evitar dejar una transacción abierta entre operaciones.
    await session.commit()

    # Selección tipo cola similar a amazon_scraper: por último evento (intentada/eliminada_manual)
    subq_last = (
        select(
            ComparacionEvento.producto_id.label("producto_id"),
            func.max(ComparacionEvento.fecha).label("last_event"),
        )
        .where(ComparacionEvento.tipo.in_(["intentada", "eliminada_manual"]))
        .group_by(ComparacionEvento.producto_id)
        .subquery()
    )

    q = (
        select(
            ProductoScrapeado.id,
            ProductoScrapeado.nombre,
            ProductoScrapeado.precio_proveedor,
            ProductoScrapeado.ean,
        )
        .outerjoin(subq_last, subq_last.c.producto_id == ProductoScrapeado.id)
        .where(ProductoScrapeado.nombre.isnot(None), ProductoScrapeado.nombre != "")
        .order_by(subq_last.c.last_event.asc().nullsfirst(), ProductoScrapeado.fecha_scraping.asc().nullsfirst())
        .limit(50)
    )
    if provider:
        q = q.where(ProductoScrapeado.proveedor.ilike(f"%{provider}%"))

    res = await session.execute(q)
    candidatos = res.all()

    # Si con filtro no hay, intentar sin filtro para no dejar el worker ocioso
    if not candidatos and provider:
        res2 = await session.execute(
            select(
                ProductoScrapeado.id,
                ProductoScrapeado.nombre,
                ProductoScrapeado.precio_proveedor,
                ProductoScrapeado.ean,
            )
            .outerjoin(subq_last, subq_last.c.producto_id == ProductoScrapeado.id)
            .where(ProductoScrapeado.nombre.isnot(None), ProductoScrapeado.nombre != "")
            .order_by(subq_last.c.last_event.asc().nullsfirst(), ProductoScrapeado.fecha_scraping.asc().nullsfirst())
            .limit(50)
        )
        candidatos = res2.all()
    if not candidatos:
        await session.commit()
        raise HTTPException(status_code=204, detail="No hay productos")

    for prod_id, prod_nombre, prod_precio, prod_ean in candidatos:
        try:
            stmt = insert(ProductoEnProceso).values(producto_id=prod_id, scraper_id=device_id, estado="procesando")
            await session.execute(stmt)
            await session.commit()
            return {
                "producto_id": prod_id,
                "nombre": prod_nombre,
                "precio_proveedor": float(prod_precio) if prod_precio is not None else None,
                "ean": (prod_ean or "").strip() or None,
            }
        except IntegrityError:
            await session.rollback()
            continue

    await session.commit()
    raise HTTPException(status_code=204, detail="No hay productos disponibles")


@router.post("/worker/amazon/report")
async def worker_report_amazon(
    payload: WorkerAmazonReportIn,
    request: Request,
    x_worker_key: str | None = Header(default=None, alias="X-Worker-Key"),
    session: AsyncSession = Depends(get_async_session),
):
    device = await _get_device_by_key(worker_key=x_worker_key, request=request, session=session)
    device_id = device.id

    # Idempotencia: evita duplicar ComparacionEvento/ComparacionAmazon en reintentos.
    receipt = None
    try:
        receipt = WorkerReportReceipt(
            idempotency_key=payload.idempotency_key,
            device_id=device_id,
            kind="amazon",
            status="started",
        )
        session.add(receipt)
        await session.flush()
    except IntegrityError:
        await session.rollback()
        existing = (
            await session.execute(
                select(WorkerReportReceipt).where(WorkerReportReceipt.idempotency_key == payload.idempotency_key)
            )
        ).scalar_one_or_none()
        if existing and existing.status == "done":
            return {"ok": True, "duplicate": True}
        receipt = existing
        if receipt is None:
            receipt = WorkerReportReceipt(
                idempotency_key=payload.idempotency_key,
                device_id=device_id,
                kind="amazon",
                status="started",
            )
            session.add(receipt)
            await session.flush()

    res = await session.execute(select(ProductoScrapeado).where(ProductoScrapeado.id == payload.producto_id))
    base = res.scalar_one_or_none()
    if base is None:
        raise HTTPException(status_code=404, detail="Producto base no encontrado")

    # Registrar evento intentada (aunque no haya resultados)
    session.add(
        ComparacionEvento(
            tipo="intentada",
            producto_id=base.id,
            amazon_url=None,
            amazon_nombre=None,
            razon=payload.error,
            fecha=_parse_iso_dt(payload.collected_at) or _now(),
        )
    )

    guardadas = 0
    rentables = 0
    for r in payload.resultados or []:
        if not isinstance(r, dict):
            continue

        nombre_amz = str(r.get("nombre") or "").strip()
        url_amz = str(r.get("url") or "").strip()
        if not nombre_amz or not url_amz:
            continue

        # Filtrar por rentabilidad ANTES de llamar a la IA (ahorra tokens y tiempo)
        precio_amz = _parse_price_to_float(r.get("precio"))
        if precio_amz is None:
            continue

        _fba_fee = calcular_fba_fee(
            peso_g=getattr(base, "peso_g", None),
            largo_cm=getattr(base, "largo_cm", None),
            ancho_cm=getattr(base, "ancho_cm", None),
            alto_cm=getattr(base, "alto_cm", None),
        )
        rent = calcular_rentabilidad(
            precio_amazon=float(precio_amz),
            precio_proveedor=float(base.precio_proveedor or 0.0),
            fba_fee_fijo=_fba_fee,
        )

        if str(rent.get("rentable") or "no") == "no":
            continue

        # Solo llamar a la IA si la comparación ya es rentable
        comp = await _comparar_productos(base.nombre or "", nombre_amz)
        if not comp.get("son_mismo"):
            continue

        rentables += 1

        url_canon = normalize_amazon_url(url_amz) or url_amz

        # No insertar comparaciones cuya pareja está baneada
        stmt_ban_check = select(ParejaProductoBaneada.id).where(
            ParejaProductoBaneada.producto_id == base.id,
            ParejaProductoBaneada.amazon_url == url_canon,
        )
        if (await session.execute(stmt_ban_check)).scalar_one_or_none() is not None:
            continue

        row = ComparacionAmazon(
            producto_id=base.id,
            nombre=nombre_amz,
            url=url_canon,
            imagen=str(r.get("imagen") or ""),
            precio=float(precio_amz),
            similitud=float(comp.get("score") or 0.0),
            precio_proveedor=float(base.precio_proveedor or 0.0),
            costo_envio_fbm=float(getattr(base, "costo_envio_fbm", 0.0) or 0.0),
            fba_fee=_fba_fee,
            beneficio_fbm=float(rent.get("beneficio_fbm") or 0.0),
            margen_fbm=float(rent.get("margen_fbm") or 0.0),
            beneficio_fba=float(rent.get("beneficio_fba") or 0.0),
            margen_fba=float(rent.get("margen_fba") or 0.0),
            rentable=str(rent.get("rentable") or "no"),
            razon_rechazo=rent.get("razon_rechazo"),
        )

        # Evitar que un duplicado haga rollback de TODO el reporte (evento intentada + receipt).
        # Usamos un savepoint por fila.
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush()
            guardadas += 1
            # Lanzar price check completo (5 mercados + ventas) en background, igual que el scraper local
            asyncio.create_task(_run_price_check_for_comparacion(
                row.id,
                url_canon,
                base.url_proveedor or "",
            ))
        except IntegrityError:
            # Duplicado (u otra constraint): ignorar sin romper el resto del reporte.
            continue

    # Liberar lock del producto
    try:
        await session.execute(
            delete(ProductoEnProceso).where(
                ProductoEnProceso.producto_id == base.id,
                ProductoEnProceso.scraper_id == device_id,
            )
        )
    except Exception:
        pass

    # Marcar recibo como procesado dentro del mismo commit
    if receipt is not None:
        receipt.status = "done"
        receipt.finished_at = _now()
        receipt.response = {"ok": True, "guardadas": int(guardadas), "rentables": int(rentables)}
        receipt.error = payload.error or None

    await session.commit()
    return {"ok": True, "guardadas": guardadas}


# ─────────────────────────────────────────────────────────────
# Discover Provider — endpoints para descubrimiento automático
# ─────────────────────────────────────────────────────────────

@router.post("/monitor/devices/{device_id}/discover-provider")
async def dispatch_discover_provider(
    device_id: str,
    url: str,
    request: Request,
    session: AsyncSession = Depends(get_async_session),
):
    """Ordena a un worker que descubra y registre un proveedor.

    Pasos:
    1. Para todos los scrapers locales activos.
    2. Envía comando discover_provider al worker.
    3. Devuelve command_id para polling.
    """
    # 1. Verificar que el device existe
    device = await session.get(WorkerDevice, device_id)
    if not device:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Worker no encontrado")

    # 2. Parar scrapers locales para liberar recursos
    try:
        await scraper_job_manager.stop_all_jobs()
        await amazon_scraper_job_manager.stop_all_jobs()
    except Exception:
        pass  # No bloquear si falla

    # 3. Enviar comando discover_provider al worker
    from app.models import WorkerCommand
    cmd = WorkerCommand(
        device_id=device_id,
        command="discover_provider",
        payload={"url": url},
        status="queued",
    )
    session.add(cmd)
    await session.flush()
    cmd_id = cmd.id
    await session.commit()

    return {
        "ok": True,
        "command_id": cmd_id,
        "device_id": device_id,
        "url": url,
        "message": "Scrapers locales parados. Comando discover enviado al worker.",
    }


@router.get("/monitor/devices/{device_id}/discover-status/{cmd_id}")
async def get_discover_status(
    device_id: str,
    cmd_id: int,
    session: AsyncSession = Depends(get_async_session),
):
    """Devuelve el estado de un comando discover_provider."""
    from app.models import WorkerCommand
    from sqlalchemy import select

    if await _requeue_stale_worker_commands(session, device_id=device_id):
        await session.commit()

    stmt = select(WorkerCommand).where(
        WorkerCommand.id == cmd_id,
        WorkerCommand.device_id == device_id,
    )
    result = await session.execute(stmt)
    cmd = result.scalar_one_or_none()
    if not cmd:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Comando no encontrado")

    cmd_result = cmd.result or {}
    state = cmd_result.get("state", cmd.status)

    # Mapear estados del comando a estados para la UI
    if cmd.status in ("queued", "pending"):
        state = "pending"
    elif cmd.status == "running":
        state = "running"
    elif cmd.status == "done":
        if cmd_result.get("captcha_abort"):
            state = "captcha_abort"
        else:
            state = "done"
    elif cmd.status == "failed":
        state = "error"

    return {
        "state": state,
        "command_id": cmd_id,
        "status": cmd.status,
        "url": (cmd_result.get("url") or (cmd.payload or {}).get("url")),
        "domain": cmd_result.get("domain"),
        "total_sections": cmd_result.get("total_sections"),
        "total_urls": cmd_result.get("total_urls"),
        "verification_products_upload": cmd_result.get("verification_products_upload"),
        "captcha_abort": cmd_result.get("captcha_abort", False),
        "error": cmd.error,
        "message": cmd_result.get("message", ""),
        "created_at": cmd.created_at.isoformat() if cmd.created_at else None,
        "finished_at": cmd.finished_at.isoformat() if getattr(cmd, "finished_at", None) else None,
    }
