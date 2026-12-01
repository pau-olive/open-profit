import asyncio
import logging
import sys

logger = logging.getLogger(__name__)
import subprocess
import uuid
import hashlib
import secrets
import psutil
import json
import os
import csv
import re
from pathlib import Path
from starlette.requests import Request
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi import FastAPI, Query, Depends
from fastapi import HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc, func, text, cast, Integer, update
from app.auth import bearer_backend, cookie_backend, fastapi_users, current_active_user, optional_current_user
from app.users import UserCreate
from app.routers.account import router as account_router
from app.routers.admin_users import router as admin_users_router
from app.routers.contabilidad import router as contabilidad_router
from app.routers.domain_config import router as domain_config_router
from app.routers.url_push import router as url_push_router
from app.routers.worker_devices import router as worker_devices_router
from app.routers.worker_updates import router as worker_updates_router
from app.routers.worker_portable import router as worker_portable_router
from app.routers.admin_backup import router as admin_backup_router, init_backup_scheduler
from app.routers.contact import router as contact_router
from app.routers.register import router as register_router
from app.routers.discount_codes import router as discount_codes_router
from app.routers.api_keys import router as api_keys_router
from app.routers.billing import router as billing_router
from app.routers.invoices import router as invoices_router
from app.routers.notas import router as notas_router
from app.routers.sugerencias import router as sugerencias_router
from app.routers.reclamaciones import router as reclamaciones_router
from app.routers.user_analytics import router as user_analytics_router
from app.email_sender import (
    email_perdida_buybox,
    email_precio_cambio,
    email_no_disponible,
    email_plan_activado,
    email_bienvenida,
)
from app.models import (
    User,
    MetricasMonitorizacion,
    ProductoComparado,
    ProductoScrapeado,
    ProductoAprobado,
    ComparacionAmazon,
    ComparacionFBA,
    ComparacionFBM,
    EstadoScraping,
    ScraperUrlsProgress,
    ComparacionPriceCheck,
    ComparacionPriceHistory,
    Notificacion,
    WorkerDevice,
    WorkerReportReceipt,
    BsrSnapshot,
    BsrCalibrationData,
    WaitlistEntry,
    ProductoIgnoradoUsuario,
    ParejaProductoBaneada,
)
from app.database import AsyncSessionLocal, Base, engine, get_async_session
from app.host_metrics import get_local_system_metrics
from app.wrapper_scraper import ejecutar_scrape_externo
# from app.monitor_sistema import tarea_monitorizacion_periodica, ServicioMonitorizacion
from app.scraper_jobs import scraper_job_manager
from app.amazon_scraper_jobs import amazon_scraper_job_manager
from app.models import ComparacionEvento
from app.links_manager import (
    obtener_proveedores, 
    obtener_urls_preview, 
    guardar_urls,
    detectar_proveedor_por_url,
    crear_proveedor,
    generar_urls,
    obtener_ultima_url,
    OUTPUT_CSV,
    eliminar_ultimas_urls,
    obtener_ultimas_urls,
    eliminar_urls_por_indices,
    deduplicar_urls_csv,
    cargar_planes,
    guardar_planes,
)
from app.incidencias_manager import listar_incidencias_urls, registrar_incidencia_url_eliminada
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from app.price_checker import scrape_price_amazon, scrape_price_provider, PriceResult, get_shared_browser, close_shared_browser
from app.amazon_url_utils import normalize_amazon_url, extract_asin, get_amazon_domain
from app.sales_estimation import estimar_ventas, actualizar_category_multiplier
from app.rentabilidad_calculator import calcular_fba_fee, calcular_rentabilidad

from app.ks_logs import ks_log, ks_log_exception, get_log_dir, UI_LOG_FILENAME, tail_lines

from app.security import (
    SecurityHeadersMiddleware,
    RequestSizeLimitMiddleware,
    LoginRateLimitMiddleware,
    RateLimitRule,
    build_cors_config,
    should_enable_trusted_hosts,
    trusted_hosts_list,
)


URLS_CSV_PATH = OUTPUT_CSV


def _count_urls_csv(path: str) -> int:
    try:
        if not os.path.exists(path):
            return 0
        with open(path, "r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            return sum(1 for row in reader if row and str(row[0]).strip())
    except Exception:
        return 0

# Fix para Windows
if sys.platform.startswith("win"):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

app = FastAPI()

# ----------------------------
# Seguridad (hardening)
# ----------------------------

# Limitar tamaño de request (evita DoS por payloads enormes)
app.add_middleware(
    RequestSizeLimitMiddleware,
    max_bytes=int(os.getenv("KS_MAX_REQUEST_BYTES", "1048576")),  # 1 MiB por defecto
    backup_restore_max_bytes=int(os.getenv("KS_MAX_BACKUP_UPLOAD_BYTES", "2147483648")),
)

# Security headers
app.add_middleware(SecurityHeadersMiddleware)

# Trusted hosts (solo si se configura explícitamente por env)
if should_enable_trusted_hosts():
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=trusted_hosts_list())


@app.middleware("http")
async def ks_log_web_failures(request: Request, call_next):
    """Registra fallos 5xx y excepciones no controladas para Settings → Logs."""

    try:
        response = await call_next(request)
        if getattr(response, "status_code", 200) >= 500:
            ks_log(
                "fallos_web",
                "HTTP 5xx",
                level="ERROR",
                method=request.method,
                path=str(request.url.path),
                status_code=int(response.status_code),
            )
            # Notificación automática por error 5xx
            try:
                async with AsyncSessionLocal() as _nsess:
                    await crear_notificacion(
                        _nsess,
                        tipo="error_critico",
                        titulo="Error servidor 5xx",
                        mensaje=f"{request.method} {request.url.path} → {response.status_code}",
                        nivel="error",
                        user_id=1,
                    )
                    await _nsess.commit()
            except Exception:
                pass
        return response
    except Exception as exc:
        ks_log_exception(
            "fallos_web",
            "Unhandled exception",
            exc,
            method=request.method,
            path=str(request.url.path),
        )
        # Notificación automática por excepción no controlada
        try:
            async with AsyncSessionLocal() as _nsess:
                await crear_notificacion(
                    _nsess,
                    tipo="error_critico",
                    titulo="Excepción no controlada",
                    mensaje=f"{request.method} {request.url.path}: {str(exc)[:200]}",
                    nivel="critical",
                )
                await _nsess.commit()
        except Exception:
            pass
        raise


@app.middleware("http")
async def strip_api_prefix(request: Request, call_next):
    """El frontend usa /api/ como prefijo; aquí lo stripeamos para que llegue a las rutas reales.
    Excepto /api/v1/ que es la API pública real y no debe ser stripeada."""
    path = request.scope.get("path", "")
    if path.startswith("/api/") and not path.startswith("/api/v1/"):
        new_path = path[4:]  # "/api/foo" → "/foo"
        request.scope["path"] = new_path
        request.scope["raw_path"] = new_path.encode("latin-1")
    return await call_next(request)


# Archivo de configuración de IA
IA_CONFIG_FILE = os.path.join(os.path.dirname(__file__), "ia_config.json")


def _build_comp_row(comp: ComparacionAmazon, prod_base: ProductoScrapeado | None):
    """Normaliza el payload de una comparación para UI (index/FBA/FBM)."""

    return {
        "id": comp.id,
        "producto_id": comp.producto_id,
        "nombre": comp.nombre,
        "nombre_base": prod_base.nombre if prod_base else "N/A",
        "nombre_proveedor": prod_base.nombre if prod_base else "N/A",
        "imagen": comp.imagen,
        "imagen_proveedor": prod_base.imagen_url if prod_base else "",
        "url_amazon": normalize_amazon_url(comp.url) or comp.url,
        "precio_amazon": float(comp.precio) if comp.precio else 0,
        "precio_proveedor": float(comp.precio_proveedor)
        if comp.precio_proveedor is not None
        else (float(prod_base.precio_proveedor) if prod_base and prod_base.precio_proveedor is not None else 0),
        "url_proveedor": prod_base.url_proveedor if prod_base else "",
        "proveedor": prod_base.proveedor if prod_base else "Desconocido",
        "similitud": round(float(comp.similitud) * 100, 1) if comp.similitud else 0,
        "rentable": comp.rentable,
        "beneficio_fbm": float(comp.beneficio_fbm) if comp.beneficio_fbm else 0,
        "margen_fbm": float(comp.margen_fbm) if comp.margen_fbm else 0,
        "beneficio_fba": float(comp.beneficio_fba) if comp.beneficio_fba else 0,
        "margen_fba": float(comp.margen_fba) if comp.margen_fba else 0,
        "fba_fee": float(comp.fba_fee) if comp.fba_fee else 0,
        "fecha_creacion": (comp.fecha_creacion.isoformat() if comp.fecha_creacion else None),
        "ventas_estimadas_override": comp.ventas_estimadas_override,
    }


async def _get_last_price_check_iso(session: AsyncSession, comparacion_id: int) -> str | None:
    stmt = select(ComparacionPriceCheck).where(ComparacionPriceCheck.comparacion_id == comparacion_id)
    res = await session.execute(stmt)
    row = res.scalar_one_or_none()
    if not row or not row.last_checked_at:
        return None
    return row.last_checked_at.isoformat()


async def _get_price_check_info(session: AsyncSession, comparacion_id: int) -> dict | None:
    """Devuelve info de última comprobación incluyendo disponibilidad.
    Para mercados con precio NULL en el price check, usa el historial más reciente como fallback.
    """
    stmt = select(ComparacionPriceCheck).where(ComparacionPriceCheck.comparacion_id == comparacion_id)
    res = await session.execute(stmt)
    row = res.scalar_one_or_none()
    if not row:
        return None

    _MK_COLS = [
        ("amazon.de",     "de"),
        ("amazon.fr",     "fr"),
        ("amazon.it",     "it"),
        ("amazon.co.uk",  "uk"),
        ("amazon.nl",     "nl"),
        ("amazon.pl",     "pl"),
        ("amazon.se",     "se"),
        ("amazon.com.be", "be"),
        ("amazon.com.tr", "tr"),
    ]

    # Fallback desde historial para mercados sin dato en el price check actual
    hist_fallback: dict = {}
    needs_fallback = any(getattr(row, f"price_{col}", None) is None for _, col in _MK_COLS)
    if needs_fallback:
        stmt_hist = (
            select(ComparacionPriceHistory)
            .where(ComparacionPriceHistory.comparacion_id == comparacion_id)
            .order_by(ComparacionPriceHistory.checked_at.desc())
            .limit(10)
        )
        res_hist = await session.execute(stmt_hist)
        hist_rows = res_hist.scalars().all()
        for mk, col in _MK_COLS:
            for h in hist_rows:
                p = getattr(h, f"price_{col}", None)
                a = getattr(h, f"available_{col}", None)
                if p is not None:
                    hist_fallback[mk] = {"price": p, "avail": a}
                    break

    def _price(direct, mk):
        if direct is not None:
            return direct
        return hist_fallback.get(mk, {}).get("price")

    def _avail(direct, mk):
        if direct is not None:
            return bool(direct)
        fb = hist_fallback.get(mk, {}).get("avail")
        return bool(fb) if fb is not None else None

    return {
        "last_checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
        "amazon_available": row.amazon_available if row.amazon_available is not None else True,
        "proveedor_available": row.proveedor_available if row.proveedor_available is not None else True,
        "precios_mercados": {
            "amazon.es": row.last_amazon_price,
            **{mk: _price(getattr(row, f"price_{col}", None), mk) for mk, col in _MK_COLS},
        },
        "disponibilidad_mercados": {
            "amazon.es": bool(row.amazon_available) if row.amazon_available is not None else True,
            **{mk: _avail(getattr(row, f"available_{col}", None), mk) for mk, col in _MK_COLS},
        },
    }


async def _get_bsr_info(session: AsyncSession, comparacion_id: int) -> dict | None:
    """Devuelve info BSR del price check más reciente.
    Retorna datos aunque BSR sea None (para badge y reseñas sin BSR).
    Retorna None solo si no hay price check en absoluto.
    """
    stmt = select(ComparacionPriceCheck).where(ComparacionPriceCheck.comparacion_id == comparacion_id)
    res = await session.execute(stmt)
    row = res.scalar_one_or_none()
    if not row:
        return None
    return {
        "bsr": row.bsr,
        "bsr_categoria": row.bsr_categoria,
        "badge_compras": row.badge_compras,
        "num_reseñas": row.num_reseñas,
        "is_best_seller": bool(row.is_best_seller),
        "num_variaciones": row.num_variaciones,
        "peso_g":   row.peso_g,
        "largo_cm": row.largo_cm,
        "ancho_cm": row.ancho_cm,
        "alto_cm":  row.alto_cm,
    }


async def _get_bsr_snapshots(session: AsyncSession, comparacion_id: int) -> list[dict]:
    """Retorna snapshots BSR de los últimos 90 días."""
    hace_90d = datetime.utcnow() - timedelta(days=90)
    stmt = select(BsrSnapshot).where(
        BsrSnapshot.comparacion_id == comparacion_id,
        BsrSnapshot.checked_at >= hace_90d,
    ).order_by(BsrSnapshot.checked_at.asc())
    res = await session.execute(stmt)
    rows = res.scalars().all()
    return [
        {
            "fecha": r.checked_at.isoformat(),
            "bsr": r.bsr,
            "bsr_categoria": r.bsr_categoria,
            "badge_compras": r.badge_compras,
        }
        for r in rows
    ]


async def _get_price_history(session: AsyncSession, comparacion_id: int) -> list[dict]:
    """Devuelve el historial de precios ordenado por fecha desc."""
    stmt = (
        select(ComparacionPriceHistory)
        .where(ComparacionPriceHistory.comparacion_id == comparacion_id)
        .order_by(ComparacionPriceHistory.checked_at.desc())
        .limit(50)
    )
    res = await session.execute(stmt)
    rows = res.scalars().all()
    return [
        {
            "fecha": r.checked_at.isoformat() if r.checked_at else None,
            "precio_amazon": r.amazon_price,
            "precio_proveedor": r.supplier_price,
            "amazon_disponible": r.amazon_available,
            "proveedor_disponible": r.proveedor_available,
            "precio_de": r.price_de,
            "precio_fr": r.price_fr,
            "precio_it": r.price_it,
            "precio_uk": r.price_uk,
            "precio_nl": r.price_nl,
            "precio_pl": r.price_pl,
            "precio_se": r.price_se,
            "precio_be": r.price_be,
            "precio_tr": r.price_tr,
            "available_de": r.available_de,
            "available_fr": r.available_fr,
            "available_it": r.available_it,
            "available_uk": r.available_uk,
            "available_nl": r.available_nl,
            "available_pl": r.available_pl,
            "available_se": r.available_se,
            "available_be": r.available_be,
            "available_tr": r.available_tr,
        }
        for r in rows
    ]

def get_ia_config():
    """Lee la configuración de IA desde archivo"""
    default_config = {
        "nivel_exigencia": 3,  # 1=muy fácil, 2=fácil, 3=normal, 4=estricto, 5=muy estricto
        "umbral_base": 0.80,
        "umbral_codigo": 0.70,
        "umbral_memoria": 0.78,
        "umbral_modelo": 0.80,
        "prefiltro": 0.50,
        "prefiltro_nivel": 4,
        "fuzzy_minimo": 55
    }
    try:
        if os.path.exists(IA_CONFIG_FILE):
            with open(IA_CONFIG_FILE, "r") as f:
                return {**default_config, **json.load(f)}
    except:
        pass
    return default_config

def save_ia_config(config):
    """Guarda la configuración de IA"""
    with open(IA_CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)

# Candado admin en rutas de control (8/11/2026). Va DENTRO de CORS.
from app.admin_guard import AdminGuardMiddleware
app.add_middleware(AdminGuardMiddleware)

# CORS (por defecto: solo localhost; configurable por env)
app.add_middleware(CORSMiddleware, **build_cors_config())

# Anti fuerza-bruta en login (in-memory)
app.add_middleware(
    LoginRateLimitMiddleware,
    rule=RateLimitRule(
        window_seconds=int(os.getenv("KS_LOGIN_RL_WINDOW_SEC", "300")),
        max_requests=int(os.getenv("KS_LOGIN_RL_MAX", "10")),
    ),
    paths=("/auth/bearer/login", "/auth/cookie/login"),
)
executor = ThreadPoolExecutor()
_local_device_reconcile_lock = asyncio.Lock()


def _local_device_reconcile_interval_seconds() -> int:
    raw = os.getenv("KS_LOCAL_DEVICE_RECONCILE_SEC", "10")
    try:
        value = int(str(raw).strip())
    except Exception:
        value = 10
    return max(3, value)


def _local_worker_device_name() -> str:
    name = (os.getenv("KS_LOCAL_WORKER_NAME") or "Local").strip()
    return name or "Local"


def _local_worker_key_path() -> Path:
    return Path(os.getenv("KS_LOCAL_WORKER_KEY_PATH", "/keys/device_key.txt"))


def _local_device_target_counts(device: WorkerDevice) -> tuple[int, int]:
    mode = str(getattr(device, "mode", "off") or "off").strip().lower()
    desired_normal = 0
    desired_amazon = 0
    if mode in {"normal", "both"}:
        desired_normal = max(0, int(getattr(device, "normal_concurrency", 0) or 0))
    if mode in {"amazon", "both"}:
        desired_amazon = max(0, int(getattr(device, "amazon_processes", 0) or 0))
    return desired_normal, desired_amazon


def _running_job_ids(job_manager) -> list[str]:
    running = []
    for job_id, job in job_manager.jobs.items():
        if str(getattr(job, "status", "")).lower() == "running":
            running.append((job_id, getattr(job, "started_at", None) or getattr(job, "created_at", None)))
    running.sort(key=lambda item: item[1] or datetime.min)
    return [job_id for job_id, _ in running]


def _running_general_jobs_match_runtime(*, desired_sleep_seconds: int) -> bool:
    expected_sleep = str(max(0, int(desired_sleep_seconds or 0)))
    running_ids = _running_job_ids(scraper_job_manager)
    if not running_ids:
        return True

    for job_id in running_ids:
        job = scraper_job_manager.jobs.get(job_id)
        env_overrides = getattr(job, "env_overrides", None) or {}
        if str(env_overrides.get("KS_PERSISTENT_WORKER") or "") != "1":
            return False
        if str(env_overrides.get("KS_PERSISTENT_LOOP_SLEEP_SECONDS") or "0") != expected_sleep:
            return False
    return True


async def _scale_job_manager_to(job_manager, desired_count: int, *, env_overrides: dict[str, str] | None = None, graceful_stop: bool = False) -> None:
    desired_count = max(0, int(desired_count or 0))
    current_count = int(job_manager.get_running_count() or 0)

    if desired_count == current_count:
        return

    if desired_count <= 0:
        if graceful_stop and hasattr(job_manager, "stop_all_jobs_with_options"):
            await job_manager.stop_all_jobs_with_options(graceful_only=True)
        else:
            await job_manager.stop_all_jobs()
        return

    if current_count > desired_count:
        excess = current_count - desired_count
        running_ids = list(reversed(_running_job_ids(job_manager)))
        for job_id in running_ids[:excess]:
            try:
                if graceful_stop and hasattr(job_manager, "stop_job_with_options"):
                    await job_manager.stop_job_with_options(job_id, graceful_only=True)
                else:
                    await job_manager.stop_job(job_id)
            except Exception:
                continue
        return

    for _ in range(desired_count - current_count):
        try:
            job_id = await job_manager.create_job(1, env_overrides=env_overrides)
            await job_manager.start_job(job_id)
        except Exception:
            break


async def _refresh_local_worker_automation(session: AsyncSession, device: WorkerDevice) -> None:
    from app.routers.worker_devices import _apply_device_automation

    if not await _apply_device_automation(session, device):
        return

    await session.commit()
    await session.refresh(device)


def _active_providers() -> list[str]:
    """Devuelve los dominios activos en static_scraping_plans.json."""
    try:
        from app.links_manager import cargar_planes
        return list(cargar_planes().keys())
    except Exception:
        return []


async def _reconcile_local_worker_runtime_once() -> None:
    async with _local_device_reconcile_lock:
        async with AsyncSessionLocal() as session:
            res = await session.execute(select(WorkerDevice).where(WorkerDevice.name == _local_worker_device_name()).limit(1))
            device = res.scalar_one_or_none()
            if device is None or not bool(getattr(device, "enabled", True)):
                return

            await _refresh_local_worker_automation(session, device)

            desired_normal, desired_amazon = _local_device_target_counts(device)
            desired_sleep_seconds = max(0, int(getattr(device, "sleep_seconds", 0) or 0))

            providers = _active_providers()
            # scrapers_por_proveedor = ceil(desired_normal / num_providers)
            # Si no hay proveedores, comportamiento original (sin filtro)
            # 8/11/2026: el modo «1 scraper por proveedor» con ~30-70 proveedores superaba
            # KS_MAX_CONCURRENT_SCRAPERS y entraba en bucle parar/relanzar cada 10 s. Por defecto
            # ahora se lanzan N scrapers compartidos con las URLs intercaladas por proveedor
            # (run_scraper_batch). El modo antiguo sigue con KS_LOCAL_PER_PROVIDER=1.
            per_provider = str(os.getenv("KS_LOCAL_PER_PROVIDER", "0")).strip().lower() in {"1", "true", "yes"}
            if providers and desired_normal > 0 and per_provider:
                scrapers_por_prov = max(1, round(desired_normal / len(providers)))
                # Parar si el runtime no coincide con la config actual
                if not _running_general_jobs_match_runtime(desired_sleep_seconds=desired_sleep_seconds):
                    await scraper_job_manager.stop_all_jobs()
                # Contar scrapers activos por proveedor
                running_total = scraper_job_manager.get_running_count()
                target_total = scrapers_por_prov * len(providers)
                if running_total != target_total:
                    await scraper_job_manager.stop_all_jobs()
                    for prov in providers:
                        for _ in range(scrapers_por_prov):
                            try:
                                job_id = await scraper_job_manager.create_job(
                                    1,
                                    env_overrides={
                                        "KS_PERSISTENT_WORKER": "1",
                                        "KS_PERSISTENT_LOOP_SLEEP_SECONDS": str(desired_sleep_seconds),
                                        "KS_PERSISTENT_IDLE_SLEEP_SECONDS": str(max(5, min(120, desired_sleep_seconds or 15))),
                                        "KS_PROVIDER_FILTER": prov,
                                    },
                                )
                                await scraper_job_manager.start_job(job_id)
                            except Exception:
                                pass
            else:
                if desired_normal > 0 and not _running_general_jobs_match_runtime(desired_sleep_seconds=desired_sleep_seconds):
                    await scraper_job_manager.stop_all_jobs()
                await _scale_job_manager_to(
                    scraper_job_manager,
                    desired_normal,
                    env_overrides={
                        "KS_PERSISTENT_WORKER": "1",
                        "KS_PERSISTENT_LOOP_SLEEP_SECONDS": str(desired_sleep_seconds),
                        "KS_PERSISTENT_IDLE_SLEEP_SECONDS": str(max(5, min(120, desired_sleep_seconds or 15))),
                    },
                    graceful_stop=True,
                )

            await _scale_job_manager_to(amazon_scraper_job_manager, desired_amazon, graceful_stop=True)


async def _local_worker_runtime_reconcile_loop() -> None:
    while True:
        try:
            await _reconcile_local_worker_runtime_once()
        except Exception:
            pass
        await asyncio.sleep(_local_device_reconcile_interval_seconds())


async def _bootstrap_local_worker_device() -> None:
    """Crea/asegura el worker local del servidor sin intervención.

    - Genera una key persistente en un volumen compartido (/keys)
    - Inserta/actualiza el registro WorkerDevice para autenticación
    """

    if str(os.getenv("KS_DISABLE_LOCAL_WORKER_BOOTSTRAP", "0")).strip().lower() in {"1", "true", "yes"}:
        return

    name = _local_worker_device_name()
    key_path = _local_worker_key_path()

    key = ""
    try:
        if key_path.exists():
            key = key_path.read_text(encoding="utf-8").strip()
    except Exception:
        key = ""

    if not key:
        key = secrets.token_urlsafe(32)
        try:
            key_path.parent.mkdir(parents=True, exist_ok=True)
            key_path.write_text(key + "\n", encoding="utf-8")
        except Exception:
            # No debe tumbar el servidor si no puede persistir la key.
            pass

    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
    default_mode = str(os.getenv("KS_LOCAL_WORKER_MODE", "both") or "both")

    try:
        async with AsyncSessionLocal() as session:
            # Migración suave: renombrar el dispositivo local antiguo.
            # (Solo si existe el nombre viejo y no hay ya un "Local").
            if name == "Local":
                res_old = await session.execute(
                    select(WorkerDevice).where(WorkerDevice.name == "Servidor (local)").limit(1)
                )
                old_device = res_old.scalar_one_or_none()
                if old_device is not None:
                    res_new = await session.execute(select(WorkerDevice.id).where(WorkerDevice.name == "Local").limit(1))
                    if res_new.scalar_one_or_none() is None:
                        old_device.name = "Local"

            res = await session.execute(select(WorkerDevice).where(WorkerDevice.name == name).limit(1))
            device = res.scalar_one_or_none()
            if device is None:
                device = WorkerDevice(
                    name=name,
                    access_key_hash=key_hash,
                    access_key_plain=None,
                    enabled=True,
                    mode=default_mode,
                    normal_concurrency=3,
                    amazon_processes=3,
                    sleep_seconds=60,
                )
                session.add(device)
            else:
                device.access_key_hash = key_hash
                device.access_key_plain = None
                device.enabled = True
                # Solo restaurar el modo si estaba vacío/None, nunca sobreescribir off intencional
                if not device.mode:
                    device.mode = default_mode

            await session.commit()
    except Exception:
        # No debe tumbar el servidor si falla el bootstrap.
        pass


async def _cleanup_worker_plaintext_keys() -> None:
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(
                update(WorkerDevice)
                .where(WorkerDevice.access_key_plain.is_not(None))
                .values(access_key_plain=None)
            )
            await session.commit()
    except Exception:
        pass

@app.on_event("startup")
async def on_startup():
    # Configurar logging para que log.info() en módulos de la app aparezcan en docker logs.
    # Uvicorn no configura el logger raíz (lo deja en WARNING), así que lo hacemos aquí.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,  # fuerza reconfiguración aunque uvicorn ya haya añadido handlers
    )
    # Silenciar loggers ruidosos de terceros
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("playwright").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Modo demo: datos inventados y nada de navegadores, workers ni tareas de scraping en segundo plano.
    if os.getenv("KS_DEMO_MODE", "0") == "1":
        from app.demo_seed import seed_if_empty
        try:
            await seed_if_empty()
        except Exception as e:
            logger.warning(f"[demo] No se pudieron crear los datos de ejemplo: {e}")
        return

    # Dispositivo local del servidor (worker incluido sin intervención)
    await _bootstrap_local_worker_device()
    await _cleanup_worker_plaintext_keys()
    asyncio.create_task(_local_worker_runtime_reconcile_loop())

    # Pre-calentar el browser compartido para que el primer Analizar no pague el arranque
    try:
        await get_shared_browser()
    except Exception:
        pass

    # Scheduler de backups (si están activados en settings)
    try:
        init_backup_scheduler()
    except Exception:
        pass

    # Plan diario de scraping: calcular al arrancar y luego cada día a las 03:00 UTC
    asyncio.create_task(_daily_plan_scheduler_loop())

    # Muestreo intradía del BSR de productos rentables (habilita el método de
    # "caídas de BSR" del nivel 2). Gratis: usa nuestro propio scraper.
    if os.getenv("BSR_SNAPSHOT_ENABLED", "1") not in ("0", "false", "False"):
        asyncio.create_task(_bsr_snapshot_scheduler_loop())


async def _daily_plan_scheduler_loop() -> None:
    """Calcula el plan diario de scraping a las 03:00 UTC y lo renueva cada día."""
    import asyncio as _asyncio
    from app.daily_scraping_plan import compute_daily_plan

    # Calcular inmediatamente al arrancar (para tener datos desde el inicio)
    try:
        async with AsyncSessionLocal() as session:
            plan = await compute_daily_plan(session, force=True)
            total = plan.get("global", {}).get("total_scrape_quota", 0)
            logger.info(f"[daily_plan] Plan inicial calculado: quota_total={total} productos")
    except Exception as e:
        logger.warning(f"[daily_plan] Error en cálculo inicial: {e}")

    while True:
        try:
            # Calcular cuánto falta para las 03:00 UTC del día siguiente
            now_dt = datetime.utcnow()
            next_run = now_dt.replace(hour=3, minute=0, second=0, microsecond=0)
            if next_run <= now_dt:
                next_run += timedelta(days=1)
            sleep_secs = (next_run - now_dt).total_seconds()
            logger.info(f"[daily_plan] Próximo cálculo en {sleep_secs/3600:.1f}h ({next_run.strftime('%Y-%m-%d %H:%M')} UTC)")
            await _asyncio.sleep(sleep_secs)

            async with AsyncSessionLocal() as session:
                plan = await compute_daily_plan(session, force=True)
                total = plan.get("global", {}).get("total_scrape_quota", 0)
                active = plan.get("global", {}).get("providers_active", 0)
                critical = plan.get("global", {}).get("providers_critical", 0)
                logger.info(
                    f"[daily_plan] Plan diario calculado: quota={total} "
                    f"activos={active} criticos={critical}"
                )
        except Exception as e:
            logger.warning(f"[daily_plan] Error en scheduler: {e}")
            await _asyncio.sleep(3600)  # reintentar en 1h si hay error


async def _bsr_snapshot_scheduler_loop() -> None:
    """Muestrea el BSR de los productos rentables varias veces al día.

    El nivel 2 de la estimación ("caídas de BSR", el método estándar de la
    industria) necesita ≥20 muestras a ≥1,5/día por ASIN. El scraping normal solo
    guardaba 1 snapshot/día, así que ese nivel nunca se activaba. Este job lo hace
    posible re-scrapeando con NUESTRO propio scraper (coste 0 €, solo CPU/red del
    servidor). Dosificado y configurable por variables de entorno:

      BSR_SNAPSHOT_ENABLED        (1)   activar/desactivar
      BSR_SNAPSHOT_INTERVAL_HOURS (6)   cada cuántas horas un ciclo (~4 muestras/día)
      BSR_SNAPSHOT_MAX_PRODUCTS   (150) máximo de ASINs por ciclo (dosis a Amazon)
      BSR_SNAPSHOT_DELAY_SECONDS  (6)   pausa entre peticiones (anti-baneo)
    """
    import asyncio as _asyncio

    interval_h = float(os.getenv("BSR_SNAPSHOT_INTERVAL_HOURS", "6") or 6)
    max_prod = int(os.getenv("BSR_SNAPSHOT_MAX_PRODUCTS", "150") or 150)
    delay_s = float(os.getenv("BSR_SNAPSHOT_DELAY_SECONDS", "6") or 6)

    # Espera inicial para no chocar con el arranque del backend.
    await _asyncio.sleep(600)

    while True:
        guardados = 0
        try:
            async with AsyncSessionLocal() as session:
                # Productos rentables con URL de Amazon (los que de verdad importan).
                stmt = (
                    select(ComparacionAmazon.id, ComparacionAmazon.url)
                    .where(
                        ComparacionAmazon.rentable != "no",
                        ComparacionAmazon.url.isnot(None),
                    )
                    .order_by(ComparacionAmazon.fecha_creacion.desc())
                    .limit(max_prod)
                )
                comps = (await session.execute(stmt)).all()

            logger.info(f"[bsr_snapshot] Ciclo: {len(comps)} productos rentables a muestrear")
            for comp_id, url in comps:
                try:
                    asin = extract_asin(url or "")
                    if not asin:
                        continue
                    res = await scrape_price_amazon(url)
                    if not res or not res.bsr:
                        await _asyncio.sleep(delay_s)
                        continue
                    # Insertar SIN el límite de 1/día → muestreo intradía real.
                    async with AsyncSessionLocal() as wsession:
                        wsession.add(BsrSnapshot(
                            comparacion_id=comp_id,
                            asin=asin,
                            bsr=res.bsr,
                            bsr_categoria=res.bsr_categoria,
                            badge_compras=res.badge_compras,
                            num_reseñas=res.num_reseñas,
                            precio=float(res.price) if res.price and res.price > 0 else None,
                            checked_at=datetime.utcnow(),
                        ))
                        await wsession.commit()
                    guardados += 1
                except Exception as e:
                    logger.debug(f"[bsr_snapshot] error en comp {comp_id}: {e}")
                await _asyncio.sleep(delay_s)

            logger.info(f"[bsr_snapshot] Ciclo completado: {guardados} snapshots guardados")
        except Exception as e:
            logger.warning(f"[bsr_snapshot] Error en ciclo: {e}")

        await _asyncio.sleep(max(0.5, interval_h) * 3600)


@app.on_event("shutdown")
async def on_shutdown():
    await close_shared_browser()


    # Bootstrap opcional de un admin (sin registro público)
    # Variables: KS_BOOTSTRAP_ADMIN_EMAIL, KS_BOOTSTRAP_ADMIN_PASSWORD
    try:
        admin_email = os.getenv("KS_BOOTSTRAP_ADMIN_EMAIL")
        admin_password = os.getenv("KS_BOOTSTRAP_ADMIN_PASSWORD")
        if admin_email and admin_password:
            async with AsyncSessionLocal() as session:
                res = await session.execute(select(User.id).limit(1))
                any_user = res.scalar_one_or_none()
                if any_user is None:
                    from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
                    from app.auth import UserManager

                    user_db = SQLAlchemyUserDatabase(session, User)
                    user_manager = UserManager(user_db)
                    uname = str(admin_email or "").split("@", 1)[0].strip().lower() or "admin"
                    user = await user_manager.create(
                        UserCreate(username=uname, email=admin_email, password=admin_password, role="admin", plan="premium"),
                        safe=False,
                    )
                    # asegurar flags de admin
                    await user_manager._update(
                        user,
                        {
                            "role": "admin",
                            "plan": "premium",
                            "is_superuser": True,
                            "is_active": True,
                        },
                    )
    except Exception:
        # No debe tumbar el servidor si falla el bootstrap.
        pass
    
    # Iniciar tarea de monitorización cada 15 minutos
    # asyncio.create_task(tarea_monitorizacion_periodica())

# Auth
app.include_router(fastapi_users.get_auth_router(bearer_backend), prefix="/auth/bearer", tags=["auth"])
app.include_router(fastapi_users.get_auth_router(cookie_backend), prefix="/auth/cookie", tags=["auth"])

# Cuenta / Admin
app.include_router(account_router)
app.include_router(admin_users_router)
app.include_router(admin_backup_router)
app.include_router(contabilidad_router)
app.include_router(domain_config_router)
app.include_router(url_push_router)
app.include_router(worker_devices_router)
app.include_router(worker_updates_router)
app.include_router(worker_portable_router)
app.include_router(contact_router)
app.include_router(register_router)
app.include_router(discount_codes_router)
app.include_router(api_keys_router)
app.include_router(billing_router)
app.include_router(invoices_router)
app.include_router(notas_router)
app.include_router(sugerencias_router)
app.include_router(reclamaciones_router)
app.include_router(user_analytics_router)

# Correo comercial (servidores SMTP, contactos, campañas) — 8/11/2026
from app.routers.admin_mail import router as admin_mail_router, public_router as mail_public_router
app.include_router(admin_mail_router)
app.include_router(mail_public_router)


def _resolve_frontend_dir() -> Path | None:
    candidates: list[Path] = []

    configured = str(os.getenv("KS_FRONTEND_DIR", "")).strip()
    if configured:
        candidates.append(Path(configured))

    # Contenedor backend con el frontend montado como volumen de solo lectura.
    candidates.append(Path("/app/frontend/prueba"))

    # Ejecucion local desde el repo (backend/app/main.py -> ../../frontend/prueba).
    candidates.append(Path(__file__).resolve().parents[2] / "frontend" / "prueba")

    for candidate in candidates:
        try:
            if candidate.exists() and candidate.is_dir():
                return candidate
        except Exception:
            continue
    return None


class FrontendStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        if response.status_code < 400:
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response


_frontend_dir = _resolve_frontend_dir()

@app.get("/")
def root(request: Request):
    accept = (request.headers.get("accept") or "").lower()
    if _frontend_dir is not None and ("text/html" in accept or "*/*" in accept):
        landing_path = _frontend_dir / "landing.html"
        if landing_path.exists():
            return FileResponse(
                landing_path,
                headers={
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                    "Pragma": "no-cache",
                    "Expires": "0",
                },
            )

    return {"mensaje": "Backend FastAPI funcionando correctamente con fastapi-users 14 y Scraper"}

# RUTA ELIMINADA - Ollama ya no se usa
# @app.get("/preguntar-ia")
# async def preguntar_ia(pregunta: str = Query(..., min_length=3)):
#     respuesta = await query_ollama(pregunta)
#     return {"respuesta": respuesta}

@app.get("/scrap-web")
async def scrap_web(
    url: str = Query(..., min_length=10),
    instrucciones: str = Query(..., min_length=5)
):
    resultado = ejecutar_scrape_externo(url, instrucciones)
    return {"resultado": resultado}

@app.get("/scrap-externo")
async def scrap_externo(url: str = Query(...), instrucciones: str = Query(...)):
    result = subprocess.run(
        ["python", "app/wrapper_scraper.py", url, instrucciones],
        capture_output=True,
        text=True, encoding="utf-8"
    )
    return {"salida": result.stdout.strip()}
from app.scraper_controller import router as scraper_router
app.include_router(scraper_router, prefix="/scraper", tags=["scraping"])



import subprocess

@app.post("/scrapers/crear")
async def crear_job_scraper(num_scrapers: int = Query(default=1, ge=1)):
    """
    Crea un nuevo trabajo de scraping.
    Retorna job_id para monitorear.
    """
    try:
        job_id = await scraper_job_manager.create_job(num_scrapers)
        ks_log(
            "navegaciones",
            "Crear job scrapers generales",
            job_id=job_id,
            num_scrapers=num_scrapers,
        )
        return {
            "job_id": job_id,
            "status": "created",
            "num_scrapers": num_scrapers
        }
    except ValueError as e:
        return {"error": str(e)}, 400


@app.post("/scrapers/{job_id}/iniciar")
async def iniciar_job_scraper(job_id: str):
    """
    Inicia un trabajo de scraping.
    """
    try:
        resultado = await scraper_job_manager.start_job(job_id)
        ks_log("navegaciones", "Iniciar job scrapers generales", job_id=job_id)
        return resultado
    except ValueError as e:
        return {"error": str(e)}, 400


@app.post("/scrapers/{job_id}/detener")
async def detener_job_scraper(job_id: str):
    """
    Detiene un trabajo de scraping en ejecución.
    """
    try:
        resultado = await scraper_job_manager.stop_job(job_id)
        ks_log("navegaciones", "Detener job scrapers generales", job_id=job_id)
        return resultado
    except ValueError as e:
        return {"error": str(e)}, 400


@app.post("/scrapers/{job_id}/pausar")
async def pausar_job_scraper(job_id: str):
    """
    Pausa un trabajo de scraping (UNIX/Linux).
    """
    try:
        resultado = await scraper_job_manager.pause_job(job_id)
        return resultado
    except ValueError as e:
        return {"error": str(e)}, 400


@app.post("/scrapers/{job_id}/reanudar")
async def reanudar_job_scraper(job_id: str):
    """
    Reanuda un trabajo de scraping pausado (UNIX/Linux).
    """
    try:
        resultado = await scraper_job_manager.resume_job(job_id)
        return resultado
    except ValueError as e:
        return {"error": str(e)}, 400


@app.get("/scrapers/{job_id}/estado")
async def obtener_estado_job(job_id: str):
    """
    Obtiene el estado de un trabajo de scraping.
    """
    try:
        resultado = await scraper_job_manager.get_job_status(job_id)
        return resultado
    except ValueError as e:
        return {"error": str(e)}, 400


@app.get("/scrapers/listado")
async def listar_todos_jobs():
    """
    Lista todos los trabajos de scraping (activos y completados).
    """
    resultado = await scraper_job_manager.get_all_jobs()
    return resultado


@app.get("/scrapers/fuente")
async def get_scrapers_fuente():
    """Ajuste de que fuente usa el scraping: script de dominio o plan estatico."""
    from app.scraper_fuente import cargar, FUENTES
    from sqlalchemy import select, func
    from app.models import DomainConfig
    import json as _json, os as _os

    cfg = cargar()
    try:
        async with AsyncSessionLocal() as s:
            con_script = (await s.execute(
                select(func.count()).select_from(DomainConfig).where(DomainConfig.scrape_script != "")
            )).scalar() or 0
    except Exception:
        con_script = None
    try:
        ruta = _os.path.join(_os.path.dirname(__file__), "static_scraping_plans.json")
        with open(ruta, "r", encoding="utf-8") as f:
            con_plan = len(_json.load(f))
    except Exception:
        con_plan = None
    return {
        **cfg,
        "opciones": list(FUENTES),
        "dominios_con_script": con_script,
        "dominios_con_plan": con_plan,
        "explicacion": {
            "auto": "Usa el script del dominio si existe; si no, el plan estatico.",
            "script": "Solo scripts de domain_configs. Si el dominio no tiene, no se scrapea.",
            "plan": "Solo planes de static_scraping_plans.json (comportamiento antiguo).",
        },
    }


@app.post("/scrapers/fuente")
async def post_scrapers_fuente(payload: dict):
    """Cambia la fuente, global o por dominio. Ej: {"fuente":"auto","por_dominio":{"carrefour.es":"plan"}}"""
    from app.scraper_fuente import guardar
    return guardar(payload or {})


@app.post("/ejecutar-scrapers/")
async def ejecutar_scrapers(num_scrapers: int = 1):
    """
    Endpoint legacy para ejecutar scrapers rápidamente.
    Crea, inicia y retorna el job_id.
    """
    try:
        job_id = await scraper_job_manager.create_job(num_scrapers)
        resultado = await scraper_job_manager.start_job(job_id)
        return resultado
    except ValueError as e:
        return {"error": str(e)}, 400


@app.post("/scrapers/detener-todos")
async def detener_todos_scrapers():
    """
    Detiene TODOS los scrapers generales activos.
    Útil para controlar desde cualquier pestaña/dispositivo.
    """
    try:
        resultado = await scraper_job_manager.stop_all_jobs()
        ks_log("navegaciones", "Detener todos los scrapers generales")
        return resultado
    except Exception as e:
        return {"error": str(e)}, 500


@app.post("/scrapers/detener-todos-elegante")
async def detener_todos_scrapers_elegante():
    """
    Solicita una parada elegante de todos los scrapers generales locales.
    Marca los jobs como stopping y deja que drenen la URL actual.
    """
    try:
        resultado = await scraper_job_manager.stop_all_jobs_with_options(graceful_only=True)
        ks_log("navegaciones", "Detener todos los scrapers generales (elegante)")
        return resultado
    except Exception as e:
        return {"error": str(e)}, 500


@app.get("/scrapers/activos")
async def obtener_scrapers_activos():
    """
    Obtiene información de scrapers activos en tiempo real.
    """
    return {
        "generales_activos": scraper_job_manager.get_running_count(),
        "generales_max": scraper_job_manager.max_concurrent
    }


# ========== ENDPOINTS DE AMAZON SCRAPERS ==========

@app.post("/amazon-scrapers/crear")
async def crear_job_amazon_scraper(
    num_scrapers: int = Query(default=1, ge=1),
    modo_busqueda: str = Query(default="ambos", description="'ean' solo EAN/ISBN, 'nombre' solo nombre+IA, 'ambos' EAN primero con fallback a nombre"),
    proveedor: str = Query(default="", description="Dominio exacto del proveedor a procesar, p.ej. 'mediamarkt.es'. Vacío = todos los proveedores."),
    max_productos: int = Query(default=0, ge=0, description="Límite de productos a procesar en este ciclo (0 = sin límite adicional)."),
):
    """
    Crea un nuevo trabajo de Amazon scraping.
    Máximo 5 scrapers Amazon simultáneos (son más pesados).

    - **modo_busqueda=ean**: busca exclusivamente por EAN/ISBN. Productos sin EAN quedan sin resultados.
    - **modo_busqueda=nombre**: ignora el EAN y usa siempre búsqueda por nombre + modelo semántico (IA).
    - **modo_busqueda=ambos** (por defecto): usa EAN si está disponible; si no hay EAN o no encuentra ASIN, hace fallback a búsqueda por nombre.
    - **proveedor**: filtra la cola por proveedor. Si se pasan varios workers con el mismo proveedor, se reparten los productos entre ellos gracias al sistema de claim distribuido.
    """
    try:
        env_overrides = {}
        if max_productos > 0:
            env_overrides["KS_MAX_PRODUCTOS"] = str(max_productos)
        job_id = await amazon_scraper_job_manager.create_job(
            num_scrapers, modo_busqueda=modo_busqueda, proveedor_filtro=proveedor,
            env_overrides=env_overrides,
        )
        ks_log(
            "navegaciones",
            "Crear job scrapers Amazon",
            job_id=job_id,
            num_scrapers=num_scrapers,
            modo_busqueda=modo_busqueda,
            proveedor_filtro=proveedor or None,
            max_productos=max_productos or None,
        )
        return {
            "job_id": job_id,
            "status": "created",
            "num_scrapers": num_scrapers,
            "modo_busqueda": modo_busqueda,
            "proveedor_filtro": proveedor or None,
            "max_productos": max_productos or None,
        }
    except ValueError as e:
        return {"error": str(e)}, 400


@app.post("/amazon-scrapers/{job_id}/iniciar")
async def iniciar_job_amazon_scraper(job_id: str):
    """Inicia un trabajo de Amazon scraping."""
    try:
        resultado = await amazon_scraper_job_manager.start_job(job_id)
        ks_log("navegaciones", "Iniciar job scrapers Amazon", job_id=job_id)
        return resultado
    except ValueError as e:
        return {"error": str(e)}, 400


@app.post("/amazon-scrapers/{job_id}/detener")
async def detener_job_amazon_scraper(job_id: str):
    """Detiene un trabajo de Amazon scraping en ejecución."""
    try:
        resultado = await amazon_scraper_job_manager.stop_job(job_id)
        ks_log("navegaciones", "Detener job scrapers Amazon", job_id=job_id)
        return resultado
    except ValueError as e:
        return {"error": str(e)}, 400


@app.get("/amazon-scrapers/{job_id}/estado")
async def obtener_estado_amazon_job(job_id: str):
    """Obtiene el estado de un trabajo de Amazon scraping."""
    try:
        resultado = await amazon_scraper_job_manager.get_job_status(job_id)
        return resultado
    except ValueError as e:
        return {"error": str(e)}, 400


@app.get("/amazon-scrapers/listado")
async def listar_todos_amazon_jobs():
    """Lista todos los trabajos de Amazon scraping."""
    resultado = await amazon_scraper_job_manager.get_all_jobs()
    return resultado


@app.post("/ejecutar-amazon-scrapers/")
async def ejecutar_amazon_scrapers(num_scrapers: int = 1):
    """
    Endpoint rápido para ejecutar Amazon scrapers.
    Crea, inicia y retorna el job_id.
    """
    try:
        job_id = await amazon_scraper_job_manager.create_job(num_scrapers)
        resultado = await amazon_scraper_job_manager.start_job(job_id)
        return resultado
    except ValueError as e:
        return {"error": str(e)}, 400


@app.post("/amazon-scrapers/detener-todos")
async def detener_todos_amazon_scrapers():
    """
    Detiene TODOS los scrapers Amazon activos.
    Útil para controlar desde cualquier pestaña/dispositivo.
    """
    try:
        resultado = await amazon_scraper_job_manager.stop_all_jobs()
        ks_log("navegaciones", "Detener todos los scrapers Amazon")
        return resultado
    except Exception as e:
        return {"error": str(e)}, 500


@app.post("/amazon-scrapers/detener-todos-elegante")
async def detener_todos_amazon_scrapers_elegante():
    """
    Solicita una parada elegante de todos los Amazon scrapers locales.
    Marca los jobs como stopping y deja que drenen la comparación actual.
    """
    try:
        resultado = await amazon_scraper_job_manager.stop_all_jobs_with_options(graceful_only=True)
        ks_log("navegaciones", "Detener todos los scrapers Amazon (elegante)")
        return resultado
    except Exception as e:
        return {"error": str(e)}, 500


@app.get("/amazon-scrapers/activos")
async def obtener_amazon_scrapers_activos():
    """
    Obtiene información de scrapers Amazon activos en tiempo real.
    """
    return {
        "amazon_activos": amazon_scraper_job_manager.get_running_count(),
        "amazon_max": amazon_scraper_job_manager.max_concurrent
    }


# ========== ENDPOINT COMBINADO PARA CONTROLAR TODO ==========

@app.get("/scrapers/estado-global")
async def obtener_estado_global_scrapers():
    """
    Obtiene el estado global de TODOS los scrapers (generales + Amazon).
    Útil para sincronizar el estado entre múltiples pestañas/dispositivos.
    """
    def _count_processes_by_cmd_substrings(substrings: list[str]) -> int:
        count = 0
        try:
            for proc in psutil.process_iter(attrs=["cmdline"]):
                cmd_list = proc.info.get("cmdline") or []
                if not cmd_list:
                    continue

                first = (cmd_list[0] or "").lower()
                if "xvfb-run" in first or first.endswith("/xvfb-run"):
                    continue
                if first in {"bash", "/bin/bash", "sh", "/bin/sh"}:
                    continue

                if "python" not in first:
                    continue

                cmdline = " ".join(cmd_list)
                if any(s in cmdline for s in substrings):
                    count += 1
        except Exception:
            return 0
        return count

    generales_mgr = scraper_job_manager.get_running_count()
    amazon_mgr = amazon_scraper_job_manager.get_running_count()

    generales_ps = _count_processes_by_cmd_substrings([
        "-m app.run_scraper_batch",
        "app.run_scraper_batch",
        "run_scraper_batch",
    ])
    amazon_ps = _count_processes_by_cmd_substrings([
        "-m app.amazon_scraper",
        "app.amazon_scraper",
        "amazon_scraper",
    ])

    generales_activos = max(generales_mgr, generales_ps)
    amazon_activos = max(amazon_mgr, amazon_ps)

    return {
        "generales": {
            "activos": generales_activos,
            "max": scraper_job_manager.max_concurrent,
            "activos_mgr": generales_mgr,
            "activos_ps": generales_ps,
        },
        "amazon": {
            "activos": amazon_activos,
            "max": amazon_scraper_job_manager.max_concurrent,
            "activos_mgr": amazon_mgr,
            "activos_ps": amazon_ps,
        },
        "total_activos": generales_activos + amazon_activos,
    }


@app.post("/scrapers/detener-todo")
async def detener_absolutamente_todo():
    """
    Detiene TODOS los scrapers (generales + Amazon) de una vez.
    """
    resultado_generales = await scraper_job_manager.stop_all_jobs()
    resultado_amazon = await amazon_scraper_job_manager.stop_all_jobs()

    procesos_generales = int(resultado_generales.get("stopped_processes") or 0)
    procesos_amazon = int(resultado_amazon.get("stopped_processes") or 0)
    
    return {
        "generales": resultado_generales,
        "amazon": resultado_amazon,
        "total_detenidos": int(resultado_generales["stopped_count"]) + int(resultado_amazon["stopped_count"]),
        "total_procesos_detenidos": procesos_generales + procesos_amazon,
    }


# ========== ENDPOINTS DE MONITORIZACIÓN ==========

@app.get("/health")
async def health_check():
    """Endpoint simple de salud para verificar conectividad"""
    return {"status": "ok", "timestamp": datetime.utcnow().isoformat()}

@app.get("/monitor/metricas-actuales")
async def obtener_metricas_actuales(
    device_id: str | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
):
    """Captura y retorna las métricas actuales sin guardarlas"""
    def _count_processes_by_cmd_substrings(substrings: list[str]) -> int:
        """Fallback: cuenta procesos vivos por coincidencia en cmdline.

        Esto cubre el caso en el que un scraper se lance fuera del job manager
        (por ejemplo manualmente), y el contador del manager se queda a 0.
        """
        count = 0
        try:
            for proc in psutil.process_iter(attrs=["cmdline"]):
                cmd_list = proc.info.get("cmdline") or []
                if not cmd_list:
                    continue

                # Evitar contar wrappers (xvfb-run, bash -c, etc.) que contienen el comando
                # y harían que cada scraper cuente doble.
                first = (cmd_list[0] or "").lower()
                if "xvfb-run" in first or first.endswith("/xvfb-run"):
                    continue
                if first in {"bash", "/bin/bash", "sh", "/bin/sh"}:
                    continue

                # Contar solo procesos python reales.
                if "python" not in first:
                    continue

                cmdline = " ".join(cmd_list)
                if any(s in cmdline for s in substrings):
                    count += 1
        except Exception:
            return 0
        return count

    # Scrapers activos — suma procesos locales + heartbeats de workers remotos
    scrapers_generales_mgr = scraper_job_manager.get_running_count()
    scrapers_amazon_mgr = amazon_scraper_job_manager.get_running_count()

    scrapers_generales_ps = _count_processes_by_cmd_substrings([
        "-m app.run_scraper_batch",
        "app.run_scraper_batch",
        "run_scraper_batch",
    ])
    scrapers_amazon_ps = _count_processes_by_cmd_substrings([
        "-m app.amazon_scraper",
        "app.amazon_scraper",
        "amazon_scraper",
    ])

    scrapers_generales_activos = max(scrapers_generales_mgr, scrapers_generales_ps)
    scrapers_amazon_activos = max(scrapers_amazon_mgr, scrapers_amazon_ps)

    # Sumar lo reportado por workers remotos vía heartbeat (acumulado por device)
    try:
        from app.routers.worker_devices import _WORKER_SCRAPER_TOTALS
        _ttl = max(15, int(os.getenv("KS_WORKER_ONLINE_SEC", "120")))
        _now_ts = datetime.utcnow()
        for _entry in _WORKER_SCRAPER_TOTALS.values():
            _upd = _entry.get("updated_at")
            if not isinstance(_upd, datetime) or (_now_ts - _upd).total_seconds() > _ttl:
                continue
            scrapers_generales_activos += int(_entry.get("normal") or 0)
            scrapers_amazon_activos += int(_entry.get("amazon") or 0)
    except Exception:
        pass

    total_scrapers_activos = scrapers_generales_activos + scrapers_amazon_activos

    # CPU / RAM (no debe depender de la BD)
    # En algunos entornos (contenedores/WSL), psutil.cpu_percent puede quedarse en 0.
    # Como fallback, medimos CPU del proceso del backend.
    try:
        local_metrics = get_local_system_metrics()
        cpu_sistema = float(local_metrics.get("cpu_percent")) if local_metrics.get("cpu_percent") is not None else float(psutil.cpu_percent(interval=0.1))
        proc = psutil.Process()
        cpu_proc_raw = float(proc.cpu_percent(interval=0.1))
        cores = int(local_metrics.get("cpu_cores") or psutil.cpu_count(logical=True) or 1)
        cpu_proc = min(100.0, cpu_proc_raw / float(cores))
        cpu_porcentaje = max(cpu_sistema, cpu_proc)
    except Exception:
        cpu_porcentaje = 0.0

    try:
        local_metrics = get_local_system_metrics()
        cpu_cores = int(local_metrics.get("cpu_cores") or psutil.cpu_count(logical=True) or 0)
    except Exception:
        cpu_cores = 0

    try:
        local_metrics = get_local_system_metrics()
        ram_porcentaje = float(local_metrics.get("ram_percent") or 0.0)
        ram_used_mb = float(local_metrics.get("ram_used_mb") or 0.0)
        ram_total_mb = float(local_metrics.get("ram_total_mb") or 0.0)
    except Exception:
        ram_porcentaje = 0.0
        ram_used_mb = 0.0
        ram_total_mb = 0.0

    now = datetime.utcnow()
    hace_15m = now - timedelta(minutes=15)
    hace_24h = now - timedelta(hours=24)

    # Defaults (si algo falla en BD, el endpoint sigue respondiendo)
    productos_scrapeados_total = 0
    productos_scrapeados_ultimos_15m = 0
    productos_comparados_total = 0
    productos_aprobados_total = 0
    productos_rentables_total = 0
    productos_rentables_ultimos_15m = 0
    productos_rentables_ultimas_24h = 0
    promedio_rentables_por_hora_24h = 0.0
    velocidad_scraping = 0.0
    tiempo_promedio_entre_aciertos = 0.0
    ultimo_acierto_hace_texto = "N/A"
    tasa_exito_comparacion = 0.0
    tasa_aprobacion = 0.0
    tasa_exito_scraping = 0.0
    productos_fallidos_total = 0
    comparaciones_intentadas_ultimos_15m = 0
    comparaciones_guardadas_ultimos_15m = 0
    db_error = None
    urls_progress: dict | None = None
    urls_progress_error: str | None = None

    try:
        # Usar el reloj de la BD para ventanas temporales (evita desajustes de timezone)
        now_db = (await session.execute(select(func.now()))).scalar_one()
        hace_15m_db = func.now() - text("interval '15 minutes'")
        hace_24h_db = func.now() - text("interval '24 hours'")
        now = now_db

        def _to_naive(dt: datetime | None) -> datetime | None:
            if dt is None:
                return None
            return dt.replace(tzinfo=None) if getattr(dt, "tzinfo", None) is not None else dt

        # Totales
        productos_scrapeados_total = (await session.execute(select(func.count(ProductoScrapeado.id)))).scalar() or 0
        # "Productos comparados" = cada comparación que hace la IA.
        # Preferimos eventos (intentada). Si no hay eventos, caemos a comparaciones guardadas.
        intentadas_total = (
            (await session.execute(
                select(func.count(ComparacionEvento.id)).where(ComparacionEvento.tipo == "intentada")
            )).scalar()
            or 0
        )
        if intentadas_total <= 0:
            intentadas_total = (
                (await session.execute(select(func.count(ComparacionAmazon.id)))).scalar() or 0
            )
        productos_comparados_total = intentadas_total
        productos_aprobados_total = (await session.execute(select(func.count(ProductoAprobado.id)))).scalar() or 0

        # Rentables = rentable != 'no' (incluye 'si', 'solo_fbm', 'solo_fba')
        productos_rentables_total = (
            (await session.execute(
                select(func.count(ComparacionAmazon.id)).where(ComparacionAmazon.rentable != "no")
            )).scalar()
            or 0
        )

        # Últimos 15 minutos
        productos_scrapeados_ultimos_15m = (
            (await session.execute(
                select(func.count(ProductoScrapeado.id)).where(ProductoScrapeado.fecha_scraping >= hace_15m_db)
            )).scalar()
            or 0
        )

        productos_rentables_ultimos_15m = (
            (await session.execute(
                select(func.count(ComparacionAmazon.id)).where(
                    ComparacionAmazon.fecha_creacion >= hace_15m_db,
                    ComparacionAmazon.rentable != "no",
                )
            )).scalar()
            or 0
        )

        productos_rentables_ultimas_24h = (
            (await session.execute(
                select(func.count(ComparacionAmazon.id)).where(
                    ComparacionAmazon.fecha_creacion >= hace_24h_db,
                    ComparacionAmazon.rentable != "no",
                )
            )).scalar()
            or 0
        )
        promedio_rentables_por_hora_24h = float(productos_rentables_ultimas_24h) / 24.0

        # Comparaciones intentadas (IA) en los últimos 15m → velocidad en comp/min
        # (Fallback: si no se registran eventos, usar tablas de comparaciones)
        comparaciones_intentadas_ultimos_15m = (
            (await session.execute(
                select(func.count(ComparacionEvento.id)).where(
                    ComparacionEvento.tipo == "intentada",
                    ComparacionEvento.fecha >= hace_15m_db,
                )
            )).scalar()
            or 0
        )

        if comparaciones_intentadas_ultimos_15m <= 0:
            # Muchas instalaciones no escriben ComparacionEvento, pero sí ProductoComparado/ComparacionAmazon.
            comparaciones_intentadas_ultimos_15m = (
                (await session.execute(
                    select(func.count(ProductoComparado.id)).where(ProductoComparado.fecha_comparacion >= hace_15m_db)
                )).scalar()
                or 0
            )

        if comparaciones_intentadas_ultimos_15m <= 0:
            comparaciones_intentadas_ultimos_15m = (
                (await session.execute(
                    select(func.count(ComparacionAmazon.id)).where(ComparacionAmazon.fecha_creacion >= hace_15m_db)
                )).scalar()
                or 0
            )

        # Comparaciones guardadas (registros persistidos) últimos 15m
        comparaciones_guardadas_ultimos_15m = (
            (await session.execute(
                select(func.count(ComparacionAmazon.id)).where(ComparacionAmazon.fecha_creacion >= hace_15m_db)
            )).scalar()
            or 0
        )

        velocidad_scraping = float(comparaciones_intentadas_ultimos_15m) / 15.0

        # Fallback Amazon: si hay scraper Amazon activo pero no se registran comparaciones/eventos
        # (p.ej. se filtran antes de IA), estimamos velocidad contando productos procesados en el job log.
        if velocidad_scraping <= 0.0 and scrapers_amazon_activos > 0:
            try:
                log_dir = get_log_dir()
                if os.path.isdir(log_dir):
                    # Formato típico: 2026-02-24 02:03:19,625 - INFO - [36] PRODUCTO: ...
                    rx = re.compile(r"^(?P<dt>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})\s+-\s+(?P<lvl>[A-Z]+)\s+-\s*(?P<msg>.*)$")
                    rx_prod = re.compile(r"\bPRODUCTO:\b", re.IGNORECASE)

                    now_naive = now.replace(tzinfo=None) if getattr(now, "tzinfo", None) is not None else now
                    window_start = now_naive - timedelta(minutes=15)

                    files = [
                        os.path.join(log_dir, name)
                        for name in os.listdir(log_dir)
                        if name.startswith("amazon_job_") and name.endswith(".log")
                    ]
                    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)

                    count_prod = 0
                    for path in files[:2]:
                        for ln in tail_lines(path, max_lines=5000):
                            line = (ln or "").strip()
                            if not line:
                                continue
                            m = rx.match(line)
                            if not m:
                                continue
                            try:
                                dt = datetime.strptime(m.group("dt"), "%Y-%m-%d %H:%M:%S,%f")
                            except Exception:
                                continue
                            if dt < window_start:
                                continue
                            msg = m.group("msg") or ""
                            if rx_prod.search(msg):
                                count_prod += 1

                    if count_prod > 0:
                        velocidad_scraping = float(count_prod) / 15.0
            except Exception:
                pass

        # Último acierto (rentable)
        last_hit = (
            (await session.execute(
                select(func.max(ComparacionAmazon.fecha_creacion)).where(ComparacionAmazon.rentable != "no")
            )).scalar()
        )
        if last_hit:
            # Postgres puede devolver `now()` con tzinfo, pero nuestros timestamps pueden ser naive.
            # Normalizamos ambos para evitar errores y mostrar "hace Xm" correctamente.
            now_delta = _to_naive(now)
            last_hit_delta = _to_naive(last_hit)
            delta = (now_delta - last_hit_delta) if (now_delta and last_hit_delta) else timedelta(0)
            seconds = max(0, int(delta.total_seconds()))
            if seconds < 60:
                ultimo_acierto_hace_texto = f"hace {seconds}s"
            elif seconds < 3600:
                ultimo_acierto_hace_texto = f"hace {seconds // 60}m"
            elif seconds < 86400:
                ultimo_acierto_hace_texto = f"hace {seconds // 3600}h"
            else:
                ultimo_acierto_hace_texto = f"hace {seconds // 86400}d"

        # Tiempo promedio entre aciertos (últimos 20 aciertos)
        rows = await session.execute(
            select(ComparacionAmazon.fecha_creacion)
            .where(ComparacionAmazon.rentable != "no")
            .order_by(desc(ComparacionAmazon.fecha_creacion))
            .limit(20)
        )
        fechas = [r[0] for r in rows.all() if r and r[0]]
        fechas = [_to_naive(f) for f in fechas if f]
        fechas.sort()
        if len(fechas) >= 2:
            diffs = []
            for i in range(1, len(fechas)):
                diffs.append((fechas[i] - fechas[i - 1]).total_seconds() / 60.0)
            if diffs:
                tiempo_promedio_entre_aciertos = float(sum(diffs) / len(diffs))

        # Tasa éxito comparación: rentables / intentadas
        if intentadas_total > 0:
            tasa_exito_comparacion = (float(productos_rentables_total) / float(intentadas_total)) * 100.0

        # Tasa aprobación: aprobados / comparados
        if productos_comparados_total > 0:
            tasa_aprobacion = (float(productos_aprobados_total) / float(productos_comparados_total)) * 100.0

        # Tasa éxito scraping: urls completadas / urls totales (tabla scraping_state)
        urls_total = (await session.execute(select(func.count(EstadoScraping.id)))).scalar() or 0
        urls_ok = (
            (await session.execute(
                select(func.count(EstadoScraping.id)).where(EstadoScraping.estado == "completado")
            )).scalar()
            or 0
        )
        if urls_total > 0:
            tasa_exito_scraping = (float(urls_ok) / float(urls_total)) * 100.0

        # Eliminadas a mano (evento)
        productos_fallidos_total = (
            (await session.execute(
                select(func.count(ComparacionEvento.id)).where(ComparacionEvento.tipo == "eliminada_manual")
            )).scalar()
            or 0
        )
    except Exception as e:
        db_error = str(e)

    # Progreso de URLs del scraper (mejor esfuerzo)
    try:
        row = (
            await session.execute(
                select(ScraperUrlsProgress).where(ScraperUrlsProgress.key == "general")
            )
        ).scalar_one_or_none()

        # Fallback: si el CSV está vacío/no montado en el contenedor, usamos el total de la tabla
        # `scraping_state` para que el monitor pueda mostrar el denominador.
        live_total = _count_urls_csv(URLS_CSV_PATH)
        db_total = int(urls_total or 0)
        fallback_total = int(live_total) if int(live_total) > 0 else db_total

        if row is not None:
            # Mantener el total sincronizado con el CSV en tiempo (casi) real.
            # Esto cubre el caso de que se agreguen URLs mientras el scraper ya está corriendo.
            total_for_display = int(row.total_urls or 0)
            if live_total > 0:
                total_for_display = int(live_total)
                if int(row.total_urls or 0) != int(live_total):
                    row.total_urls = int(live_total)
                    row.updated_at = datetime.utcnow()
                    try:
                        await session.commit()
                    except Exception:
                        await session.rollback()

            # Si no hay total en progreso, usar fallback BD.
            if total_for_display <= 0 and fallback_total > 0:
                total_for_display = int(fallback_total)

            urls_progress = {
                "total_urls": total_for_display,
                "processed_urls": int(row.processed_urls or 0),
                "ok_urls": int(row.ok_urls or 0),
                "fail_urls": int(row.fail_urls or 0),
                "vuelta_actual": int(row.vuelta_actual or 0),
                "last_url": row.last_url,
                "last_estado": row.last_estado,
                "started_at": row.started_at.isoformat() if row.started_at else None,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
        else:
            # Si aún no existe registro de progreso, al menos exponer el total.
            if fallback_total > 0:
                urls_progress = {
                    "total_urls": int(fallback_total),
                    "processed_urls": 0,
                    "ok_urls": 0,
                    "fail_urls": 0,
                    "vuelta_actual": 0,
                    "last_url": None,
                    "last_estado": None,
                    "started_at": None,
                    "updated_at": None,
                }
    except Exception as e:
        urls_progress_error = str(e)

    device_error: str | None = None
    device_info: dict | None = None
    if device_id:
        try:
            res = await session.execute(select(WorkerDevice).where(WorkerDevice.id == device_id))
            dev = res.scalar_one_or_none()
            if dev is None:
                device_error = "device_not_found"
            else:
                local_override = None
                if str(getattr(dev, "name", "") or "") == _local_worker_device_name():
                    local_override = get_local_system_metrics()

                # Override de recursos con el heartbeat del worker seleccionado.
                # El resto de métricas siguen siendo globales (BD) por diseño.
                if local_override and local_override.get("cpu_percent") is not None:
                    try:
                        cpu_porcentaje = float(local_override.get("cpu_percent"))
                    except Exception:
                        pass
                elif getattr(dev, "cpu_percent", None) is not None:
                    try:
                        cpu_porcentaje = float(dev.cpu_percent)
                    except Exception:
                        pass
                if local_override and local_override.get("cpu_cores") is not None:
                    try:
                        cpu_cores = int(local_override.get("cpu_cores"))
                    except Exception:
                        pass
                elif getattr(dev, "cpu_cores", None) is not None:
                    try:
                        cpu_cores = int(dev.cpu_cores)
                    except Exception:
                        pass
                if local_override and local_override.get("ram_percent") is not None:
                    try:
                        ram_porcentaje = float(local_override.get("ram_percent"))
                    except Exception:
                        pass
                elif getattr(dev, "ram_percent", None) is not None:
                    try:
                        ram_porcentaje = float(dev.ram_percent)
                    except Exception:
                        pass

                if local_override and local_override.get("ram_used_mb") is not None:
                    try:
                        ram_used_mb = float(local_override.get("ram_used_mb"))
                    except Exception:
                        pass
                elif getattr(dev, "ram_used_mb", None) is not None:
                    try:
                        ram_used_mb = float(dev.ram_used_mb)
                    except Exception:
                        pass
                if local_override and local_override.get("ram_total_mb") is not None:
                    try:
                        ram_total_mb = float(local_override.get("ram_total_mb"))
                    except Exception:
                        pass
                elif getattr(dev, "ram_total_mb", None) is not None:
                    try:
                        ram_total_mb = float(dev.ram_total_mb)
                    except Exception:
                        pass

                online_sec = int(os.getenv("KS_WORKER_ONLINE_SEC", "120") or "120")
                online = False
                try:
                    if dev.last_seen is not None:
                        online = (datetime.utcnow() - dev.last_seen) <= timedelta(seconds=online_sec)
                except Exception:
                    online = False

                device_info = {
                    "id": dev.id,
                    "name": dev.name,
                    "online": bool(online),
                    "last_seen": dev.last_seen.isoformat() if dev.last_seen else None,
                    "last_heartbeat": dev.last_heartbeat.isoformat() if getattr(dev, "last_heartbeat", None) else None,
                }

                # Métricas por dispositivo (actividad real del worker) basadas en receipts.
                # Esto permite que al seleccionar un dispositivo en el monitor, las métricas
                # reflejen el trabajo de ESE worker y no el total global.
                try:
                    window_start = datetime.utcnow() - timedelta(minutes=15)
                    window_start_24h = datetime.utcnow() - timedelta(hours=24)

                    base_filters = [
                        WorkerReportReceipt.device_id == dev.id,
                        WorkerReportReceipt.status == "done",
                        WorkerReportReceipt.finished_at.is_not(None),
                    ]

                    async def _count_receipts(kind: str, since: datetime | None = None, only_ok: bool | None = None) -> int:
                        filters = list(base_filters)
                        filters.append(WorkerReportReceipt.kind == kind)
                        if since is not None:
                            filters.append(WorkerReportReceipt.finished_at >= since)
                        if only_ok is True:
                            filters.append(WorkerReportReceipt.error.is_(None))
                        if only_ok is False:
                            filters.append(WorkerReportReceipt.error.is_not(None))
                        return int((await session.execute(select(func.count(WorkerReportReceipt.id)).where(*filters))).scalar() or 0)

                    async def _sum_receipt_json_int(kind: str, key: str, since: datetime | None = None) -> int:
                        filters = list(base_filters)
                        filters.append(WorkerReportReceipt.kind == kind)
                        if since is not None:
                            filters.append(WorkerReportReceipt.finished_at >= since)

                        # Intentar sumar en SQL (Postgres JSON). Si falla, fallback a sumar en Python.
                        try:
                            expr = func.coalesce(func.sum(cast(WorkerReportReceipt.response[key].astext, Integer)), 0)
                            return int((await session.execute(select(expr).where(*filters))).scalar() or 0)
                        except Exception:
                            rows = (await session.execute(select(WorkerReportReceipt.response).where(*filters))).scalars().all()
                            total = 0
                            for r in rows:
                                try:
                                    total += int((r or {}).get(key) or 0)
                                except Exception:
                                    continue
                            return int(total)

                    normal_total = await _count_receipts("normal")
                    normal_ok_total = await _count_receipts("normal", only_ok=True)
                    normal_fail_total = await _count_receipts("normal", only_ok=False)
                    normal_15m = await _count_receipts("normal", since=window_start)
                    productos_total = await _sum_receipt_json_int("normal", "productos")
                    productos_15m = await _sum_receipt_json_int("normal", "productos", since=window_start)

                    amazon_total = await _count_receipts("amazon")
                    amazon_15m = await _count_receipts("amazon", since=window_start)
                    guardadas_15m = await _sum_receipt_json_int("amazon", "guardadas", since=window_start)
                    rentables_total_dev = await _sum_receipt_json_int("amazon", "rentables")
                    rentables_15m_dev = await _sum_receipt_json_int("amazon", "rentables", since=window_start)
                    rentables_24h_dev = await _sum_receipt_json_int("amazon", "rentables", since=window_start_24h)

                    # Override de métricas de actividad por dispositivo.
                    # Productos scrapeados: preferimos suma de "productos" reportados; fallback al nº de receipts.
                    productos_scrapeados_total = int(productos_total) if int(productos_total) > 0 else int(normal_total)
                    productos_scrapeados_ultimos_15m = int(productos_15m) if int(productos_15m) > 0 else int(normal_15m)

                    # Comparados = intentos amazon (receipts). Guardadas/rentables salen de response.
                    productos_comparados_total = int(amazon_total)
                    comparaciones_intentadas_ultimos_15m = int(amazon_15m)
                    comparaciones_guardadas_ultimos_15m = int(guardadas_15m)
                    productos_rentables_total = int(rentables_total_dev)
                    productos_rentables_ultimos_15m = int(rentables_15m_dev)
                    productos_rentables_ultimas_24h = int(rentables_24h_dev)
                    promedio_rentables_por_hora_24h = float(productos_rentables_ultimas_24h) / 24.0

                    velocidad_scraping = float(comparaciones_intentadas_ultimos_15m) / 15.0

                    # Tasas por dispositivo (best-effort)
                    if amazon_total > 0:
                        tasa_exito_comparacion = (float(productos_rentables_total) / float(amazon_total)) * 100.0
                    else:
                        tasa_exito_comparacion = 0.0

                    if normal_total > 0:
                        tasa_exito_scraping = (float(normal_ok_total) / float(normal_total)) * 100.0
                    else:
                        tasa_exito_scraping = 0.0

                    # En el panel, "eliminados" se usa como contador de fallos. Para device, usamos receipts fallidos.
                    productos_fallidos_total = int(normal_fail_total)

                    # Último acierto / promedio entre aciertos basado en receipts con rentables>0
                    try:
                        hit_filters = list(base_filters)
                        hit_filters.append(WorkerReportReceipt.kind == "amazon")
                        hit_filters.append(cast(WorkerReportReceipt.response["rentables"].astext, Integer) > 0)
                        last_hit = (await session.execute(select(func.max(WorkerReportReceipt.finished_at)).where(*hit_filters))).scalar()
                        if last_hit:
                            delta = datetime.utcnow() - (last_hit.replace(tzinfo=None) if getattr(last_hit, "tzinfo", None) else last_hit)
                            seconds = max(0, int(delta.total_seconds()))
                            if seconds < 60:
                                ultimo_acierto_hace_texto = f"hace {seconds}s"
                            elif seconds < 3600:
                                ultimo_acierto_hace_texto = f"hace {seconds // 60}m"
                            elif seconds < 86400:
                                ultimo_acierto_hace_texto = f"hace {seconds // 3600}h"
                            else:
                                ultimo_acierto_hace_texto = f"hace {seconds // 86400}d"

                        # Promedio entre aciertos (últimos 20 hits del device)
                        hits_rows = await session.execute(
                            select(WorkerReportReceipt.finished_at)
                            .where(*hit_filters)
                            .order_by(desc(WorkerReportReceipt.finished_at))
                            .limit(20)
                        )
                        fechas = [r[0] for r in hits_rows.all() if r and r[0]]
                        fechas = [(f.replace(tzinfo=None) if getattr(f, "tzinfo", None) else f) for f in fechas]
                        fechas.sort()
                        if len(fechas) >= 2:
                            diffs = []
                            for i in range(1, len(fechas)):
                                diffs.append((fechas[i] - fechas[i - 1]).total_seconds() / 60.0)
                            if diffs:
                                tiempo_promedio_entre_aciertos = float(sum(diffs) / len(diffs))
                    except Exception:
                        pass

                except Exception as e:
                    # No romper el endpoint si falla el cálculo por receipts.
                    device_error = f"device_metrics_error: {e}"
        except Exception as e:
            device_error = str(e)

    return {
        "status": "ok",
        "db_error": db_error,
        "device": device_info,
        "device_error": device_error,
        "urls_progress_error": urls_progress_error,
        "cpu_porcentaje": cpu_porcentaje,
        "cpu_cores": cpu_cores,
        "ram_porcentaje": ram_porcentaje,
        "ram_used_mb": ram_used_mb,
        "ram_total_mb": ram_total_mb,
        "productos_scrapeados_total": productos_scrapeados_total,
        "productos_scrapeados_ultimos_15m": productos_scrapeados_ultimos_15m,
        "productos_comparados_total": productos_comparados_total,
        "productos_aprobados_total": productos_aprobados_total,
        "productos_rentables_total": productos_rentables_total,
        "productos_rentables_ultimos_15m": productos_rentables_ultimos_15m,
        "productos_rentables_ultimas_24h": productos_rentables_ultimas_24h,
        "promedio_rentables_por_hora_24h": promedio_rentables_por_hora_24h,
        "velocidad_scraping": velocidad_scraping,
        "comparaciones_intentadas_ultimos_15m": comparaciones_intentadas_ultimos_15m,
        "comparaciones_guardadas_ultimos_15m": comparaciones_guardadas_ultimos_15m,
        "scrapers_generales_activos": scrapers_generales_activos,
        "scrapers_amazon_activos": scrapers_amazon_activos,
        "total_scrapers_activos": total_scrapers_activos,
        "tiempo_promedio_entre_aciertos": tiempo_promedio_entre_aciertos,
        "ultimo_acierto_hace_texto": ultimo_acierto_hace_texto,
        "tasa_exito_comparacion": tasa_exito_comparacion,
        "tasa_aprobacion": tasa_aprobacion,
        "tasa_exito_scraping": tasa_exito_scraping,
        "productos_fallidos_total": productos_fallidos_total,
        "productos_eliminados_total": productos_fallidos_total,
        "urls_progress": urls_progress,
        "timestamp": now.isoformat()
    }


@app.get("/monitor/scraping-live")
async def scraping_live(session: AsyncSession = Depends(get_async_session)):
    """URLs scrapeadas recientemente, agrupadas por proveedor. Sin auth."""
    from app.models import EstadoScraping
    from urllib.parse import urlparse

    # Obtener proveedores activos
    try:
        from app.links_manager import cargar_planes
        providers = list(cargar_planes().keys())
    except Exception:
        providers = []

    # Si no hay proveedores configurados, fallback a últimas 60 globales
    if not providers:
        stmt = select(EstadoScraping).order_by(desc(EstadoScraping.fecha)).limit(60)
        rows = (await session.execute(stmt)).scalars().all()
        by_domain: dict[str, list[dict]] = {}
        for r in rows:
            try:
                domain = urlparse(r.url).netloc.replace("www.", "")
            except Exception:
                domain = "unknown"
            by_domain.setdefault(domain, [])
            if len(by_domain[domain]) < 5:
                by_domain[domain].append({"url": r.url, "estado": r.estado, "fecha": r.fecha.isoformat() if r.fecha else None})
        return {"providers": [{"domain": d, "urls": urls} for d, urls in by_domain.items()]}

    # Para cada proveedor, traer las últimas 5 URLs
    result = []
    for prov in providers:
        stmt = (
            select(EstadoScraping)
            .where(EstadoScraping.url.ilike(f"%{prov}%"))
            .order_by(desc(EstadoScraping.fecha))
            .limit(5)
        )
        rows = (await session.execute(stmt)).scalars().all()
        result.append({
            "domain": prov,
            "urls": [{"url": r.url, "estado": r.estado, "fecha": r.fecha.isoformat() if r.fecha else None} for r in rows],
        })

    return {"providers": result}


@app.get("/monitor/url-progress-by-provider")
async def url_progress_by_provider(session: AsyncSession = Depends(get_async_session)):
    """Progreso de URLs procesadas por proveedor (completadas + fallidas vs total en CSV)."""
    from app.models import EstadoScraping
    from urllib.parse import urlparse

    # Totales por proveedor en scraping_state
    done_stmt = select(
        EstadoScraping.estado,
        func.count(EstadoScraping.id).label("cnt"),
        EstadoScraping.url,
    )
    all_rows = (await session.execute(
        select(EstadoScraping.url, EstadoScraping.estado)
    )).all()

    # Agrupar por dominio raíz
    counts: dict[str, dict] = {}
    for url, estado in all_rows:
        try:
            # Asegurar esquema para que urlparse funcione bien
            u = url if "://" in url else "https://" + url
            netloc = urlparse(u).netloc.replace("www.", "")
            # Filtrar dominios malformados (sin punto o con caracteres raros)
            if not netloc or ":" in netloc or not "." in netloc:
                continue
            parts = netloc.split(".")
            domain = ".".join(parts[-2:]) if len(parts) >= 2 else parts[0]
        except Exception:
            continue
        if domain not in counts:
            counts[domain] = {"done": 0, "failed": 0}
        if estado == "completado":
            counts[domain]["done"] += 1
        else:
            counts[domain]["failed"] += 1

    # Obtener total de URLs por proveedor desde planes
    try:
        planes = cargar_planes()
    except Exception:
        planes = {}

    result = []
    for prov, stats in sorted(counts.items(), key=lambda x: x[1]["done"] + x[1]["failed"], reverse=True):
        total_done = stats["done"] + stats["failed"]
        # Buscar total configurado en planes (si el dominio coincide)
        total_configured = 0
        for pname, pdata in planes.items():
            if prov in pname or pname in prov:
                urls_list = pdata.get("urls", []) if isinstance(pdata, dict) else []
                total_configured = max(total_configured, len(urls_list))
        result.append({
            "domain": prov,
            "done": stats["done"],
            "failed": stats["failed"],
            "total_processed": total_done,
            "total_configured": total_configured,
        })

    # Total global de URLs en CSV
    total_csv = _count_urls_csv(URLS_CSV_PATH)

    return {"providers": result, "total_csv": total_csv}


@app.get("/monitor/discovery-stats")
async def discovery_stats(session: AsyncSession = Depends(get_async_session)):
    """Productos vistos por usuarios (first_seen) y descubiertos hoy (fecha_scraping), por proveedor."""
    from app.models import UserProductView, ProductoScrapeado

    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)

    # Productos descubiertos hoy por proveedor (created_at = primera vez que se insertó)
    discovered_today_rows = (await session.execute(
        select(
            ProductoScrapeado.proveedor,
            func.count(ProductoScrapeado.id).label("cnt"),
        )
        .where(ProductoScrapeado.created_at >= today_start)
        .group_by(ProductoScrapeado.proveedor)
    )).all()
    discovered_today = {r.proveedor: r.cnt for r in discovered_today_rows}
    total_discovered_today = sum(discovered_today.values())

    # Total productos por proveedor
    total_rows = (await session.execute(
        select(
            ProductoScrapeado.proveedor,
            func.count(ProductoScrapeado.id).label("cnt"),
        ).group_by(ProductoScrapeado.proveedor)
    )).all()
    total_by_provider = {r.proveedor: r.cnt for r in total_rows}
    total_products = sum(total_by_provider.values())

    # Productos vistos por usuarios (first_seen) por proveedor
    viewed_rows = (await session.execute(
        select(
            UserProductView.proveedor,
            func.count(UserProductView.id).label("cnt"),
        ).group_by(UserProductView.proveedor)
    )).all()
    viewed_by_provider = {r.proveedor: r.cnt for r in viewed_rows}
    total_viewed = sum(viewed_by_provider.values())

    # Vistos hoy (first_seen hoy)
    viewed_today_rows = (await session.execute(
        select(
            UserProductView.proveedor,
            func.count(UserProductView.id).label("cnt"),
        )
        .where(UserProductView.first_seen >= today_start)
        .group_by(UserProductView.proveedor)
    )).all()
    viewed_today = {r.proveedor: r.cnt for r in viewed_today_rows}
    total_viewed_today = sum(viewed_today.values())

    providers_set = set(list(total_by_provider.keys()) + list(viewed_by_provider.keys()))
    by_provider = []
    for prov in sorted(providers_set, key=lambda x: total_by_provider.get(x, 0), reverse=True):
        total = total_by_provider.get(prov, 0)
        viewed = viewed_by_provider.get(prov, 0)
        disc_today = discovered_today.get(prov, 0)
        view_today = viewed_today.get(prov, 0)
        by_provider.append({
            "proveedor": prov,
            "total": total,
            "viewed": viewed,
            "discovered_today": disc_today,
            "viewed_today": view_today,
        })

    return {
        "total_products": total_products,
        "total_viewed": total_viewed,
        "total_discovered_today": total_discovered_today,
        "total_viewed_today": total_viewed_today,
        "by_provider": by_provider,
    }


@app.get("/monitor/daily-plan")
async def get_daily_plan(
    force: bool = Query(default=False),
    target_days: float = Query(default=3.0, ge=0.5, le=30.0, description="Días de colchón objetivo"),
    session: AsyncSession = Depends(get_async_session),
):
    """Plan diario de scraping: cuántos productos ha de producir cada proveedor.

    Calcula para cada proveedor:
      stock_actual       comparaciones rentables disponibles ahora
      target_stock       cuántas queremos tener (consume_diario × target_days)
      deficit            cuántas faltan para llegar al objetivo
      products_needed    equivalente en productos rentables
      scrape_quota       URLs que hay que scrappear hoy (products_needed / hit_rate)
      worker_weight      fracción de workers a dedicar (0-1, suma 1 entre todos)
      coverage           cobertura actual (1.0 = perfecto, <1 = déficit)
      urgency            urgencia (0=cubierto, 1=crítico vacío)
      is_active          True si usuarios están mirando este proveedor

    Proveedores que nadie mira reciben worker_weight mínimo (2%) para mantenimiento.
    Se recalcula automáticamente cada día a las 03:00 UTC.
    """
    from app.daily_scraping_plan import compute_daily_plan
    return await compute_daily_plan(session, force=force, target_stock_days=target_days)


@app.get("/monitor/scraping-demand")
async def scraping_demand(
    force: bool = Query(default=False),
    session: AsyncSession = Depends(get_async_session),
):
    """Algoritmo de demanda: score de prioridad de scraping por proveedor.

    Combina consumo de usuarios, stock de rentables disponibles, tasa de aciertos
    y velocidad de descubrimiento para calcular cuánto urge scrappear cada web.

    Campos por proveedor:
      score           0-100 urgencia de scrapping (mayor = más urgente)
      demand_state    "critica" | "baja" | "normal" | "abundante"
      dias_stock      días que dura el stock al ritmo de consumo actual
      stock_rentables comparaciones rentables sin consumir disponibles
      consumed_24h    vistas de productos en últimas 24h
      daily_consume_rate  media diaria de productos consumidos
      hit_rate_pct    % de scraped que acaban siendo rentables
      urgency_score   componente de urgencia (0-100)
      value_score     componente de valor/rentabilidad (0-100)
      activity_score  componente de actividad de usuarios (0-100)
      weight          fracción sugerida de workers a asignar
    """
    from app.demand_algorithm import compute_demand
    return await compute_demand(session, force=force)


@app.get("/monitor/url-coverage")
async def monitor_url_coverage(session: AsyncSession = Depends(get_async_session)):
    """¿Cuántas URLs faltan hoy para cubrir la demanda? (con proyección al ritmo actual).

    Campos clave (global y por proveedor):
      urls_objetivo, urls_hechas_hoy, proyeccion_fin_dia, urls_faltantes,
      cobertura_pct, estado (ok|riesgo|deficit). `notificar=True` si no se cubrirá.
    """
    from app.demand_coverage import compute_url_coverage
    return await compute_url_coverage(session)


@app.get("/monitor/worker-allocation")
async def monitor_worker_allocation(session: AsyncSession = Depends(get_async_session)):
    """Recomienda cuántos scrapers normales y comparadores Amazon ejecutar.

    Regula según la presión de scraping (déficit de cobertura), el backlog de
    comparación y la capacidad de los workers activos.
    """
    from app.demand_coverage import recommend_worker_allocation
    return await recommend_worker_allocation(session)


@app.get("/monitor/ultimas-metricas")
async def obtener_ultimas_metricas(
    limite: int = Query(default=10, le=100),
    session: AsyncSession = Depends(get_async_session)
):
    """Obtiene las últimas N métricas guardadas"""
    stmt = select(MetricasMonitorizacion).order_by(
        desc(MetricasMonitorizacion.timestamp)
    ).limit(limite)
    result = await session.execute(stmt)
    metricas = result.scalars().all()
    
    return {
        "total": len(metricas),
        "metricas": [
            {
                "timestamp": m.timestamp.isoformat(),
                "productos_scrapeados_total": m.productos_scrapeados_total,
                "productos_scrapeados_ultimos_15m": m.productos_scrapeados_ultimos_15m,
                "productos_comparados_total": m.productos_comparados_total,
                "velocidad_scraping": m.velocidad_scraping,
                "scrapers_generales_activos": m.scrapers_generales_activos,
                "scrapers_amazon_activos": m.scrapers_amazon_activos,
                "total_scrapers_activos": m.total_scrapers_activos,
                "cpu_porcentaje": m.cpu_porcentaje,
                "ram_porcentaje": m.ram_porcentaje,
                "ram_usada_mb": m.ram_usada_mb,
                "disco_porcentaje": m.disco_porcentaje,
                "procesos_chrome": m.procesos_chrome,
                "procesos_playwright": m.procesos_playwright
            }
            for m in metricas
        ]
    }


@app.get("/monitor/estadisticas-periodo")
async def obtener_estadisticas_periodo(
    horas: int = Query(default=24, le=168),  # máximo 1 semana
    session: AsyncSession = Depends(get_async_session)
):
    """Obtiene estadísticas del periodo especificado"""
    tiempo_inicio = datetime.utcnow() - timedelta(hours=horas)
    
    stmt = select(MetricasMonitorizacion).where(
        MetricasMonitorizacion.timestamp >= tiempo_inicio
    ).order_by(MetricasMonitorizacion.timestamp)
    
    result = await session.execute(stmt)
    metricas = result.scalars().all()
    
    if not metricas:
        return {
            "mensaje": "No hay métricas para el periodo especificado",
            "periodo_horas": horas
        }
    
    # Calcular estadísticas
    cpu_promedio = sum(m.cpu_porcentaje for m in metricas) / len(metricas)
    ram_promedio = sum(m.ram_porcentaje for m in metricas) / len(metricas)
    max_scrapers = max(m.total_scrapers_activos for m in metricas)
    velocidad_promedio = sum(m.velocidad_scraping for m in metricas) / len(metricas)
    
    return {
        "periodo_horas": horas,
        "total_registros": len(metricas),
        "estadisticas": {
            "cpu_promedio": round(cpu_promedio, 2),
            "ram_promedio": round(ram_promedio, 2),
            "max_scrapers_simultaneos": max_scrapers,
            "velocidad_scraping_promedio": round(velocidad_promedio, 2),
            "productos_procesados_total": metricas[-1].productos_scrapeados_total - metricas[0].productos_scrapeados_total
        },
        "periodo": {
            "inicio": metricas[0].timestamp.isoformat(),
            "fin": metricas[-1].timestamp.isoformat()
        }
    }


@app.post("/monitor/forzar-captura")
async def forzar_captura_metricas():
    """Fuerza una captura inmediata de métricas (sin esperar 15 minutos)"""
    raise HTTPException(
        status_code=501,
        detail="Captura forzada no disponible (monitor_sistema no está incluido en este proyecto)"
    )


@app.get("/productos-rentables")
async def obtener_productos_rentables(
    limite: int = Query(default=2, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_async_session)
):
    """
    Obtiene productos comparados que tienen rentabilidad calculada.
    Usa ProductoComparado + ProductoScrapeado para datos completos.
    """
    from sqlalchemy.orm import joinedload
    
    # Buscar ProductoComparado con rentabilidad positiva (rentabilidad_fba > 0)
    stmt = (
        select(ProductoComparado)
        .join(ProductoScrapeado, ProductoComparado.id_scrapeado == ProductoScrapeado.id)
        .where(ProductoComparado.rentabilidad_fba > 0)
        .order_by(ProductoComparado.fecha_comparacion.desc())
        .limit(limite)
        .offset(offset)
    )
    
    result = await session.execute(stmt)
    productos_comparados = result.scalars().all()
    
    # Construir respuesta con datos del comparado + scrapeado
    productos = []
    for prod_comp in productos_comparados:
        # Obtener datos del producto scrapeado
        stmt_scrap = select(ProductoScrapeado).where(
            ProductoScrapeado.id == prod_comp.id_scrapeado
        )
        result_scrap = await session.execute(stmt_scrap)
        prod_scrap = result_scrap.scalar_one_or_none()
        
        if prod_scrap:
            # Calcular beneficio FBM (asumiendo costo envío ~5€ si no existe)
            costo_envio_estimado = 5.0
            beneficio_fbm = prod_comp.precio_amazon - prod_scrap.precio_proveedor - costo_envio_estimado
            margen_fbm = (beneficio_fbm / prod_comp.precio_amazon * 100) if prod_comp.precio_amazon > 0 else 0
            
            productos.append({
                "id": prod_comp.id,
                "producto_id": prod_scrap.id,
                "nombre": prod_scrap.nombre,
                "imagen": prod_scrap.imagen_url,
                "url_proveedor": prod_scrap.url_proveedor,
                "precio_proveedor": float(prod_scrap.precio_proveedor),
                "precio_amazon": float(prod_comp.precio_amazon),
                "asin": prod_comp.asin,
                "url_amazon": prod_comp.url_amazon,
                "rentabilidad_fba": float(prod_comp.rentabilidad_fba),  # % o valor absoluto según tu sistema
                "rentabilidad_drops": float(prod_comp.rentabilidad_drops) if prod_comp.rentabilidad_drops else 0,
                "estimacion_ventas": prod_comp.estimacion_ventas or 0,
                "margen_fbm": round(margen_fbm, 2),
                "beneficio_fbm": round(beneficio_fbm, 2),
                "costo_envio_estimado": costo_envio_estimado,
                "proveedor": prod_scrap.proveedor
            })
    
    return {
        "total": len(productos),
        "productos": productos
    }


@app.post("/productos-rentables/rechazar/{producto_id}")
async def rechazar_producto(
    producto_id: str,
    session: AsyncSession = Depends(get_async_session),
    user: User | None = Depends(fastapi_users.current_user(optional=True, active=True)),
):
    """
    Comportamiento según rol:
    - Admin: elimina la comparación definitivamente (comportamiento previo).
    - Usuario normal: registra que lo ignoró (no se le vuelve a mostrar).
      Si 5 usuarios distintos lo ignoran, la pareja se banea y la comparación se elimina.
    - Flujo antiguo (ProductoComparado): marca como rechazado.
    """
    from sqlalchemy import delete as sql_delete

    is_admin = user is not None and (
        getattr(user, "is_superuser", False)
        or (getattr(user, "role", "") or "").lower() == "admin"
    )

    # 1) Intentar como ComparacionAmazon (id numérico)
    try:
        comp_id_int = int(producto_id)
    except ValueError:
        comp_id_int = None

    if comp_id_int is not None:
        stmt_comp = select(ComparacionAmazon).where(ComparacionAmazon.id == comp_id_int)
        result_comp = await session.execute(stmt_comp)
        comp = result_comp.scalar_one_or_none()

        if comp:
            if is_admin:
                # Admin: eliminar de verdad
                try:
                    async with session.begin_nested():
                        session.add(ComparacionEvento(
                            tipo='eliminada_manual',
                            producto_id=comp.producto_id,
                            comparacion_id=comp.id,
                            amazon_url=normalize_amazon_url(comp.url) or comp.url,
                            amazon_nombre=comp.nombre,
                            razon='rechazar_ui_admin'
                        ))
                except Exception:
                    pass

                for tbl in [BsrSnapshot, BsrCalibrationData, ComparacionPriceCheck, ComparacionPriceHistory]:
                    await session.execute(sql_delete(tbl).where(tbl.comparacion_id == comp_id_int))
                await session.execute(sql_delete(ComparacionFBA).where(ComparacionFBA.comparacion_id == comp_id_int))
                await session.execute(sql_delete(ComparacionFBM).where(ComparacionFBM.comparacion_id == comp_id_int))
                await session.delete(comp)
                await session.commit()
                ks_log(
                    "eliminados_productos",
                    "Comparación eliminada por admin",
                    comparacion_id=comp_id_int,
                    producto_id=comp.producto_id,
                    amazon_url=comp.url,
                    nombre=comp.nombre,
                )
                return {"mensaje": "Comparación eliminada", "comparacion_id": comp_id_int}

            else:
                # Usuario normal: ignorar para él y votar por el baneo de la pareja
                if user is None:
                    raise HTTPException(status_code=401, detail="Autenticación requerida")

                # Registrar ignorado (idempotente por UniqueConstraint)
                try:
                    async with session.begin_nested():
                        session.add(ProductoIgnoradoUsuario(
                            user_id=user.id,
                            comparacion_id=comp_id_int,
                        ))
                except Exception:
                    pass  # Ya ignorado antes; no es error

                # Votar por baneo de la pareja
                amazon_url_norm = normalize_amazon_url(comp.url) or comp.url
                stmt_ban = select(ParejaProductoBaneada).where(
                    ParejaProductoBaneada.producto_id == comp.producto_id,
                    ParejaProductoBaneada.amazon_url == amazon_url_norm,
                )
                res_ban = await session.execute(stmt_ban)
                pareja = res_ban.scalar_one_or_none()

                # Contar cuántos usuarios distintos han ignorado esta comparación
                stmt_votos = select(func.count(ProductoIgnoradoUsuario.id)).where(
                    ProductoIgnoradoUsuario.comparacion_id == comp_id_int
                )
                res_votos = await session.execute(stmt_votos)
                votos = res_votos.scalar() or 0

                if pareja is None:
                    pareja = ParejaProductoBaneada(
                        producto_id=comp.producto_id,
                        amazon_url=amazon_url_norm,
                        votos=votos,
                    )
                    session.add(pareja)
                else:
                    pareja.votos = votos

                await session.flush()

                VOTOS_PARA_BANEO = 5
                if votos >= VOTOS_PARA_BANEO:
                    # Eliminar la comparación definitivamente
                    try:
                        async with session.begin_nested():
                            session.add(ComparacionEvento(
                                tipo='eliminada_por_votos',
                                producto_id=comp.producto_id,
                                comparacion_id=comp.id,
                                amazon_url=amazon_url_norm,
                                amazon_nombre=comp.nombre,
                                razon=f'baneo_pareja_{votos}_votos'
                            ))
                    except Exception:
                        pass

                    for tbl in [BsrSnapshot, BsrCalibrationData, ComparacionPriceCheck, ComparacionPriceHistory]:
                        await session.execute(sql_delete(tbl).where(tbl.comparacion_id == comp_id_int))
                    await session.execute(sql_delete(ComparacionFBA).where(ComparacionFBA.comparacion_id == comp_id_int))
                    await session.execute(sql_delete(ComparacionFBM).where(ComparacionFBM.comparacion_id == comp_id_int))
                    await session.delete(comp)
                    await session.commit()
                    ks_log(
                        "eliminados_productos",
                        f"Comparación eliminada por baneo de pareja ({votos} votos)",
                        comparacion_id=comp_id_int,
                        producto_id=comp.producto_id,
                        amazon_url=comp.url,
                        nombre=comp.nombre,
                    )
                    return {"mensaje": "Producto ignorado y pareja baneada", "baneado": True}

                await session.commit()
                return {"mensaje": "Producto ignorado", "baneado": False, "votos": votos}

    # 2) Flujo antiguo (ProductoComparado)
    stmt = select(ProductoComparado).where(ProductoComparado.id == producto_id)
    result = await session.execute(stmt)
    producto = result.scalar_one_or_none()

    if not producto:
        raise HTTPException(status_code=404, detail="Producto/Comparación no encontrado")

    producto.rentabilidad_fba = -1  # Marcar como rechazado
    await session.commit()
    return {"mensaje": "Producto rechazado", "producto_id": producto_id}


@app.post("/productos-rentables/agregar/{producto_id}/{metodo}")
async def agregar_producto(
    producto_id: str,
    metodo: str,  # "fba" o "dropshipping" (equivalente a FBM)
    precio_tienda: float = Query(...),
    precio_subida: float | None = Query(default=None),
    precio_min: float | None = Query(default=None),
    precio_max: float | None = Query(default=None),
    marketplaces: str | None = Query(default=None),  # JSON array: '["amazon.es","amazon.de"]'
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True))
):
    """
    Agrega un producto a aprobados. Crea registro en ProductoAprobado.
    """
    import json as _json
    metodo_norm = (metodo or "").strip().lower()
    if metodo_norm not in {"fba", "dropshipping"}:
        raise HTTPException(status_code=400, detail="Método inválido (usa 'fba' o 'dropshipping')")

    # Parsear lista de marketplaces
    _mkt_list: list[str] | None = None
    _VALID_MKTS = {"amazon.es", "amazon.de", "amazon.fr", "amazon.it", "amazon.co.uk"}
    if marketplaces:
        try:
            parsed = _json.loads(marketplaces)
            if isinstance(parsed, list):
                _mkt_list = [m for m in parsed if m in _VALID_MKTS]
        except Exception:
            pass
    if not _mkt_list:
        _mkt_list = None

    lista_model = ComparacionFBA if metodo_norm == "fba" else ComparacionFBM

    # Compatibilidad:
    # - Si `producto_id` es un int de ComparacionAmazon.id (flujo actual UI), creamos/reutilizamos
    #   un ProductoComparado puente y aprobamos sobre productos_aprobados.
    # - Si es un uuid (flujo antiguo), aprobamos directamente ProductoComparado.

    prod_comparado: ProductoComparado | None = None

    # 1) Intentar como ComparacionAmazon
    try:
        comp_id_int = int(producto_id)
    except ValueError:
        comp_id_int = None

    if comp_id_int is not None:
        stmt_comp = select(ComparacionAmazon).where(ComparacionAmazon.id == comp_id_int)
        result_comp = await session.execute(stmt_comp)
        comp = result_comp.scalar_one_or_none()

        if not comp:
            raise HTTPException(status_code=404, detail="Comparación no encontrada")

        # Normalizar URL + extraer ASIN (si existe)
        try:
            url_amazon = normalize_amazon_url(comp.url) or comp.url
            asin = extract_asin(url_amazon) or ""
        except Exception:
            url_amazon = comp.url
            asin = ""

        # Reutilizar ProductoComparado si ya existe uno equivalente (evita duplicados al aprobar)
        stmt_exist = (
            select(ProductoComparado)
            .where(
                ProductoComparado.id_scrapeado == comp.producto_id,
                ProductoComparado.url_amazon == url_amazon,
            )
            .order_by(ProductoComparado.fecha_comparacion.desc())
            .limit(1)
        )
        result_exist = await session.execute(stmt_exist)
        prod_comparado = result_exist.scalar_one_or_none()

        if not prod_comparado:
            prod_comparado = ProductoComparado(
                id=str(uuid.uuid4()),
                id_scrapeado=comp.producto_id,
                url_amazon=url_amazon,
                asin=asin,
                precio_amazon=float(comp.precio or 0.0),
                # En este proyecto, los campos de ProductoComparado se usan como “rentabilidad”
                # pero aquí guardamos algo útil y compatible.
                rentabilidad_fba=float(comp.margen_fba or 0.0),
                rentabilidad_drops=float(comp.margen_fbm or 0.0),
                estimacion_ventas=0,
                fecha_comparacion=comp.fecha_creacion or datetime.utcnow(),
            )
            session.add(prod_comparado)
            await session.flush()

    # 2) Flujo antiguo: ProductoComparado por UUID
    if prod_comparado is None:
        stmt = select(ProductoComparado).where(ProductoComparado.id == producto_id)
        result = await session.execute(stmt)
        prod_comparado = result.scalar_one_or_none()

        if not prod_comparado:
            raise HTTPException(status_code=404, detail="Producto/Comparación no encontrado")

    # Evitar duplicados: si ya está aprobado, devolvemos OK idempotente
    stmt_apr = select(ProductoAprobado).where(ProductoAprobado.id_comparado == prod_comparado.id)
    result_apr = await session.execute(stmt_apr)
    existente = result_apr.scalar_one_or_none()

    if existente:
        # Si venimos del flujo actual (ComparacionAmazon.id), asegurar que quede movida a la lista
        if comp_id_int is not None:
            stmt_list = select(lista_model).where(lista_model.comparacion_id == comp_id_int, lista_model.user_id == user.id)
            res_list = await session.execute(stmt_list)
            existe_lista = res_list.scalar_one_or_none()
            if not existe_lista:
                session.add(lista_model(
                    user_id=user.id,
                    comparacion_id=comp_id_int,
                    aprobado_id=existente.id,
                    precio_subida=precio_subida,
                    precio_min=precio_min,
                    precio_max=precio_max,
                    marketplaces=_mkt_list,
                ))
                await session.commit()
            else:
                if precio_subida is not None:
                    existe_lista.precio_subida = precio_subida
                if precio_min is not None:
                    existe_lista.precio_min = precio_min
                if precio_max is not None:
                    existe_lista.precio_max = precio_max
                if _mkt_list is not None:
                    existe_lista.marketplaces = _mkt_list
                await session.commit()

        return {
            "mensaje": "Producto ya estaba aprobado",
            "producto_id": producto_id,
            "id_aprobado": existente.id,
        }

    nuevo_aprobado = ProductoAprobado(
        id=str(uuid.uuid4()),
        id_comparado=prod_comparado.id,
        metodo_venta=metodo_norm.upper(),
        precio_tienda=float(precio_tienda),
        stock=0 if metodo_norm == "dropshipping" else 10,
        estado="activo",
    )

    session.add(nuevo_aprobado)

    # Si venimos del flujo actual (ComparacionAmazon.id), marcar como movido a su lista.
    if comp_id_int is not None:
        stmt_list = select(lista_model).where(lista_model.comparacion_id == comp_id_int, lista_model.user_id == user.id)
        res_list = await session.execute(stmt_list)
        existe_lista = res_list.scalar_one_or_none()
        if not existe_lista:
            session.add(lista_model(
                user_id=user.id,
                comparacion_id=comp_id_int,
                aprobado_id=nuevo_aprobado.id,
                precio_subida=precio_subida,
                precio_min=precio_min,
                precio_max=precio_max,
                marketplaces=_mkt_list,
            ))

    await session.commit()

    ks_log(
        "productos_fba" if metodo_norm == "fba" else "productos_fbm",
        "Producto movido a lista",
        producto_id=producto_id,
        metodo=metodo_norm,
        comparacion_id=comp_id_int,
        precio_tienda=float(precio_tienda),
        url_amazon=getattr(prod_comparado, "url_amazon", None),
        producto_scrapeado_id=getattr(prod_comparado, "id_scrapeado", None),
    )

    return {
        "mensaje": f"Producto agregado como {metodo_norm}",
        "producto_id": producto_id,
        "id_aprobado": nuevo_aprobado.id,
        "id_comparado": prod_comparado.id,
    }


# ========== ENDPOINT DE COMPARACIONES AMAZON RENTABLES (TIEMPO REAL) ==========

@app.get("/comparaciones-rentables")
async def obtener_comparaciones_rentables(
    limite: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    solo_rentables: bool = Query(default=True),
    proveedor: str | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
    user: User | None = Depends(fastapi_users.current_user(optional=True, active=True)),
):
    """
    Obtiene productos de ComparacionAmazon. Por defecto muestra todos (rentables y no rentables).
    Usa solo_rentables=true para filtrar solo los rentables.
    Usa proveedor=carrefour.es para filtrar por proveedor.
    """
    # Excluir las que ya han sido movidas a listas FBA/FBM
    subq_fba = select(ComparacionFBA.comparacion_id)
    subq_fbm = select(ComparacionFBM.comparacion_id)

    _base_where = [
        ~ComparacionAmazon.id.in_(subq_fba),
        ~ComparacionAmazon.id.in_(subq_fbm),
    ]
    if solo_rentables:
        _base_where.append(ComparacionAmazon.rentable != 'no')
    if proveedor:
        subq_prov = select(ProductoScrapeado.id).where(ProductoScrapeado.proveedor == proveedor)
        _base_where.append(ComparacionAmazon.producto_id.in_(subq_prov))

    # Excluir las que el usuario ha ignorado individualmente
    if user is not None:
        subq_ignorados = select(ProductoIgnoradoUsuario.comparacion_id).where(
            ProductoIgnoradoUsuario.user_id == user.id
        )
        _base_where.append(~ComparacionAmazon.id.in_(subq_ignorados))

    stmt_count = (
        select(func.count(ComparacionAmazon.id))
        .where(*_base_where)
    )
    result_count = await session.execute(stmt_count)
    total = result_count.scalar() or 0

    stmt = (
        select(ComparacionAmazon)
        .where(*_base_where)
        .order_by(ComparacionAmazon.fecha_creacion.desc())
        .limit(limite)
        .offset(offset)
    )
    
    result = await session.execute(stmt)
    comparaciones = result.scalars().all()
    
    productos = []
    for comp in comparaciones:
        # Obtener datos del producto scrapeado base
        stmt_base = select(ProductoScrapeado).where(ProductoScrapeado.id == comp.producto_id)
        result_base = await session.execute(stmt_base)
        prod_base = result_base.scalar_one_or_none()
        
        row_data = _build_comp_row(comp, prod_base)
        
        # --- Lógica de Competencia ---
        from app.amazon_url_utils import extract_asin
        asin_actual = extract_asin(comp.url)
        competencia_lista = []
        
        if asin_actual:
            # Buscar otras comparaciones con el mismo ASIN
            # Idealmente usando LIKE '%ASIN%' en la URL de amazon
            stmt_comp = (
                select(ComparacionAmazon, ProductoScrapeado)
                .join(ProductoScrapeado, ProductoScrapeado.id == ComparacionAmazon.producto_id)
                .where(
                    ComparacionAmazon.id != comp.id,
                    ComparacionAmazon.producto_id != comp.producto_id,
                    ComparacionAmazon.url.ilike(f"%{asin_actual}%")
                )
            )
            res_comp = await session.execute(stmt_comp)
            otras_comps = res_comp.all()
            
            for otra_comp, otro_prod_base in otras_comps:
                competencia_lista.append(_build_comp_row(otra_comp, otro_prod_base))
        
        # Ordenar competencia por precio_proveedor de menor a mayor
        competencia_lista.sort(key=lambda x: x["precio_proveedor"])
        
        row_data["competencia"] = competencia_lista
        if competencia_lista:
            row_data["mejor_precio_competencia"] = competencia_lista[0]["precio_proveedor"]
        else:
            row_data["mejor_precio_competencia"] = None

        # Precios y disponibilidad por mercado desde price-check
        pc_info = await _get_price_check_info(session, comp.id)
        if pc_info:
            row_data["amazon_available"] = pc_info["amazon_available"]
            row_data["proveedor_available"] = pc_info["proveedor_available"]
            row_data["ultima_actualizacion_precios"] = pc_info["last_checked_at"]
            row_data["precios_mercados"] = pc_info["precios_mercados"]
            row_data["disponibilidad_mercados"] = pc_info["disponibilidad_mercados"]

        # BSR + estimación de ventas (ligero: solo lee price check ya guardado)
        bsr_info = await _get_bsr_info(session, comp.id)
        row_data["bsr"] = bsr_info["bsr"] if bsr_info else None
        row_data["bsr_categoria"] = bsr_info["bsr_categoria"] if bsr_info else None
        row_data["peso_g"]   = bsr_info["peso_g"]   if bsr_info else None
        row_data["largo_cm"] = bsr_info["largo_cm"] if bsr_info else None
        row_data["ancho_cm"] = bsr_info["ancho_cm"] if bsr_info else None
        row_data["alto_cm"]  = bsr_info["alto_cm"]  if bsr_info else None
        if bsr_info and (bsr_info["peso_g"] or bsr_info["largo_cm"]):
            row_data["fba_fee"] = calcular_fba_fee(
                peso_g=bsr_info["peso_g"],
                largo_cm=bsr_info["largo_cm"],
                ancho_cm=bsr_info["ancho_cm"],
                alto_cm=bsr_info["alto_cm"],
            )
        row_data["ventas_estimacion"] = await estimar_ventas(
            session,
            comparacion_id=comp.id,
            bsr=bsr_info["bsr"],
            bsr_categoria=bsr_info["bsr_categoria"],
            badge_compras=bsr_info["badge_compras"],
            num_reseñas=bsr_info["num_reseñas"],
            mercado=get_amazon_domain(comp.url),
            is_best_seller=bsr_info["is_best_seller"],
            num_variaciones=bsr_info.get("num_variaciones"),
        ) if bsr_info else None

        productos.append(row_data)
    
    return {
        "total": total,
        "limite": limite,
        "offset": offset,
        "productos": productos
    }


@app.get("/comparaciones/{comparacion_id}")
async def obtener_comparacion_por_id(
    comparacion_id: int,
    session: AsyncSession = Depends(get_async_session),
):
    """Obtiene una comparación concreta (ComparacionAmazon) por id."""

    stmt = select(ComparacionAmazon).where(ComparacionAmazon.id == comparacion_id)
    res = await session.execute(stmt)
    comp = res.scalar_one_or_none()
    if not comp:
        raise HTTPException(status_code=404, detail="Comparación no encontrada")

    stmt_base = select(ProductoScrapeado).where(ProductoScrapeado.id == comp.producto_id)
    res_base = await session.execute(stmt_base)
    prod_base = res_base.scalar_one_or_none()

    payload = _build_comp_row(comp, prod_base)
    pc_info = await _get_price_check_info(session, comparacion_id)
    payload["ultima_actualizacion_precios"] = pc_info["last_checked_at"] if pc_info else None
    payload["amazon_available"] = pc_info["amazon_available"] if pc_info else True
    payload["proveedor_available"] = pc_info["proveedor_available"] if pc_info else True
    payload["precios_mercados"] = pc_info["precios_mercados"] if pc_info else {}
    payload["disponibilidad_mercados"] = pc_info["disponibilidad_mercados"] if pc_info else {}
    payload["historial_precios"] = await _get_price_history(session, comparacion_id)

    # BSR + estimación de ventas
    bsr_info = await _get_bsr_info(session, comparacion_id)
    payload["bsr"] = bsr_info["bsr"] if bsr_info else None
    payload["bsr_categoria"] = bsr_info["bsr_categoria"] if bsr_info else None
    payload["peso_g"]   = bsr_info["peso_g"]   if bsr_info else None
    payload["largo_cm"] = bsr_info["largo_cm"] if bsr_info else None
    payload["ancho_cm"] = bsr_info["ancho_cm"] if bsr_info else None
    payload["alto_cm"]  = bsr_info["alto_cm"]  if bsr_info else None
    if bsr_info and (bsr_info["peso_g"] or bsr_info["largo_cm"]):
        payload["fba_fee"] = calcular_fba_fee(
            peso_g=bsr_info["peso_g"],
            largo_cm=bsr_info["largo_cm"],
            ancho_cm=bsr_info["ancho_cm"],
            alto_cm=bsr_info["alto_cm"],
        )
    payload["bsr_historial"] = await _get_bsr_snapshots(session, comparacion_id)
    mercado = get_amazon_domain(comp.url)
    # Solo estimar si el producto ha sido verificado alguna vez
    if bsr_info:
        payload["ventas_estimacion"] = await estimar_ventas(
            session,
            comparacion_id=comparacion_id,
            bsr=bsr_info["bsr"],
            bsr_categoria=bsr_info["bsr_categoria"],
            badge_compras=bsr_info["badge_compras"],
            num_reseñas=bsr_info["num_reseñas"],
            mercado=mercado,
            is_best_seller=bsr_info["is_best_seller"],
            num_variaciones=bsr_info.get("num_variaciones"),
        )
    else:
        payload["ventas_estimacion"] = None

    return payload


from datetime import timedelta

@app.post("/comparaciones/{comparacion_id}/comprobar-precios")
async def comprobar_precios_comparacion(
    comparacion_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User | None = Depends(fastapi_users.current_user(optional=True, active=True)),
):
    """Scrapea el precio actual (Amazon + proveedor) y actualiza BD si cambia."""

    is_admin = user is not None and (user.is_superuser or (getattr(user, "role", "") or "").lower() == "admin")

    # ------------------ REGLA: MAXIMO 1 VEZ AL DIA (salvo admins) ------------------
    stmt_check = select(ComparacionPriceCheck).where(ComparacionPriceCheck.comparacion_id == comparacion_id)
    res_check = await session.execute(stmt_check)
    price_check = res_check.scalar_one_or_none()

    now = datetime.utcnow()
    if not is_admin and price_check and price_check.last_checked_at:
        diff = now - price_check.last_checked_at
        if diff < timedelta(hours=24):
            raise HTTPException(status_code=429, detail="solo se puede analizar este producto una vez al dia")
    # ---------------------------------------------------------------------------------

    stmt = select(ComparacionAmazon).where(ComparacionAmazon.id == comparacion_id)
    res = await session.execute(stmt)
    comp = res.scalar_one_or_none()
    if not comp:
        raise HTTPException(status_code=404, detail="Comparación no encontrada")

    stmt_base = select(ProductoScrapeado).where(ProductoScrapeado.id == comp.producto_id)
    res_base = await session.execute(stmt_base)
    prod_base = res_base.scalar_one_or_none()
    if not prod_base:
        raise HTTPException(status_code=404, detail="Producto base no encontrado")

    if not comp.url:
        raise HTTPException(status_code=400, detail="La comparación no tiene url_amazon")
    if not prod_base.url_proveedor:
        raise HTTPException(status_code=400, detail="El producto base no tiene url_proveedor")

    now = datetime.utcnow()

    # Extraer ASIN para construir URLs de otros mercados
    _asin_para_mercados = extract_asin(comp.url)
    _MERCADOS_EU = {
        "amazon.es":     f"https://www.amazon.es/dp/{_asin_para_mercados}"     if _asin_para_mercados else None,
        "amazon.de":     f"https://www.amazon.de/dp/{_asin_para_mercados}"     if _asin_para_mercados else None,
        "amazon.fr":     f"https://www.amazon.fr/dp/{_asin_para_mercados}"     if _asin_para_mercados else None,
        "amazon.it":     f"https://www.amazon.it/dp/{_asin_para_mercados}"     if _asin_para_mercados else None,
        "amazon.co.uk":  f"https://www.amazon.co.uk/dp/{_asin_para_mercados}"  if _asin_para_mercados else None,
        "amazon.nl":     f"https://www.amazon.nl/dp/{_asin_para_mercados}"     if _asin_para_mercados else None,
        "amazon.pl":     f"https://www.amazon.pl/dp/{_asin_para_mercados}"     if _asin_para_mercados else None,
        "amazon.se":     f"https://www.amazon.se/dp/{_asin_para_mercados}"     if _asin_para_mercados else None,
        "amazon.com.be": f"https://www.amazon.com.be/dp/{_asin_para_mercados}" if _asin_para_mercados else None,
        "amazon.com.tr": f"https://www.amazon.com.tr/dp/{_asin_para_mercados}" if _asin_para_mercados else None,
    }

    # Scrape en paralelo: amazon.es (principal) + proveedor + 4 mercados extra
    _tareas_mercados = {
        mk: asyncio.create_task(scrape_price_amazon(url))
        for mk, url in _MERCADOS_EU.items()
        if url is not None
    }
    res_proveedor_task = asyncio.create_task(scrape_price_provider(prod_base.url_proveedor))

    try:
        await asyncio.wait_for(
            asyncio.gather(*_tareas_mercados.values(), res_proveedor_task, return_exceptions=True),
            timeout=90.0
        )
    except asyncio.TimeoutError:
        pass

    # El mercado principal es el de la URL del producto, no siempre amazon.es
    _mercado_principal = get_amazon_domain(comp.url) or "amazon.es"
    if _mercado_principal not in _tareas_mercados:
        _mercado_principal = "amazon.es"
    _fallback = PriceResult(price=0.0, available=True, raw_text="timeout")

    def _task_result(task) -> PriceResult:
        if task.done() and not task.cancelled():
            try:
                return task.result()
            except Exception:
                pass
        return _fallback

    res_amazon: PriceResult = _task_result(_tareas_mercados[_mercado_principal])
    res_proveedor: PriceResult = _task_result(res_proveedor_task)

    # Precios reales por mercado (€, None si no disponible o sin precio)
    # disponibilidad_mercados usa None para timeout (desconocido), False para no disponible real
    precios_mercados: dict[str, float | None] = {}
    disponibilidad_mercados: dict[str, bool | None] = {}
    for mk, task in _tareas_mercados.items():
        r = _task_result(task)
        is_timeout = r.raw_text == "timeout"
        if is_timeout:
            disponibilidad_mercados[mk] = None
        elif r.price <= 0 and r.available:
            # Página cargó pero sin precio → fallo de parseo, no "no disponible"
            disponibilidad_mercados[mk] = None
        else:
            disponibilidad_mercados[mk] = bool(r.available)
        precios_mercados[mk] = float(r.price) if (not is_timeout) and r.available and r.price > 0 else None

    precio_amazon_web = res_amazon.price
    precio_proveedor_web = res_proveedor.price

    old_amazon = float(comp.precio or 0)
    old_supplier = float(prod_base.precio_proveedor or 0)

    changed_amazon = False
    changed_supplier = False

    # Solo actualizar precio si el producto está disponible y obtuvimos precio
    if not res_amazon.available:
        # Producto no disponible → guardar precio 0
        comp.precio = 0.0
        changed_amazon = True
    elif precio_amazon_web > 0 and abs(precio_amazon_web - old_amazon) >= 0.01:
        comp.precio = float(precio_amazon_web)
        changed_amazon = True

    # Actualizar nombre e imagen si el scrape trajo datos nuevos
    if res_amazon.nombre and res_amazon.nombre != (comp.nombre or ""):
        comp.nombre = res_amazon.nombre
    if res_amazon.imagen and res_amazon.imagen != (comp.imagen or ""):
        comp.imagen = res_amazon.imagen

    if not res_proveedor.available:
        prod_base.precio_proveedor = 0.0
        prod_base.fecha_scraping = now
        comp.precio_proveedor = 0.0
        changed_supplier = True
    elif precio_proveedor_web > 0 and abs(precio_proveedor_web - old_supplier) >= 0.01:
        prod_base.precio_proveedor = float(precio_proveedor_web)
        prod_base.fecha_scraping = now
        comp.precio_proveedor = float(precio_proveedor_web)
        changed_supplier = True

    # Recalcular rentabilidad siempre que tengamos ambos precios actualizados
    _precio_amazon_actual = float(comp.precio or 0)
    _precio_prov_actual = float(comp.precio_proveedor or prod_base.precio_proveedor or 0)
    if _precio_amazon_actual > 0 and _precio_prov_actual > 0:
        from app.rentabilidad_calculator import calcular_rentabilidad
        _rent = calcular_rentabilidad(
            precio_amazon=_precio_amazon_actual,
            precio_proveedor=_precio_prov_actual,
        )
        comp.rentable = _rent["rentable"]
        comp.beneficio_fbm = _rent["beneficio_fbm"]
        comp.margen_fbm = _rent["margen_fbm"]
        comp.beneficio_fba = _rent["beneficio_fba"]
        comp.margen_fba = _rent["margen_fba"]
        comp.razon_rechazo = _rent["razon_rechazo"]

    def _task_price(task) -> float | None:
        if task is None: return None
        r = _task_result(task)
        return float(r.price) if r.available and r.price > 0 else None

    def _task_avail(task) -> bool | None:
        if task is None: return None
        r = _task_result(task)
        if r.raw_text == "timeout": return None
        # Sin precio pero sin señal explícita de no-disponibilidad → desconocido (fallo de parseo)
        if r.price <= 0 and r.available:
            return None
        return bool(r.available)

    # Upsert de estado de comprobación
    stmt_pc = select(ComparacionPriceCheck).where(ComparacionPriceCheck.comparacion_id == comparacion_id)
    res_pc = await session.execute(stmt_pc)
    pc = res_pc.scalar_one_or_none()

    last_amazon_seller_old = pc.last_amazon_seller if pc else None

    _MK_COLS_PC = [
        ("amazon.de", "de"), ("amazon.fr", "fr"), ("amazon.it", "it"), ("amazon.co.uk", "uk"),
        ("amazon.nl", "nl"), ("amazon.pl", "pl"), ("amazon.se", "se"),
        ("amazon.com.be", "be"), ("amazon.com.tr", "tr"),
    ]
    if not pc:
        pc = ComparacionPriceCheck(
            comparacion_id=comparacion_id,
            last_checked_at=now,
            last_amazon_price=float(precio_amazon_web) if precio_amazon_web > 0 else None,
            last_supplier_price=float(precio_proveedor_web) if precio_proveedor_web > 0 else None,
            amazon_available=res_amazon.available,
            proveedor_available=res_proveedor.available,
            last_amazon_seller=res_amazon.seller,
            **{f"price_{col}": _task_price(_tareas_mercados.get(mk)) for mk, col in _MK_COLS_PC},
            **{f"available_{col}": _task_avail(_tareas_mercados.get(mk)) for mk, col in _MK_COLS_PC},
        )
        session.add(pc)
    else:
        pc.last_checked_at = now
        pc.last_amazon_price = float(precio_amazon_web) if precio_amazon_web > 0 else pc.last_amazon_price
        pc.last_supplier_price = float(precio_proveedor_web) if precio_proveedor_web > 0 else pc.last_supplier_price
        pc.amazon_available = res_amazon.available
        pc.proveedor_available = res_proveedor.available
        pc.last_amazon_seller = res_amazon.seller
        # Solo sobreescribir precios/disponibilidad de mercados si obtuvimos dato real (no timeout)
        for _mk, _col in [
            ("amazon.de",     "de"),
            ("amazon.fr",     "fr"),
            ("amazon.it",     "it"),
            ("amazon.co.uk",  "uk"),
            ("amazon.nl",     "nl"),
            ("amazon.pl",     "pl"),
            ("amazon.se",     "se"),
            ("amazon.com.be", "be"),
            ("amazon.com.tr", "tr"),
        ]:
            _p = _task_price(_tareas_mercados.get(_mk))
            _a = _task_avail(_tareas_mercados.get(_mk))
            if _p is not None or _a is not None:
                setattr(pc, f"price_{_col}", _p)
                setattr(pc, f"available_{_col}", _a)

    # ── Guardar BSR en price check ──
    if res_amazon.bsr:
        pc.bsr = res_amazon.bsr
        pc.bsr_categoria = res_amazon.bsr_categoria
        pc.badge_compras = res_amazon.badge_compras
        pc.num_reseñas = res_amazon.num_reseñas
    pc.is_best_seller = res_amazon.is_best_seller
    if res_amazon.num_variaciones is not None:
        pc.num_variaciones = res_amazon.num_variaciones

    # ── Guardar peso/dimensiones en price check (solo si se extrajeron) ──
    if res_amazon.peso_g is not None:
        pc.peso_g = res_amazon.peso_g
    if res_amazon.largo_cm is not None:
        pc.largo_cm = res_amazon.largo_cm
        pc.ancho_cm = res_amazon.ancho_cm
        pc.alto_cm  = res_amazon.alto_cm

    # ── Guardar snapshot BSR (máximo 1 por día por comparacion) ──
    asin_val = extract_asin(comp.url or "")
    if res_amazon.bsr and asin_val:
        hoy_inicio = now.replace(hour=0, minute=0, second=0, microsecond=0)
        stmt_snap_hoy = select(BsrSnapshot).where(
            BsrSnapshot.comparacion_id == comparacion_id,
            BsrSnapshot.checked_at >= hoy_inicio,
        )
        res_snap_hoy = await session.execute(stmt_snap_hoy)
        if not res_snap_hoy.first():
            snapshot = BsrSnapshot(
                comparacion_id=comparacion_id,
                asin=asin_val,
                bsr=res_amazon.bsr,
                bsr_categoria=res_amazon.bsr_categoria,
                badge_compras=res_amazon.badge_compras,
                num_reseñas=res_amazon.num_reseñas,
                precio=float(precio_amazon_web) if precio_amazon_web > 0 else None,
                checked_at=now,
            )
            session.add(snapshot)

    # ── Si hay badge → guardar calibración automática ──
    if res_amazon.badge_compras and res_amazon.bsr and asin_val:
        from app.sales_estimation import BUCKET_RANGES
        rango = BUCKET_RANGES.get(res_amazon.badge_compras, (res_amazon.badge_compras, res_amazon.badge_compras * 2))
        ventas_para_calibrar = round((rango[0] + rango[1]) / 2)

        # Deduplicar: no insertar si ya existe badge reciente (<7 días)
        hace_7d = now - timedelta(days=7)
        stmt_cal_existe = select(BsrCalibrationData).where(
            BsrCalibrationData.asin == asin_val,
            BsrCalibrationData.fuente == "badge_amazon",
            BsrCalibrationData.checked_at >= hace_7d,
        )
        res_cal_existe = await session.execute(stmt_cal_existe)
        if not res_cal_existe.first():
            cal = BsrCalibrationData(
                comparacion_id=comparacion_id,
                asin=asin_val,
                bsr_en_el_momento=res_amazon.bsr,
                categoria=res_amazon.bsr_categoria,
                mercado=get_amazon_domain(comp.url),
                ventas_reales_mes=ventas_para_calibrar,
                fuente="badge_amazon",
                checked_at=now,
            )
            session.add(cal)
            # Actualizar multiplicador de categoría si aplica
            if res_amazon.bsr_categoria:
                await actualizar_category_multiplier(session, res_amazon.bsr_categoria, get_amazon_domain(comp.url))

    # ── Guardar entrada en el historial ──
    history_entry = ComparacionPriceHistory(
        comparacion_id=comparacion_id,
        checked_at=now,
        amazon_price=float(precio_amazon_web) if precio_amazon_web > 0 else None,
        supplier_price=float(precio_proveedor_web) if precio_proveedor_web > 0 else None,
        amazon_available=res_amazon.available,
        proveedor_available=res_proveedor.available,
        **{
            f"price_{col}": _task_price(_tareas_mercados.get(mk))
            for mk, col in [
                ("amazon.de", "de"), ("amazon.fr", "fr"), ("amazon.it", "it"),
                ("amazon.co.uk", "uk"), ("amazon.nl", "nl"), ("amazon.pl", "pl"),
                ("amazon.se", "se"), ("amazon.com.be", "be"), ("amazon.com.tr", "tr"),
            ]
        },
        **{
            f"available_{col}": _task_avail(_tareas_mercados.get(mk))
            for mk, col in [
                ("amazon.de", "de"), ("amazon.fr", "fr"), ("amazon.it", "it"),
                ("amazon.co.uk", "uk"), ("amazon.nl", "nl"), ("amazon.pl", "pl"),
                ("amazon.se", "se"), ("amazon.com.be", "be"), ("amazon.com.tr", "tr"),
            ]
        },
    )
    session.add(history_entry)

    # ── Generar notificaciones por cada usuario que tenga el producto en FBA/FBM ──
    res_fba = await session.execute(select(ComparacionFBA).where(ComparacionFBA.comparacion_id == comparacion_id))
    fba_items = res_fba.scalars().all()
    
    res_fbm = await session.execute(select(ComparacionFBM).where(ComparacionFBM.comparacion_id == comparacion_id))
    fbm_items = res_fbm.scalars().all()

    # Map: user_id -> lista_destino
    user_list_map = {}
    for item in fba_items:
        user_list_map[item.user_id] = "FBA"
    for item in fbm_items:
        if item.user_id not in user_list_map:
            user_list_map[item.user_id] = "FBM"
            
    if user_list_map:
        nombre_corto = (comp.nombre or "Producto")[:60]
        
        # Buscar usuarios para revisar su seller_account_name
        stmt_users = select(User).where(User.id.in_(list(user_list_map.keys())))
        res_users = await session.execute(stmt_users)
        users_dict = {u.id: u for u in res_users.scalars().all()}

        for user_id, lista_destino in user_list_map.items():
            user_obj = users_dict.get(user_id)
            user_email = user_obj.email if user_obj else None
            user_name = (user_obj.display_name or user_obj.username) if user_obj else "Usuario"

            # Notificación: producto no disponible en Amazon
            if not res_amazon.available:
                await crear_notificacion(
                    session,
                    tipo="no_disponible",
                    titulo=f"No disponible en Amazon",
                    mensaje=f"{nombre_corto} ({lista_destino}) ya no está disponible en Amazon.",
                    nivel="critical",
                    user_id=user_id,
                    comparacion_id=comparacion_id,
                    datos_extra={"lista": lista_destino, "fuente": "amazon", "nombre": comp.nombre},
                )
                if user_email:
                    asyncio.create_task(email_no_disponible(
                        user_email, user_name, comp.nombre or nombre_corto,
                        lista_destino, "amazon", asin=comp.asin,
                    ))

            # Notificación: proveedor no disponible
            if not res_proveedor.available:
                await crear_notificacion(
                    session,
                    tipo="no_disponible",
                    titulo=f"Proveedor no disponible",
                    mensaje=f"{nombre_corto} ({lista_destino}) — proveedor sin stock o no disponible.",
                    nivel="critical",
                    user_id=user_id,
                    comparacion_id=comparacion_id,
                    datos_extra={"lista": lista_destino, "fuente": "proveedor", "nombre": comp.nombre},
                )
                if user_email:
                    asyncio.create_task(email_no_disponible(
                        user_email, user_name, comp.nombre or nombre_corto,
                        lista_destino, "proveedor",
                    ))

            # Notificación: cambio de precio Amazon
            if changed_amazon and res_amazon.available and old_amazon > 0:
                diff = float(precio_amazon_web) - old_amazon
                pct = (diff / old_amazon) * 100 if old_amazon else 0
                emoji = "" if diff < 0 else ""
                await crear_notificacion(
                    session,
                    tipo="precio_cambio",
                    titulo=f"{emoji} Precio Amazon cambió",
                    mensaje=f"{nombre_corto} ({lista_destino}): €{old_amazon:.2f} → €{float(precio_amazon_web):.2f} ({pct:+.1f}%)",
                    nivel="warning" if abs(pct) >= 5 else "info",
                    user_id=user_id,
                    comparacion_id=comparacion_id,
                    datos_extra={"lista": lista_destino, "fuente": "amazon", "old": old_amazon, "new": float(precio_amazon_web), "pct": round(pct, 2)},
                )
                if user_email:
                    asyncio.create_task(email_precio_cambio(
                        user_email, user_name, comp.nombre or nombre_corto,
                        lista_destino, "amazon", old_amazon, float(precio_amazon_web), pct,
                        comparacion_id=comparacion_id, asin=comp.asin,
                    ))

            # Notificación: cambio de precio proveedor
            if changed_supplier and res_proveedor.available and old_supplier > 0:
                diff = float(precio_proveedor_web) - old_supplier
                pct = (diff / old_supplier) * 100 if old_supplier else 0
                emoji = "" if diff < 0 else ""
                await crear_notificacion(
                    session,
                    tipo="precio_cambio",
                    titulo=f"{emoji} Precio proveedor cambió",
                    mensaje=f"{nombre_corto} ({lista_destino}): €{old_supplier:.2f} → €{float(precio_proveedor_web):.2f} ({pct:+.1f}%)",
                    nivel="warning" if abs(pct) >= 5 else "info",
                    user_id=user_id,
                    comparacion_id=comparacion_id,
                    datos_extra={"lista": lista_destino, "fuente": "proveedor", "old": old_supplier, "new": float(precio_proveedor_web), "pct": round(pct, 2)},
                )
                if user_email:
                    asyncio.create_task(email_precio_cambio(
                        user_email, user_name, comp.nombre or nombre_corto,
                        lista_destino, "proveedor", old_supplier, float(precio_proveedor_web), pct,
                        comparacion_id=comparacion_id,
                    ))

            # Notificación: Pérdida de Buy Box
            if user_obj and user_obj.seller_account_name and res_amazon.seller:
                if last_amazon_seller_old == user_obj.seller_account_name and res_amazon.seller != user_obj.seller_account_name:
                    await crear_notificacion(
                        session,
                        tipo="perdida_buybox",
                        titulo="Perdiste la Buy Box",
                        mensaje=f"Has perdido la Buy Box en {nombre_corto} ({lista_destino}). El vendedor actual es {res_amazon.seller}.",
                        nivel="critical",
                        user_id=user_id,
                        comparacion_id=comparacion_id,
                        datos_extra={"lista": lista_destino, "fuente": "amazon", "seller": res_amazon.seller},
                    )
                    if user_email:
                        asyncio.create_task(email_perdida_buybox(
                            user_email, user_name, comp.nombre or nombre_corto,
                            lista_destino, res_amazon.seller, asin=comp.asin,
                        ))

    await session.commit()

    ks_log(
        "comparador",
        "Comprobación de precios ejecutada",
        comparacion_id=comparacion_id,
        producto_id=comp.producto_id,
        nombre_amazon=comp.nombre,
        url_amazon=comp.url,
        nombre_proveedor=prod_base.nombre,
        proveedor=prod_base.proveedor,
        url_proveedor=prod_base.url_proveedor,
        changed_amazon=changed_amazon,
        changed_supplier=changed_supplier,
        amazon_available=res_amazon.available,
        proveedor_available=res_proveedor.available,
        old_amazon=old_amazon,
        new_amazon=float(precio_amazon_web) if precio_amazon_web > 0 else None,
        old_supplier=old_supplier,
        new_supplier=float(precio_proveedor_web) if precio_proveedor_web > 0 else None,
    )

    payload = _build_comp_row(comp, prod_base)
    payload["ultima_actualizacion_precios"] = now.isoformat()
    payload["amazon_available"] = res_amazon.available
    payload["proveedor_available"] = res_proveedor.available
    payload["bsr"] = res_amazon.bsr
    payload["bsr_categoria"] = res_amazon.bsr_categoria

    # Estimación de ventas (siempre — nivel 5 cubre productos sin BSR)
    payload["ventas_estimacion"] = await estimar_ventas(
        session,
        comparacion_id=comparacion_id,
        bsr=res_amazon.bsr,
        bsr_categoria=res_amazon.bsr_categoria,
        badge_compras=res_amazon.badge_compras,
        num_reseñas=res_amazon.num_reseñas,
        mercado=get_amazon_domain(comp.url),
        is_best_seller=res_amazon.is_best_seller,
        num_variaciones=res_amazon.num_variaciones,
    )

    # Obtener precios de venta configurados por el usuario (si está en FBA o FBM)
    precios_config = {"precio_subida": None, "precio_min": None, "precio_max": None}
    for lista_model_check in [ComparacionFBA, ComparacionFBM]:
        res_lista = await session.execute(
            select(lista_model_check).where(lista_model_check.comparacion_id == comparacion_id)
        )
        item_lista = res_lista.scalar_one_or_none()
        if item_lista:
            precios_config = {
                "precio_subida": float(item_lista.precio_subida) if item_lista.precio_subida is not None else None,
                "precio_min": float(item_lista.precio_min) if item_lista.precio_min is not None else None,
                "precio_max": float(item_lista.precio_max) if item_lista.precio_max is not None else None,
            }
            break

    # KingstarStore Buy Box check
    seller_actual = res_amazon.seller if hasattr(res_amazon, "seller") else ""
    kingstar_tiene_buybox = bool(seller_actual and "kingstar" in seller_actual.lower())
    precio_actual = float(precio_amazon_web) if precio_amazon_web > 0 else None
    puede_bajar = None
    if precios_config["precio_min"] is not None and precio_actual is not None:
        puede_bajar = precio_actual > precios_config["precio_min"]

    # Sesión nueva para garantizar lectura consistente tras el commit
    async with AsyncSessionLocal() as fresh_session:
        historial_fresco = await _get_price_history(fresh_session, comparacion_id)

    return {
        "comparacion": payload,
        "historial_precios": historial_fresco,
        "amazon": {
            "old": old_amazon,
            "new": float(precio_amazon_web) if precio_amazon_web > 0 else None,
            "changed": changed_amazon,
            "available": res_amazon.available,
            "seller": seller_actual,
            "nombre": res_amazon.nombre or None,
            "imagen": res_amazon.imagen or None,
        },
        "proveedor": {
            "old": old_supplier,
            "new": float(precio_proveedor_web) if precio_proveedor_web > 0 else None,
            "changed": changed_supplier,
            "available": res_proveedor.available,
        },
        "precios_mercados": precios_mercados,
        "disponibilidad_mercados": disponibilidad_mercados,
        "kingstar": {
            "tiene_buybox": kingstar_tiene_buybox,
            "seller_actual": seller_actual,
            "puede_bajar": puede_bajar,
            "precio_min": precios_config["precio_min"],
            "precio_subida": precios_config["precio_subida"],
        },
    }


@app.put("/comparaciones/{comparacion_id}/ventas-estimadas")
async def set_ventas_estimadas_override(
    comparacion_id: int,
    ventas: int | None = None,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Guarda o elimina el override manual de ventas estimadas."""
    stmt = select(ComparacionAmazon).where(ComparacionAmazon.id == comparacion_id)
    res = await session.execute(stmt)
    comp = res.scalar_one_or_none()
    if not comp:
        raise HTTPException(status_code=404, detail="Comparación no encontrada")
    comp.ventas_estimadas_override = ventas
    await session.commit()
    return {"ok": True}


@app.post("/comparaciones/{comparacion_id}/calibrar-ventas")
async def calibrar_ventas(
    comparacion_id: int,
    ventas_reales: int = Query(..., ge=0),
    fuente: str = Query(default="usuario_manual"),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Guarda una calibración manual de ventas reales para mejorar las estimaciones."""
    stmt_pc = select(ComparacionPriceCheck).where(ComparacionPriceCheck.comparacion_id == comparacion_id)
    res_pc = await session.execute(stmt_pc)
    pc = res_pc.scalar_one_or_none()
    if not pc or not pc.bsr:
        raise HTTPException(status_code=400, detail="Sin datos BSR para este producto. Pulsa Verificar primero.")

    stmt_comp = select(ComparacionAmazon).where(ComparacionAmazon.id == comparacion_id)
    res_comp = await session.execute(stmt_comp)
    comp = res_comp.scalar_one_or_none()
    asin_val = extract_asin(comp.url or "") if comp else ""

    cal = BsrCalibrationData(
        comparacion_id=comparacion_id,
        asin=asin_val or "unknown",
        bsr_en_el_momento=pc.bsr,
        categoria=pc.bsr_categoria,
        mercado=get_amazon_domain(comp.url),
        ventas_reales_mes=ventas_reales,
        fuente=fuente,
        usuario_id=user.id,
        checked_at=datetime.utcnow(),
    )
    session.add(cal)
    await session.flush()

    await session.commit()

    # Contar total de calibraciones para esta categoría
    stmt_count = select(BsrCalibrationData).where(
        BsrCalibrationData.categoria == pc.bsr_categoria,
        BsrCalibrationData.mercado == get_amazon_domain(comp.url),
    )
    res_count = await session.execute(stmt_count)
    total = len(res_count.scalars().all())

    return {"ok": True, "num_calibraciones": total}


@app.get("/admin/ventas/backtest")
async def ventas_backtest(
    solo_usuario: bool = Query(default=False),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Mide el error real de la estimación contra los datos de ventas conocidos.

    Compara la tabla genérica antigua con la regresión calibrada nueva
    (leave-one-out). `solo_usuario=true` usa solo ventas reales reportadas.
    """
    if getattr(user, "role", None) != "admin":
        raise HTTPException(status_code=403, detail="Solo admins")
    from app.sales_estimation import backtest_estimacion
    return await backtest_estimacion(session, solo_usuario=solo_usuario)


@app.get("/listas/{destino}")
async def obtener_lista_movidos(
    destino: str,
    limite: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Lista las comparaciones movidas a FBA o FBM para el usuario actual."""

    destino_norm = (destino or "").strip().lower()
    if destino_norm not in {"fba", "fbm"}:
        raise HTTPException(status_code=400, detail="Destino inválido (usa 'fba' o 'fbm')")

    lista_model = ComparacionFBA if destino_norm == "fba" else ComparacionFBM

    stmt_count = select(func.count(lista_model.id)).where(lista_model.user_id == user.id)
    res_count = await session.execute(stmt_count)
    total = res_count.scalar() or 0

    stmt = (
        select(lista_model, ComparacionAmazon)
        .join(ComparacionAmazon, lista_model.comparacion_id == ComparacionAmazon.id)
        .where(lista_model.user_id == user.id)
        .order_by(lista_model.fecha_creacion.desc())
        .limit(limite)
        .offset(offset)
    )
    res = await session.execute(stmt)
    rows = res.all()

    productos: list[dict] = []
    for (lista_entry, comp) in rows:
        stmt_base = select(ProductoScrapeado).where(ProductoScrapeado.id == comp.producto_id)
        result_base = await session.execute(stmt_base)
        prod_base = result_base.scalar_one_or_none()
        row = _build_comp_row(comp, prod_base)
        # Añadir estado de disponibilidad desde price-check
        pc_info = await _get_price_check_info(session, comp.id)
        row["amazon_available"] = pc_info["amazon_available"] if pc_info else True
        row["proveedor_available"] = pc_info["proveedor_available"] if pc_info else True
        row["ultima_actualizacion_precios"] = pc_info["last_checked_at"] if pc_info else None
        # Añadir precios de venta configurados por el usuario
        row["precio_subida"] = float(lista_entry.precio_subida) if lista_entry.precio_subida is not None else None
        row["precio_min"] = float(lista_entry.precio_min) if lista_entry.precio_min is not None else None
        row["precio_max"] = float(lista_entry.precio_max) if lista_entry.precio_max is not None else None
        row["en_revision_diaria"] = lista_entry.en_revision_diaria
        row["marketplaces"] = lista_entry.marketplaces or []
        ppm = lista_entry.precios_por_mercado or {}
        row["precios_por_mercado"] = ppm
        # Extraer ventas_reales por mercado para el frontend
        row["ventas_reales_por_mercado"] = {
            mkt: datos["ventas_reales"]
            for mkt, datos in ppm.items()
            if isinstance(datos, dict) and datos.get("ventas_reales") is not None
        }
        # BSR + estimación de ventas + dimensiones/fee
        bsr_info = await _get_bsr_info(session, comp.id)
        row["bsr"] = bsr_info["bsr"] if bsr_info else None
        row["bsr_categoria"] = bsr_info["bsr_categoria"] if bsr_info else None
        row["peso_g"]   = bsr_info["peso_g"]   if bsr_info else None
        row["largo_cm"] = bsr_info["largo_cm"] if bsr_info else None
        row["ancho_cm"] = bsr_info["ancho_cm"] if bsr_info else None
        row["alto_cm"]  = bsr_info["alto_cm"]  if bsr_info else None
        if bsr_info and (bsr_info["peso_g"] or bsr_info["largo_cm"]):
            row["fba_fee"] = calcular_fba_fee(
                peso_g=bsr_info["peso_g"],
                largo_cm=bsr_info["largo_cm"],
                ancho_cm=bsr_info["ancho_cm"],
                alto_cm=bsr_info["alto_cm"],
            )
        row["ventas_estimacion"] = await estimar_ventas(
            session,
            comparacion_id=comp.id,
            bsr=bsr_info["bsr"],
            bsr_categoria=bsr_info["bsr_categoria"],
            badge_compras=bsr_info["badge_compras"],
            num_reseñas=bsr_info["num_reseñas"],
            mercado=get_amazon_domain(comp.url),
            is_best_seller=bsr_info["is_best_seller"],
            num_variaciones=bsr_info.get("num_variaciones"),
        ) if bsr_info else None
        productos.append(row)

    return {"total": total, "limite": limite, "offset": offset, "productos": productos}


@app.delete("/listas/{destino}/{comparacion_id}")
async def eliminar_de_lista(
    destino: str,
    comparacion_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Elimina una comparación solo de la lista (FBA/FBM)."""

    destino_norm = (destino or "").strip().lower()
    if destino_norm not in {"fba", "fbm"}:
        raise HTTPException(status_code=400, detail="Destino inválido (usa 'fba' o 'fbm')")

    lista_model = ComparacionFBA if destino_norm == "fba" else ComparacionFBM

    stmt_list = select(lista_model).where(
        lista_model.comparacion_id == comparacion_id,
        lista_model.user_id == user.id
    )
    res_list = await session.execute(stmt_list)
    item = res_list.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Elemento no encontrado en tu lista")

    await session.delete(item)
    await session.commit()
    ks_log(
        "eliminados_productos",
        "Quitado de lista",
        destino=destino_norm,
        comparacion_id=comparacion_id,
        user_id=user.id,
    )
    return {"mensaje": "Quitado de lista", "destino": destino_norm, "comparacion_id": comparacion_id}


@app.post("/listas/{origen}/{comparacion_id}/mover/{destino}")
async def mover_entre_listas(
    origen: str,
    comparacion_id: int,
    destino: str,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Mueve una comparación entre listas (FBA <-> FBM) sin borrar la comparación."""

    origen_norm = (origen or "").strip().lower()
    destino_norm = (destino or "").strip().lower()

    if origen_norm not in {"fba", "fbm"}:
        raise HTTPException(status_code=400, detail="Origen inválido (usa 'fba' o 'fbm')")
    if destino_norm not in {"fba", "fbm"}:
        raise HTTPException(status_code=400, detail="Destino inválido (usa 'fba' o 'fbm')")
    if origen_norm == destino_norm:
        return {"mensaje": "Sin cambios", "origen": origen_norm, "destino": destino_norm, "comparacion_id": comparacion_id}

    origen_model = ComparacionFBA if origen_norm == "fba" else ComparacionFBM
    destino_model = ComparacionFBA if destino_norm == "fba" else ComparacionFBM

    stmt_src = select(origen_model).where(
        origen_model.comparacion_id == comparacion_id,
        origen_model.user_id == user.id
    )
    res_src = await session.execute(stmt_src)
    item_src = res_src.scalar_one_or_none()
    if not item_src:
        raise HTTPException(status_code=404, detail="Elemento no encontrado en tu lista origen")

    aprobado_id = item_src.aprobado_id
    precio_subida = item_src.precio_subida
    precio_min = item_src.precio_min
    precio_max = item_src.precio_max
    en_revision_diaria = item_src.en_revision_diaria
    marketplaces_src = item_src.marketplaces
    precios_por_mercado_src = item_src.precios_por_mercado

    # Quitar de origen
    await session.delete(item_src)
    await session.flush()

    # Asegurar en destino
    stmt_dst = select(destino_model).where(
        destino_model.comparacion_id == comparacion_id,
        destino_model.user_id == user.id
    )
    res_dst = await session.execute(stmt_dst)
    item_dst = res_dst.scalar_one_or_none()
    if not item_dst:
        session.add(destino_model(
            user_id=user.id,
            comparacion_id=comparacion_id,
            aprobado_id=aprobado_id,
            precio_subida=precio_subida,
            precio_min=precio_min,
            precio_max=precio_max,
            en_revision_diaria=en_revision_diaria,
            marketplaces=marketplaces_src,
            precios_por_mercado=precios_por_mercado_src,
        ))

    # Mantener coherencia del aprobado (si existe)
    if aprobado_id:
        stmt_apr = select(ProductoAprobado).where(ProductoAprobado.id == aprobado_id)
        res_apr = await session.execute(stmt_apr)
        aprobado = res_apr.scalar_one_or_none()
        if aprobado:
            aprobado.metodo_venta = "FBA" if destino_norm == "fba" else "DROPSHIPPING"

    await session.commit()

    ks_log(
        "productos_fba" if destino_norm == "fba" else "productos_fbm",
        "Producto movido entre listas",
        origen=origen_norm,
        destino=destino_norm,
        comparacion_id=comparacion_id,
        user_id=user.id,
    )

    return {
        "mensaje": "Movido",
        "origen": origen_norm,
        "destino": destino_norm,
        "comparacion_id": comparacion_id,
    }


class PreciosMercadoEntry(BaseModel):
    subida: float | None = None
    min: float | None = None
    max: float | None = None


class PreciosVentaUpdate(BaseModel):
    precio_subida: float | None = None
    precio_min: float | None = None
    precio_max: float | None = None
    marketplaces: list[str] | None = None
    precios_por_mercado: dict[str, PreciosMercadoEntry] | None = None


@app.put("/listas/{destino}/{comparacion_id}/precios")
async def actualizar_precios_venta(
    destino: str,
    comparacion_id: int,
    body: PreciosVentaUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Actualiza los precios de venta configurados para un producto en FBA o FBM."""
    destino_norm = (destino or "").strip().lower()
    if destino_norm not in {"fba", "fbm"}:
        raise HTTPException(status_code=400, detail="Destino inválido (usa 'fba' o 'fbm')")

    lista_model = ComparacionFBA if destino_norm == "fba" else ComparacionFBM

    stmt = select(lista_model).where(lista_model.comparacion_id == comparacion_id, lista_model.user_id == user.id)
    res = await session.execute(stmt)
    item = res.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Producto no encontrado en tu lista")

    if body.precio_subida is not None:
        item.precio_subida = body.precio_subida
    if body.precio_min is not None:
        item.precio_min = body.precio_min
    if body.precio_max is not None:
        item.precio_max = body.precio_max
    if body.marketplaces is not None:
        _VALID_MKTS = {"amazon.es", "amazon.de", "amazon.fr", "amazon.it", "amazon.co.uk"}
        item.marketplaces = [m for m in body.marketplaces if m in _VALID_MKTS]
    if body.precios_por_mercado is not None:
        item.precios_por_mercado = {k: v.model_dump() for k, v in body.precios_por_mercado.items()}

    await session.commit()
    return {
        "mensaje": "Precios actualizados",
        "comparacion_id": comparacion_id,
        "precio_subida": item.precio_subida,
        "precio_min": item.precio_min,
        "precio_max": item.precio_max,
        "marketplaces": item.marketplaces or [],
        "precios_por_mercado": item.precios_por_mercado or {},
    }


class RevisionDiariaUpdate(BaseModel):
    en_revision_diaria: bool

@app.put("/listas/{destino}/{comparacion_id}/revision-diaria")
async def actualizar_revision_diaria(
    destino: str,
    comparacion_id: int,
    body: RevisionDiariaUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Activa o desactiva la revisión diaria automática para un producto."""
    destino_norm = (destino or "").strip().lower()
    if destino_norm not in {"fba", "fbm"}:
        raise HTTPException(status_code=400, detail="Destino inválido (usa 'fba' o 'fbm')")

    lista_model = ComparacionFBA if destino_norm == "fba" else ComparacionFBM

    # Verificar existencia en la lista del usuario
    stmt = select(lista_model).where(
        lista_model.comparacion_id == comparacion_id,
        lista_model.user_id == user.id
    )
    res = await session.execute(stmt)
    item = res.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Producto no encontrado en tu lista")

    # Si se intenta activar, verificar límite
    if body.en_revision_diaria and not item.en_revision_diaria:
        plan = (user.plan or "gratis").lower()
        if plan in ["gratis", "starter"]:
            limite = 5
        elif plan == "essential":
            limite = 20
        else:
            limite = 50

        # Contar cuántos tiene marcados en total (FBA + FBM)
        stmt_count_fba = select(func.count(ComparacionFBA.id)).where(ComparacionFBA.user_id == user.id, ComparacionFBA.en_revision_diaria == True)
        stmt_count_fbm = select(func.count(ComparacionFBM.id)).where(ComparacionFBM.user_id == user.id, ComparacionFBM.en_revision_diaria == True)
        count_fba = (await session.execute(stmt_count_fba)).scalar() or 0
        count_fbm = (await session.execute(stmt_count_fbm)).scalar() or 0
        total_marcados = count_fba + count_fbm

        if total_marcados >= limite:
            raise HTTPException(
                status_code=403,
                detail=f"Has alcanzado el límite de {limite} productos en revisión diaria de tu plan {plan.capitalize()}."
            )

    item.en_revision_diaria = body.en_revision_diaria
    await session.commit()

    return {
        "mensaje": "Estado de revisión diaria actualizado",
        "comparacion_id": comparacion_id,
        "en_revision_diaria": item.en_revision_diaria,
    }


class VentasRealesUpdate(BaseModel):
    mercado: str
    ventas: int | None = None


@app.put("/listas/{destino}/{comparacion_id}/ventas-reales")
async def actualizar_ventas_reales(
    destino: str,
    comparacion_id: int,
    body: VentasRealesUpdate,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Guarda las ventas reales introducidas por el usuario para un marketplace concreto."""
    destino_norm = (destino or "").strip().lower()
    if destino_norm not in {"fba", "fbm"}:
        raise HTTPException(status_code=400, detail="Destino inválido")

    lista_model = ComparacionFBA if destino_norm == "fba" else ComparacionFBM

    stmt = select(lista_model).where(
        lista_model.comparacion_id == comparacion_id,
        lista_model.user_id == user.id,
    )
    res = await session.execute(stmt)
    item = res.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Producto no encontrado en tu lista")

    # Guardar dentro de precios_por_mercado para no necesitar migración
    ppm = dict(item.precios_por_mercado or {})
    mkt_data = dict(ppm.get(body.mercado) or {})
    if body.ventas is None:
        mkt_data.pop("ventas_reales", None)
    else:
        mkt_data["ventas_reales"] = body.ventas
    ppm[body.mercado] = mkt_data
    item.precios_por_mercado = ppm
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(item, "precios_por_mercado")

    await session.commit()
    return {"ok": True, "mercado": body.mercado, "ventas": body.ventas}


@app.get("/comparaciones-rentables/ultimas")
async def obtener_ultimas_comparaciones_rentables(
    minutos: int = Query(default=15, ge=1, le=1440),
    session: AsyncSession = Depends(get_async_session)
):
    """
    Obtiene las comparaciones rentables de los últimos N minutos.
    Útil para ver productos encontrados en tiempo real.
    """
    tiempo_limite = datetime.utcnow() - timedelta(minutes=minutos)

    subq_fba = select(ComparacionFBA.comparacion_id)
    subq_fbm = select(ComparacionFBM.comparacion_id)
    
    stmt = (
        select(ComparacionAmazon)
        .where(
            ComparacionAmazon.rentable != 'no',
            ~ComparacionAmazon.id.in_(subq_fba),
            ~ComparacionAmazon.id.in_(subq_fbm),
            ComparacionAmazon.fecha_creacion >= tiempo_limite
        )
        .order_by(ComparacionAmazon.fecha_creacion.desc())
    )
    
    result = await session.execute(stmt)
    comparaciones = result.scalars().all()
    
    productos = []
    for comp in comparaciones:
        stmt_base = select(ProductoScrapeado).where(ProductoScrapeado.id == comp.producto_id)
        result_base = await session.execute(stmt_base)
        prod_base = result_base.scalar_one_or_none()
        
        productos.append({
            "id": comp.id,
            "nombre": comp.nombre,
            "nombre_base": prod_base.nombre if prod_base else "N/A",
            "nombre_proveedor": prod_base.nombre if prod_base else "N/A",
            "imagen": comp.imagen,
            "imagen_proveedor": prod_base.imagen_url if prod_base else "",
            "precio_amazon": float(comp.precio) if comp.precio else 0,
            "precio_proveedor": float(comp.precio_proveedor) if comp.precio_proveedor else (float(prod_base.precio_proveedor) if prod_base else 0),
            "url_proveedor": prod_base.url_proveedor if prod_base else "",
            "similitud": round(float(comp.similitud) * 100, 1) if comp.similitud else 0,
            "rentable": comp.rentable,
            "beneficio_fbm": float(comp.beneficio_fbm) if comp.beneficio_fbm else 0,
            "margen_fbm": float(comp.margen_fbm) if comp.margen_fbm else 0,
            "fecha_creacion": comp.fecha_creacion.isoformat() if comp.fecha_creacion else None
        })
    
    return {
        "minutos": minutos,
        "total": len(productos),
        "productos": productos
    }


# ============ BACKFILL PRICE CHECKS ============

_backfill_running = False
_backfill_sem = asyncio.Semaphore(2)  # máx 2 price checks simultáneos para no saturar CPU


async def _backfill_price_check_one(comp_id: int, url_amazon: str, url_proveedor: str) -> bool:
    """Ejecuta el price check completo para una comparación sin datos."""
    async with _backfill_sem:
        try:
            asin = extract_asin(url_amazon)
            mercados = {
                "amazon.es":     f"https://www.amazon.es/dp/{asin}"     if asin else url_amazon,
                "amazon.de":     f"https://www.amazon.de/dp/{asin}"     if asin else None,
                "amazon.fr":     f"https://www.amazon.fr/dp/{asin}"     if asin else None,
                "amazon.it":     f"https://www.amazon.it/dp/{asin}"     if asin else None,
                "amazon.co.uk":  f"https://www.amazon.co.uk/dp/{asin}"  if asin else None,
                "amazon.nl":     f"https://www.amazon.nl/dp/{asin}"     if asin else None,
                "amazon.pl":     f"https://www.amazon.pl/dp/{asin}"     if asin else None,
                "amazon.se":     f"https://www.amazon.se/dp/{asin}"     if asin else None,
                "amazon.com.be": f"https://www.amazon.com.be/dp/{asin}" if asin else None,
                "amazon.com.tr": f"https://www.amazon.com.tr/dp/{asin}" if asin else None,
            }
            tareas = {mk: asyncio.create_task(scrape_price_amazon(url)) for mk, url in mercados.items() if url}
            tarea_prov = asyncio.create_task(scrape_price_provider(url_proveedor))
            await asyncio.wait_for(
                asyncio.gather(*tareas.values(), tarea_prov, return_exceptions=True),
                timeout=50.0,
            )
            mercado_principal = get_amazon_domain(url_amazon) or "amazon.es"
            if mercado_principal not in tareas:
                mercado_principal = "amazon.es"
            _fb = PriceResult(price=0.0, available=True, raw_text="timeout")

            def _sr(task):
                if task is None:
                    return _fb
                if task.done() and not task.cancelled():
                    try:
                        return task.result()
                    except Exception:
                        pass
                return _fb

            res_p = _sr(tareas.get(mercado_principal))
            now = datetime.utcnow()

            _MK_COLS_W = [
                ("amazon.de","de"),("amazon.fr","fr"),("amazon.it","it"),("amazon.co.uk","uk"),
                ("amazon.nl","nl"),("amazon.pl","pl"),("amazon.se","se"),
                ("amazon.com.be","be"),("amazon.com.tr","tr"),
            ]

            def _tp(task):
                if task is None: return None
                r = _sr(task)
                return float(r.price) if r.available and r.price > 0 else None

            def _ta(task):
                if task is None: return None
                r = _sr(task)
                if r.price <= 0 and r.available: return False
                return bool(r.available)

            async with AsyncSessionLocal() as session:
                comp = (await session.execute(select(ComparacionAmazon).where(ComparacionAmazon.id == comp_id))).scalar_one_or_none()
                if not comp:
                    return False
                pc = (await session.execute(select(ComparacionPriceCheck).where(ComparacionPriceCheck.comparacion_id == comp_id))).scalar_one_or_none()
                if pc:
                    return True  # ya tiene datos, saltar
                pc = ComparacionPriceCheck(
                    comparacion_id=comp_id,
                    last_checked_at=now,
                    last_amazon_price=float(res_p.price) if res_p.available and res_p.price > 0 else None,
                    amazon_available=res_p.available,
                    proveedor_available=_sr(tarea_prov).available,
                    bsr=res_p.bsr,
                    bsr_categoria=res_p.bsr_categoria,
                    badge_compras=res_p.badge_compras,
                    num_reseñas=res_p.num_reseñas,
                    is_best_seller=res_p.is_best_seller,
                    peso_g=res_p.peso_g,
                    largo_cm=res_p.largo_cm,
                    ancho_cm=res_p.ancho_cm,
                    alto_cm=res_p.alto_cm,
                )
                for mk, col in _MK_COLS_W:
                    setattr(pc, f"price_{col}", _tp(tareas.get(mk)))
                    setattr(pc, f"available_{col}", _ta(tareas.get(mk)))
                session.add(pc)
                if res_p.nombre:
                    comp.nombre = res_p.nombre
                if res_p.imagen:
                    comp.imagen = res_p.imagen

                # Actualizar precio y recalcular rentabilidad con precios reales
                res_prov = _sr(tarea_prov)
                _pa = float(res_p.price) if res_p.available and res_p.price > 0 else float(comp.precio or 0.0)
                _pp = float(res_prov.price) if res_prov.available and res_prov.price > 0 else float(comp.precio_proveedor or 0.0)
                if res_p.available and res_p.price > 0:
                    comp.precio = _pa
                if res_prov.available and res_prov.price > 0:
                    comp.precio_proveedor = _pp
                if _pa > 0 and _pp > 0:
                    _fba_fee = calcular_fba_fee(
                        peso_g=res_p.peso_g,
                        largo_cm=res_p.largo_cm,
                        ancho_cm=res_p.ancho_cm,
                        alto_cm=res_p.alto_cm,
                    )
                    _rent = calcular_rentabilidad(
                        precio_amazon=_pa,
                        precio_proveedor=_pp,
                        envio_cliente=0.0,
                        costo_envio_fbm=float(comp.costo_envio_fbm or 6.0),
                        fba_fee_fijo=_fba_fee,
                    )
                    comp.beneficio_fbm = _rent["beneficio_fbm"]
                    comp.margen_fbm    = _rent["margen_fbm"]
                    comp.beneficio_fba = _rent["beneficio_fba"]
                    comp.margen_fba    = _rent["margen_fba"]
                    comp.rentable      = _rent["rentable"]
                    comp.razon_rechazo = _rent["razon_rechazo"]
                    comp.fba_fee       = _fba_fee

                await session.flush()
                # Estimación de ventas (necesita el pc ya en BD)
                if res_p.bsr:
                    try:
                        await estimar_ventas(session, comparacion_id=comp_id, bsr=res_p.bsr, bsr_categoria=res_p.bsr_categoria, badge_compras=res_p.badge_compras, num_reseñas=res_p.num_reseñas, mercado=mercado_principal, is_best_seller=res_p.is_best_seller)
                    except Exception:
                        pass
                await session.commit()

                # Si tras actualizar precios el producto ya no es rentable en ningún mercado, eliminarlo
                if comp.rentable == "no":
                    try:
                        from sqlalchemy import delete as _del
                        async with AsyncSessionLocal() as del_session:
                            for tbl in [BsrSnapshot, BsrCalibrationData, ComparacionPriceCheck, ComparacionPriceHistory]:
                                await del_session.execute(_del(tbl).where(tbl.comparacion_id == comp_id))
                            await del_session.execute(_del(ComparacionFBA).where(ComparacionFBA.comparacion_id == comp_id))
                            await del_session.execute(_del(ComparacionFBM).where(ComparacionFBM.comparacion_id == comp_id))
                            comp_del = (await del_session.execute(
                                select(ComparacionAmazon).where(ComparacionAmazon.id == comp_id)
                            )).scalar_one_or_none()
                            if comp_del:
                                await del_session.delete(comp_del)
                            await del_session.commit()
                        logging.getLogger(__name__).info(f"[backfill] comp {comp_id} eliminada automáticamente (ya no rentable)")
                    except Exception as _del_exc:
                        logging.getLogger(__name__).warning(f"[backfill] No se pudo eliminar comp {comp_id} no rentable: {_del_exc}")

            return True
        except Exception as e:
            logging.getLogger(__name__).warning(f"[backfill] comp {comp_id} falló: {e}")
            return False


async def _run_backfill_price_checks():
    global _backfill_running
    _backfill_running = True
    try:
        async with AsyncSessionLocal() as session:
            subq = select(ComparacionPriceCheck.comparacion_id)
            stmt = (
                select(ComparacionAmazon, ProductoScrapeado)
                .join(ProductoScrapeado, ProductoScrapeado.id == ComparacionAmazon.producto_id)
                .where(ComparacionAmazon.id.not_in(subq))
                .order_by(ComparacionAmazon.id.desc())
            )
            res = await session.execute(stmt)
            rows = res.all()

        tasks = [
            asyncio.create_task(_backfill_price_check_one(comp.id, comp.url, prod.url_proveedor))
            for comp, prod in rows
            if comp.url and prod and prod.url_proveedor
        ]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        _backfill_running = False


@app.post("/admin/backfill-price-checks")
async def backfill_price_checks(
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Lanza price check para todas las comparaciones que no tienen datos de precio/BSR/ventas."""
    if not (getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin"):
        raise HTTPException(status_code=403, detail="Solo admins")
    if _backfill_running:
        return {"ok": False, "detail": "Backfill ya en curso"}

    async with AsyncSessionLocal() as session:
        subq = select(ComparacionPriceCheck.comparacion_id)
        q = select(func.count(ComparacionAmazon.id)).where(ComparacionAmazon.id.not_in(subq))
        r = await session.execute(q)
        pendientes = r.scalar() or 0

    asyncio.create_task(_run_backfill_price_checks())
    return {"ok": True, "pendientes": pendientes, "detail": f"Backfill lanzado para {pendientes} comparaciones"}


@app.get("/admin/backfill-price-checks/status")
async def backfill_price_checks_status(
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Estado del backfill de price checks."""
    if not (getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin"):
        raise HTTPException(status_code=403, detail="Solo admins")
    async with AsyncSessionLocal() as session:
        subq = select(ComparacionPriceCheck.comparacion_id)
        q = select(func.count(ComparacionAmazon.id)).where(ComparacionAmazon.id.not_in(subq))
        r = await session.execute(q)
        pendientes = r.scalar() or 0
    return {"running": _backfill_running, "pendientes": pendientes}


# ============ COLA DE ANÁLISIS ============

import collections as _collections

_AQ_RUNNING   = False
_AQ_STOP_REQ  = False
_AQ_PROCESSED = 0
_AQ_ERRORS    = 0
_AQ_TOTAL     = 0
_AQ_CURRENT   = None      # comp_id actual
_AQ_TASKS_SELECTED: list[str] = []


async def _aq_run_one(comp_id: int, url_amazon: str, url_proveedor: str, tasks: list[str]) -> bool:
    """Ejecuta las tareas de análisis seleccionadas para una comparación."""
    try:
        asin = extract_asin(url_amazon)
        mercado = get_amazon_domain(url_amazon) or "amazon.es"

        if "price_check" in tasks:
            # Reutiliza lógica del backfill (ya robusto)
            ok = await _backfill_price_check_one(comp_id, url_amazon, url_proveedor)
            if not ok:
                return False

        elif "ventas" in tasks:
            # Solo recalcular ventas si ya hay price_check
            async with AsyncSessionLocal() as session:
                pc = (await session.execute(
                    select(ComparacionPriceCheck).where(ComparacionPriceCheck.comparacion_id == comp_id)
                )).scalar_one_or_none()
                if pc and pc.bsr:
                    await estimar_ventas(
                        session,
                        comparacion_id=comp_id,
                        bsr=pc.bsr,
                        bsr_categoria=pc.bsr_categoria,
                        badge_compras=pc.badge_compras,
                        num_reseñas=pc.num_reseñas,
                        mercado=mercado,
                        is_best_seller=pc.is_best_seller,
                        num_variaciones=pc.num_variaciones,
                    )
                    await session.commit()

        return True
    except Exception as e:
        logging.getLogger(__name__).warning(f"[analysis_queue] comp {comp_id} falló: {e}")
        return False


async def _aq_worker():
    global _AQ_RUNNING, _AQ_STOP_REQ, _AQ_PROCESSED, _AQ_ERRORS, _AQ_CURRENT

    _AQ_RUNNING   = True
    _AQ_STOP_REQ  = False
    _AQ_PROCESSED = 0
    _AQ_ERRORS    = 0

    try:
        logger_aq = logging.getLogger(__name__)
        async with AsyncSessionLocal() as session:
            tasks_sel = list(_AQ_TASKS_SELECTED)
            filters = []

            # Si price_check está seleccionado: productos sin price_check
            if "price_check" in tasks_sel:
                subq = select(ComparacionPriceCheck.comparacion_id)
                filters.append(ComparacionAmazon.id.not_in(subq))
            # Si ventas está seleccionado (pero no price_check): productos con pc pero sin estimación
            elif "ventas" in tasks_sel:
                has_pc = select(ComparacionPriceCheck.comparacion_id)
                no_ventas = select(ComparacionAmazon.id).where(
                    ComparacionAmazon.estimacion_ventas == None
                )
                filters.append(ComparacionAmazon.id.in_(
                    select(ComparacionPriceCheck.comparacion_id)
                    .where(ComparacionPriceCheck.comparacion_id.in_(no_ventas))
                ))

            stmt = (
                select(ComparacionAmazon, ProductoScrapeado)
                .join(ProductoScrapeado, ProductoScrapeado.id == ComparacionAmazon.producto_id)
                .order_by(ComparacionAmazon.id.desc())
            )
            for f in filters:
                stmt = stmt.where(f)

            res   = await session.execute(stmt)
            rows  = [(comp.id, comp.url, prod.url_proveedor)
                     for comp, prod in res.all()
                     if comp.url and prod and prod.url_proveedor]

        global _AQ_TOTAL
        _AQ_TOTAL = len(rows)
        logger_aq.info(f"[analysis_queue] Iniciando cola: {_AQ_TOTAL} productos, tareas={tasks_sel}")

        for comp_id, url_amazon, url_proveedor in rows:
            if _AQ_STOP_REQ:
                logger_aq.info("[analysis_queue] Parada solicitada")
                break
            _AQ_CURRENT = comp_id
            ok = await _aq_run_one(comp_id, url_amazon, url_proveedor, tasks_sel)
            if ok:
                _AQ_PROCESSED += 1
            else:
                _AQ_ERRORS += 1

        logger_aq.info(f"[analysis_queue] Finalizado. Procesados={_AQ_PROCESSED} Errores={_AQ_ERRORS}")
    finally:
        _AQ_RUNNING  = False
        _AQ_CURRENT  = None


class AQStartPayload(BaseModel):
    tasks: list[str] = ["price_check"]   # ["price_check", "ventas"]


@app.post("/admin/analysis-queue/start")
async def aq_start(
    payload: AQStartPayload,
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    global _AQ_TASKS_SELECTED, _AQ_STOP_REQ
    if not (getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin"):
        raise HTTPException(status_code=403, detail="Solo admins")
    if _AQ_RUNNING:
        return {"ok": False, "detail": "Cola ya en marcha"}
    valid = {"price_check", "ventas"}
    sel = [t for t in payload.tasks if t in valid]
    if not sel:
        raise HTTPException(status_code=400, detail="Ninguna tarea válida seleccionada")
    _AQ_TASKS_SELECTED = sel
    _AQ_STOP_REQ = False
    asyncio.create_task(_aq_worker())
    return {"ok": True, "tasks": sel}


@app.post("/admin/analysis-queue/stop")
async def aq_stop(
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    global _AQ_STOP_REQ
    if not (getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin"):
        raise HTTPException(status_code=403, detail="Solo admins")
    _AQ_STOP_REQ = True
    return {"ok": True, "detail": "Parada solicitada"}


@app.get("/admin/analysis-queue/status")
async def aq_status(
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    if not (getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin"):
        raise HTTPException(status_code=403, detail="Solo admins")

    # Contar pendientes en BD según tareas activas
    pending_db = 0
    async with AsyncSessionLocal() as session:
        if "price_check" in _AQ_TASKS_SELECTED or not _AQ_TASKS_SELECTED:
            subq = select(ComparacionPriceCheck.comparacion_id)
            q    = select(func.count(ComparacionAmazon.id)).where(ComparacionAmazon.id.not_in(subq))
            pending_db = (await session.execute(q)).scalar() or 0
        elif "ventas" in _AQ_TASKS_SELECTED:
            q = select(func.count(ComparacionAmazon.id)).where(ComparacionAmazon.estimacion_ventas == None)
            pending_db = (await session.execute(q)).scalar() or 0

    return {
        "running":    _AQ_RUNNING,
        "stop_req":   _AQ_STOP_REQ,
        "processed":  _AQ_PROCESSED,
        "errors":     _AQ_ERRORS,
        "total":      _AQ_TOTAL,
        "pending_db": pending_db,
        "current":    _AQ_CURRENT,
        "tasks":      _AQ_TASKS_SELECTED,
    }


# ============ CONFIGURACIÓN IA ============

@app.get("/ia/config")
def obtener_config_ia():
    """Obtiene la configuración actual de la IA"""
    return get_ia_config()

@app.post("/ia/config")
def actualizar_config_ia(
    nivel: int | None = Query(default=None, ge=1, le=5, description="Nivel de exigencia IA 1-5"),
    prefiltro_nivel: int | None = Query(default=None, ge=1, le=5, description="Nivel prefiltro (pre-IA) 1-5"),
    prefiltro: float | None = Query(default=None, description="Umbral prefiltro (0-1), opcional"),
):
    """Actualiza configuración de IA.

    - `nivel`: ajusta umbrales de IA (umbral_base/codigo/memoria/modelo + fuzzy_minimo)
    - `prefiltro_nivel` o `prefiltro`: ajusta SOLO el pre-filtro rápido antes de IA

    Mantiene compatibilidad con el uso previo: POST /ia/config?nivel=3
    """

    if nivel is None and prefiltro_nivel is None and prefiltro is None:
        raise HTTPException(status_code=400, detail="Debes enviar nivel y/o prefiltro_nivel y/o prefiltro")

    # Mapeo de nivel IA → umbrales IA
    niveles_ia = {
        1: {"umbral_base": 0.60, "umbral_codigo": 0.50, "umbral_memoria": 0.58, "umbral_modelo": 0.60, "fuzzy_minimo": 35},
        2: {"umbral_base": 0.70, "umbral_codigo": 0.60, "umbral_memoria": 0.68, "umbral_modelo": 0.70, "fuzzy_minimo": 45},
        3: {"umbral_base": 0.76, "umbral_codigo": 0.66, "umbral_memoria": 0.74, "umbral_modelo": 0.76, "fuzzy_minimo": 50},
        4: {"umbral_base": 0.80, "umbral_codigo": 0.70, "umbral_memoria": 0.78, "umbral_modelo": 0.80, "fuzzy_minimo": 55},
        5: {"umbral_base": 0.88, "umbral_codigo": 0.78, "umbral_memoria": 0.86, "umbral_modelo": 0.88, "fuzzy_minimo": 65},
    }

    # Mapeo de nivel prefiltro → umbral prefiltro
    niveles_prefiltro = {1: 0.30, 2: 0.40, 3: 0.45, 4: 0.50, 5: 0.60}

    current = get_ia_config()
    config = {**current}

    if nivel is not None:
        config.update(niveles_ia[nivel])
        config["nivel_exigencia"] = nivel

    if prefiltro is not None:
        try:
            pf = float(prefiltro)
        except Exception:
            raise HTTPException(status_code=400, detail="prefiltro debe ser numérico")
        pf = max(0.0, min(1.0, pf))
        config["prefiltro"] = pf
        # si el usuario setea valor directo, dejamos prefiltro_nivel como estaba

    if prefiltro_nivel is not None:
        config["prefiltro_nivel"] = prefiltro_nivel
        config["prefiltro"] = niveles_prefiltro[prefiltro_nivel]

    save_ia_config(config)

    # Actualizar umbrales en caliente (si aplica)
    try:
        from app.amazon_scraper import actualizar_umbrales_ia
        actualizar_umbrales_ia(config)
    except Exception as e:
        print(f"Aviso: No se pudo actualizar umbrales en caliente: {e}")

    nombres = {1: "Muy Fácil", 2: "Fácil", 3: "Normal", 4: "Estricto", 5: "Muy Estricto"}
    msg_parts = []
    if nivel is not None:
        msg_parts.append(f"IA: {nombres[nivel]}")
    if prefiltro_nivel is not None:
        msg_parts.append(f"Prefiltro nivel {prefiltro_nivel} (umbral {config.get('prefiltro')})")
    elif prefiltro is not None:
        msg_parts.append(f"Prefiltro umbral {config.get('prefiltro')}")

    return {"mensaje": " | ".join(msg_parts) if msg_parts else "OK", "config": config}


# ========== ENDPOINTS DE GESTIÓN DE LINKS ==========

@app.get("/links/proveedores")
async def obtener_lista_proveedores(
    region: str = Query(default=""),
    country: str = Query(default=""),
    demand_order: bool = Query(default=False, description="Si True, ordena por score de demanda (para el supervisor)"),
    user: User | None = Depends(optional_current_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Obtiene la lista de proveedores disponibles para crear links.

    - Usuarios autenticados ven solo los proveedores de su país (field country del perfil).
    - Admins pueden pasar ?country=todos para ver todos.
    - Si no hay sesión (registro), devuelve todos para que el frontend pueda mostrar el selector.
    - Con ?demand_order=true devuelve los proveedores ordenados por prioridad de demanda
      (proveedores con stock bajo o consumo alto primero).
    """
    try:
        proveedores = obtener_proveedores()

        # Determinar el filtro de país efectivo
        user_country = None
        if user is not None:
            is_admin = bool(getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin")
            if is_admin:
                effective_country = country.strip().lower() if country.strip() else "todos"
            else:
                effective_country = (getattr(user, "country", None) or "").strip().lower()
        else:
            effective_country = ""

        if effective_country and effective_country != "todos":
            proveedores = [p for p in proveedores if (p.get("region", "") or "").lower() == effective_country]
        elif region:
            proveedores = [p for p in proveedores if p.get("region", "") == region]

        # Enriquecer con datos de demanda y ordenar si se pide (para el supervisor)
        demand_data: dict = {}
        if demand_order:
            try:
                from app.demand_algorithm import compute_demand
                demand_result = await compute_demand(session)
                demand_data = {
                    p["proveedor"]: p
                    for p in demand_result.get("by_provider", [])
                }
            except Exception:
                pass

        if demand_data:
            def _demand_sort_key(prov_entry: dict) -> float:
                dominio = str(prov_entry.get("dominio") or "")
                # Buscar coincidencia por dominio (exacta o parcial)
                d = demand_data.get(dominio)
                if d is None:
                    for k, v in demand_data.items():
                        if k and (k in dominio or dominio in k):
                            d = v
                            break
                return -(d["score"] if d else 0.0)

            proveedores = sorted(proveedores, key=_demand_sort_key)

            # Añadir score y demand_state a cada proveedor para que el supervisor pueda ver el estado
            for prov_entry in proveedores:
                dominio = str(prov_entry.get("dominio") or "")
                d = demand_data.get(dominio)
                if d is None:
                    for k, v in demand_data.items():
                        if k and (k in dominio or dominio in k):
                            d = v
                            break
                if d:
                    prov_entry["demand_score"] = d["score"]
                    prov_entry["demand_state"] = d["demand_state"]
                    prov_entry["dias_stock"] = d["dias_stock"]

        return {
            "proveedores": proveedores,
            "cantidad": len(proveedores),
            "country_filter": effective_country or "todos",
        }
    except Exception as e:
        return {"error": str(e)}, 400


@app.get("/links/ultima")
async def obtener_ultima_url_endpoint(session: AsyncSession = Depends(get_async_session)):
    """Obtiene la última URL añadida al sistema"""
    try:
        ultima = obtener_ultima_url() or None

        # Total "en sistema": preferimos el CSV si existe, y si no, fallback a BD (scraping_state).
        total_urls = 0
        try:
            if ultima and isinstance(ultima, dict) and (ultima.get("total_urls") is not None):
                total_urls = int(ultima.get("total_urls") or 0)
        except Exception:
            total_urls = 0

        if total_urls <= 0:
            total_urls = _count_urls_csv(URLS_CSV_PATH)

        if total_urls <= 0:
            try:
                total_urls = (
                    (await session.execute(select(func.count(EstadoScraping.id))))
                ).scalar() or 0
                total_urls = int(total_urls or 0)
            except Exception:
                total_urls = 0

        if ultima:
            # Garantizar que siempre venga total_urls
            return {**ultima, "total_urls": int(total_urls)}

        return {"url": None, "mensaje": "No hay URLs registradas", "total_urls": int(total_urls)}
    except Exception as e:
        return {"error": str(e)}, 400


@app.post("/links/deduplicar")
async def deduplicar_urls_endpoint(
    keep: str = Query(default="first"),
    apply: bool = Query(default=True),
    log_incidencias: bool = Query(default=True),
):
    """Deduplica urls.csv y (si se aplica) registra incidencias por cada URL duplicada eliminada."""
    try:
        result = deduplicar_urls_csv(keep=keep, apply=apply)

        if apply and log_incidencias and result.get("removed_by_url"):
            for url, removed_count in (result.get("removed_by_url") or {}).items():
                try:
                    await registrar_incidencia_url_eliminada(
                        url=url,
                        motivo=f"URL duplicada eliminada (dedup keep={keep})",
                        removed=int(removed_count or 0),
                        removed_urls=[url],
                        scraper_id="ui",
                        fuente="dedup",
                    )
                except Exception:
                    # No romper el endpoint por errores de logging
                    pass

        return {"exito": True, **result}
    except Exception as e:
        return {"exito": False, "error": str(e)}, 400


@app.get("/incidencias/urls")
async def obtener_incidencias_urls(limite: int = Query(default=200)):
    """Lista incidencias persistentes (URLs eliminadas automáticamente por error + 0 productos)."""
    try:
        return {"exito": True, **listar_incidencias_urls(limite=limite)}
    except Exception as e:
        return {"exito": False, "error": str(e)}, 400


@app.post("/links/preview")
async def preview_urls(
    base_url: str = Query(...),
    proveedor: str = Query(...),
    total_paginas: int = Query(...)
):
    """Genera un preview de las URLs que se crearían"""
    try:
        if total_paginas < 1:
            raise ValueError("total_paginas debe ser al menos 1")
        if not base_url.strip():
            raise ValueError("base_url no puede estar vacía")
        if not proveedor.strip():
            raise ValueError("proveedor no puede estar vacío")
            
        preview = obtener_urls_preview(base_url, proveedor, total_paginas)
        return preview
    except Exception as e:
        return {"error": str(e)}, 400


@app.post("/links/crear")
async def crear_y_guardar_links(
    base_url: str = Query(...),
    proveedor: str = Query(...),
    total_paginas: int = Query(...),
    descripcion: str = Query(default="Extrae todos los productos")
):
    """Crea y guarda los links en el archivo CSV"""
    try:
        if total_paginas < 1:
            raise ValueError("total_paginas debe ser al menos 1")
        if not base_url.strip():
            raise ValueError("base_url no puede estar vacía")
        if not proveedor.strip():
            raise ValueError("proveedor no puede estar vacío")
        
        # Generar las URLs
        urls = generar_urls(base_url, proveedor, total_paginas)
        
        # Guardarlas
        cantidad_guardada = guardar_urls(urls, descripcion)

        ks_log(
            "navegaciones",
            "Links creados y guardados",
            proveedor=proveedor,
            total_paginas=total_paginas,
            cantidad=cantidad_guardada,
            base_url=base_url,
        )
        
        return {
            "exito": True,
            "mensaje": f"Se añadieron {cantidad_guardada} URLs al archivo",
            "cantidad": cantidad_guardada,
            "proveedor": proveedor,
            "urls_generadas": urls
        }
    except Exception as e:
        return {"error": str(e), "exito": False}, 400


@app.post("/links/eliminar-ultimas")
async def eliminar_ultimas_urls_endpoint(
    cantidad: int = Query(default=1, ge=1, le=10000),
):
    """Elimina las últimas N URLs añadidas al sistema (urls.csv)."""
    try:
        result = eliminar_ultimas_urls(cantidad)
        ks_log(
            "navegaciones",
            "Eliminar últimas URLs",
            cantidad=cantidad,
            removed=result.get("removed", 0),
        )
        return {
            "exito": True,
            "mensaje": f"Eliminadas {result.get('removed', 0)} URLs",
            **result,
        }
    except Exception as e:
        return {"error": str(e), "exito": False}, 400


# Alias para evitar 404 por rutas antiguas
@app.post("/links/eliminar_ultimas")
async def eliminar_ultimas_urls_endpoint_alias(
    cantidad: int = Query(default=1, ge=1, le=10000),
):
    return await eliminar_ultimas_urls_endpoint(cantidad=cantidad)


@app.get("/links/ultimas")
async def obtener_ultimas_urls_endpoint(
    limite: int = Query(default=100, ge=1, le=500),
):
    """Devuelve las últimas N URLs del CSV (para inspección/borrado)."""
    try:
        data = obtener_ultimas_urls(limite)
        return {"exito": True, **data}
    except Exception as e:
        return {"error": str(e), "exito": False}, 400


class DeleteByIndicesRequest(BaseModel):
    indices: list[int]


@app.post("/links/eliminar-por-indices")
async def eliminar_urls_por_indices_endpoint(payload: DeleteByIndicesRequest):
    """Elimina URLs por índice absoluto del CSV (selectivo)."""
    try:
        result = eliminar_urls_por_indices(payload.indices)
        ks_log(
            "navegaciones",
            "Eliminar URLs por índices",
            indices=payload.indices,
            removed=result.get("removed", 0),
        )
        return {
            "exito": True,
            "mensaje": f"Eliminadas {result.get('removed', 0)} URLs",
            **result,
        }
    except Exception as e:
        return {"error": str(e), "exito": False}, 400


@app.get("/links/detectar-proveedor")
async def detectar_proveedor_endpoint(url: str = Query(...)):
    """Detecta el proveedor de una URL"""
    try:
        if not url.strip():
            raise ValueError("url no puede estar vacía")
        
        proveedor = detectar_proveedor_por_url(url)
        
        return {
            "url": url,
            "proveedor": proveedor,
            "detectado": proveedor is not None
        }
    except Exception as e:
        return {"error": str(e)}, 400


from fastapi import Body
@app.post("/admin/proveedores/editar")
async def api_editar_proveedor(
    payload: dict = Body(...),
    user: User = Depends(current_active_user)
):
    try:
        from links_manager import editar_proveedor
        dominio = payload.get("dominio")
        nombre = payload.get("nombre")
        logo_url = payload.get("logo_url")
        region = payload.get("region")
        sel_keys = ("sel_nombre", "sel_precio", "sel_imagen", "sel_precio_ficha", "sel_apartados", "sel_container")
        selectores = {k: payload[k] for k in sel_keys if payload.get(k)}

        if not dominio:
            raise HTTPException(status_code=400, detail="Falta el dominio")

        editar_proveedor(dominio, nombre=nombre, logo_url=logo_url, region=region,
                         selectores=selectores or None)
        return {"ok": True, "mensaje": "Proveedor actualizado correctamente"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/links/crear-proveedor")
async def crear_nuevo_proveedor(
    dominio: str = Query(...),
    nombre: str = Query(""),
    logo_url: str = Query(""),
    region: str = Query(""),
    tipo_paginador: str = Query("offset"),
    formato_paginador: str = Query(...),
    incremento: int = Query(20),
    inicio_en: int = Query(2),
    sel_precio: str = Query(""),
    sel_precio_ficha: str = Query(""),
    sel_nombre: str = Query(""),
    sel_imagen: str = Query(""),
    sel_apartados: str = Query(""),
    click_mas: str = Query(""),
):
    """Crea un nuevo proveedor con configuración básica"""
    try:
        from links_manager import crear_proveedor, editar_proveedor
        if not dominio.strip():
            raise ValueError("dominio no puede estar vacío")
        if not formato_paginador.strip():
            raise ValueError("formato_paginador no puede estar vacío")
        
        # Selectores: usar los proporcionados por el usuario o fallbacks genéricos
        selectores = {
            "nombre": sel_nombre.strip() if sel_nombre.strip() else ".product-title, .product-name, h2, a.product",
            "precio": sel_precio.strip() if sel_precio.strip() else ".product-price, .price, .current-price",
            "imagen": sel_imagen.strip() if sel_imagen.strip() else "img.product-image, img.thumbnail, img:first-of-type",
            "descripcion": ".product-desc, .description, p.summary",
            "rating": ".rating, .stars, .score"
        }

        # Selector de precio para ficha de producto (verificador)
        if sel_precio_ficha.strip():
            ficha_val = sel_precio_ficha.strip()
            if "," in ficha_val:
                selectores["precio_ficha"] = [s.strip() for s in ficha_val.split(",") if s.strip()]
            else:
                selectores["precio_ficha"] = ficha_val

        # Si el selector de precio tiene comas, convertir a lista
        if "," in selectores["precio"]:
            selectores["precio"] = [s.strip() for s in selectores["precio"].split(",") if s.strip()]

        # Apartados
        apartados_list = [s.strip() for s in sel_apartados.split(",") if s.strip()] if sel_apartados.strip() else [".product"]
        
        # Crear configuración del paginador
        paginador = {
            "tipo": tipo_paginador,
            "formato": formato_paginador,
            "incremento": incremento,
            "inicio_en": inicio_en
        }
        
        # Crear el proveedor
        proveedor_creado = crear_proveedor(
            dominio=dominio,
            selectores=selectores,
            paginador=paginador,
            scroll=True,
            click_mas=click_mas.strip() or None,
            apartados=apartados_list,
            region=region.strip() or None,
        )
        
        if nombre.strip() or logo_url.strip():
            editar_proveedor(proveedor_creado, nombre=nombre.strip(), logo_url=logo_url.strip())

        ks_log(
            "navegaciones",
            "Proveedor creado",
            dominio=dominio,
            proveedor=proveedor_creado,
            tipo_paginador=tipo_paginador,
        )
        
        return {
            "exito": True,
            "mensaje": f"Proveedor '{proveedor_creado}' creado correctamente",
            "proveedor": proveedor_creado,
            "selectores": selectores,
            "paginador": paginador
        }
    except Exception as e:
        return {"error": str(e), "exito": False}, 400


# ─── Importar descubrimiento desde app de escritorio ────────────────────────
@app.post("/links/importar-descubrimiento")
async def importar_descubrimiento(request: Request):
    """Importa proveedores y URLs descubiertas desde la app de escritorio Open Profit Discover.
    Espera un JSON con la estructura:
    {
      "providers": [
        {
          "name": "dominio.com",
          "url": "https://dominio.com",
          "selectors": { "nombre": "...", "precio": "...", ... },
          "pagination": { "tipo": "...", ... },
          "urls": [
            { "url": "https://...", "description": "..." },
            ...
          ]
        }
      ],
      "exported_at": "...",
      "app_version": "..."
    }
    """
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "JSON inválido", "exito": False}, status_code=400)

    providers = body.get("providers")
    if not providers or not isinstance(providers, list):
        return JSONResponse({"error": "Falta la lista 'providers'", "exito": False}, status_code=400)

    resultados = []
    total_urls = 0

    for prov in providers:
        nombre = (prov.get("name") or "").strip()
        url_base = (prov.get("url") or "").strip()
        selectores = prov.get("selectors") or {}
        paginacion = prov.get("pagination") or {}
        urls_list = prov.get("urls") or []

        if not nombre:
            resultados.append({"nombre": nombre, "error": "Nombre vacío", "exito": False})
            continue

        # Crear proveedor si no existe
        planes = cargar_planes()
        proveedor_existente = nombre.lower() in [p.lower() for p in planes.keys()]

        if not proveedor_existente:
            try:
                crear_proveedor(
                    dominio=nombre,
                    selectores=selectores,
                    paginador=paginacion,
                    scroll=True,
                    click_mas=None,
                    apartados=[selectores.get("container", ".product")]
                )
            except Exception as e:
                resultados.append({"nombre": nombre, "error": f"Error creando proveedor: {e}", "exito": False})
                continue

        # Guardar URLs
        if urls_list:
            urls_str = [u["url"] for u in urls_list if isinstance(u, dict) and u.get("url")]
            descripcion = f"Descubrimiento automático – {nombre}"
            try:
                n = guardar_urls(urls_str, descripcion)
                total_urls += n
            except Exception as e:
                resultados.append({"nombre": nombre, "error": f"Error guardando URLs: {e}", "exito": False})
                continue

        resultados.append({
            "nombre": nombre,
            "exito": True,
            "proveedor_nuevo": not proveedor_existente,
            "urls_importadas": len(urls_list),
        })

    # Deduplicar después de importar
    try:
        dedup = deduplicar_urls_csv(keep="first", apply=True)
    except Exception:
        dedup = {}

    ks_log("navegaciones", "Descubrimiento importado",
           providers=len(providers), total_urls=total_urls)

    return {
        "exito": True,
        "mensaje": f"Importados {len(providers)} proveedores, {total_urls} URLs",
        "resultados": resultados,
        "deduplicacion": dedup,
    }


@app.post("/links/add-urls-to-provider")
async def add_urls_to_provider(request: Request):
    """Añade URLs al catálogo de un proveedor existente.
    Útil para importar descubrimientos de KingStarDiscover manualmente.
    Body: { "domain": "carrefour.es", "urls": ["https://...", ...] }
    """
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "JSON inválido", "exito": False}, status_code=400)

    domain = (body.get("domain") or "").strip()
    urls_list = body.get("urls") or []

    if not domain:
        return JSONResponse({"error": "Falta 'domain'", "exito": False}, status_code=400)
    if not isinstance(urls_list, list) or not urls_list:
        return JSONResponse({"error": "Falta lista 'urls' no vacía", "exito": False}, status_code=400)

    urls_str = [u for u in urls_list if isinstance(u, str) and u.strip()]
    if not urls_str:
        return JSONResponse({"error": "Ninguna URL válida en la lista", "exito": False}, status_code=400)

    try:
        descripcion = f"KingStar Discover — {domain}"
        n = guardar_urls(urls_str, descripcion)
        try:
            dedup = deduplicar_urls_csv(keep="first", apply=True)
        except Exception:
            dedup = {}
        ks_log("navegaciones", "URLs añadidas al proveedor", domain=domain, cantidad=n)
        return {
            "exito": True,
            "mensaje": f"{n} URLs añadidas al catálogo para '{domain}'",
            "urls_añadidas": n,
            "deduplicacion": dedup,
        }
    except Exception as e:
        return JSONResponse({"error": str(e), "exito": False}, status_code=500)


@app.get("/logs")
async def get_logs(
    category: str = Query(default="todo"),
    limit: int = Query(default=300, ge=1, le=5000),
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
):
    """Devuelve logs para Settings → Logs.

    category soportadas (UI):
    - todo
    - navegaciones (antes: scraper_url)
    - comparaciones (antes: comparador)
    - revision
    - scraper_script
    - eliminados_productos
    - productos_guardados
    - productos_fbm
    - productos_fba
    - fallos_web

    Nota: la UI también puede reportar eventos al backend vía POST /logs/ui-event.
    """

    def _parse_dt(raw: str | None) -> datetime | None:
        if not raw:
            return None
        s = str(raw).strip()
        if not s:
            return None
        try:
            # Acepta YYYY-MM-DD o ISO completo (con o sin tz)
            dt = datetime.fromisoformat(s)
        except Exception:
            # Intento: si viene con 'Z' (JS), convertir a +00:00
            try:
                if s.endswith('Z'):
                    dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
                else:
                    return None
            except Exception:
                return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    start_dt = _parse_dt(start)
    end_dt = _parse_dt(end)

    category_norm = (category or "").strip().lower()
    if category_norm in {"all", "todos"}:
        category_norm = "todo"
    if category_norm in {"scraper", "scraper_url", "scrapper", "scrapper_url", "scrapper_de_url", "scrapper url", "scrapper de url"}:
        category_norm = "navegaciones"
    if category_norm in {"navegacion", "navegaciones"}:
        category_norm = "navegaciones"
    if category_norm in {"comparador", "comparadores", "comparacion", "comparaciones"}:
        category_norm = "comparaciones"
    if category_norm in {"guardados", "productos_guardados", "producto_guardado"}:
        category_norm = "productos_guardados"
    if category_norm in {"scraper_script", "scrapper_script", "script", "scrape_script"}:
        category_norm = "scraper_script"
    if category_norm in {"revision", "revisión", "review", "revision_diaria", "revision diaria"}:
        category_norm = "revision"

    allowed = {
        "todo",
        "navegaciones",
        "comparaciones",
        "revision",
        "scraper_script",
        "eliminados_productos",
        "productos_guardados",
        "productos_fbm",
        "productos_fba",
        "fallos_web",
    }
    if category_norm not in allowed:
        raise HTTPException(status_code=400, detail="Categoría inválida")

    include_cats: set[str] | None = None
    if category_norm == "todo":
        include_cats = None
    elif category_norm == "navegaciones":
        include_cats = {"navegaciones", "scraper_url"}
    elif category_norm == "comparaciones":
        include_cats = {"comparaciones", "comparador"}
    else:
        include_cats = {category_norm}

    log_dir = get_log_dir()
    ui_path = os.path.join(log_dir, UI_LOG_FILENAME)

    records: list[dict] = []

    # 1) Logs estructurados UI (JSONL)
    if os.path.exists(ui_path):
        raw_lines = tail_lines(ui_path, max_lines=min(8000, max(1000, limit * 10)))
        for line in raw_lines:
            line = (line or "").strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    continue
            except Exception:
                continue

            cat = str(obj.get("category") or "").strip().lower()
            if include_cats is not None and cat not in include_cats:
                continue

            if start_dt or end_dt:
                ts_raw = obj.get("ts")
                if not ts_raw:
                    continue
                ts_dt = _parse_dt(str(ts_raw))
                if not ts_dt:
                    continue
                if start_dt and ts_dt < start_dt:
                    continue
                if end_dt and ts_dt > end_dt:
                    continue

            records.append({
                "ts": obj.get("ts"),
                "level": obj.get("level"),
                "category": obj.get("category"),
                "message": obj.get("message"),
                "source": "backend",
                **{k: v for k, v in obj.items() if k not in {"ts", "level", "category", "message"}},
            })

    # 2) Logs de jobs (scrapers) como texto plano
    def _append_job_logs(prefix: str, job_category: str):
        try:
            if not os.path.isdir(log_dir):
                return

            rx = re.compile(r"^(?P<dt>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})\s+-\s+(?P<lvl>[A-Z]+)\s+-\s*(?P<msg>.*)$")

            def _is_noise(msg: str) -> bool:
                s = (msg or "").strip()
                if not s:
                    return True
                low = s.lower()
                # Filtrar líneas muy ruidosas (engine SQLAlchemy, SQL, transacciones)
                if "sqlalchemy.engine.engine" in low:
                    return True
                # Trozos de SQL multi-línea (suelen venir sin el "SELECT" al inicio)
                if low.startswith("where ") or low.startswith("from ") or low.startswith("and ") or low.startswith("or "):
                    return True
                if low.startswith("begin (implicit)"):
                    return True
                if low in {"commit", "rollback"}:
                    return True
                if low.startswith("insert into ") or low.startswith("select ") or low.startswith("delete from "):
                    return True
                if "[cached since" in low:
                    return True
                return False

            per_file_lines = max(40, min(120, limit // 4))
            files = [
                os.path.join(log_dir, name)
                for name in os.listdir(log_dir)
                if name.startswith(prefix) and name.endswith(".log")
            ]
            files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            for path in files[:2]:
                for ln in tail_lines(path, max_lines=per_file_lines):
                    line = (ln or "").strip()
                    if not line:
                        continue

                    ts_iso = None
                    level_val = None
                    msg = line

                    m = rx.match(line)
                    if m:
                        try:
                            dt = datetime.strptime(m.group("dt"), "%Y-%m-%d %H:%M:%S,%f")
                            ts_iso = dt.replace(tzinfo=timezone.utc).isoformat()
                        except Exception:
                            ts_iso = None
                        level_val = (m.group("lvl") or None)
                        msg = (m.group("msg") or "").strip()

                    if _is_noise(msg):
                        continue

                    records.append({
                        "ts": ts_iso,
                        "level": level_val,
                        "category": job_category,
                        "message": msg,
                        "source": "job",
                        "file": os.path.basename(path),
                    })
        except Exception:
            return

    if category_norm in {"todo", "navegaciones"}:
        _append_job_logs("scraper_job_", "navegaciones")
        _append_job_logs("amazon_job_", "navegaciones")

    # Mantener los últimos 'limit'
    if len(records) > limit:
        records = records[-limit:]

    return {
        "category": category_norm,
        "limit": limit,
        "records": records,
    }


class UiLogEvent(BaseModel):
    category: str
    message: str
    level: str | None = None
    fields: dict | None = None


@app.post("/logs/ui-event")
async def post_ui_log_event(event: UiLogEvent, request: Request):
    """Permite a la UI reportar eventos (p.ej. productos_guardados) al backend."""

    category_norm = (event.category or "").strip().lower()
    if category_norm in {"scraper", "scraper_url", "scrapper", "scrapper_url", "scrapper_de_url", "scrapper url", "scrapper de url"}:
        category_norm = "navegaciones"
    if category_norm in {"navegacion", "navegaciones"}:
        category_norm = "navegaciones"
    if category_norm in {"comparador", "comparadores", "comparacion", "comparaciones"}:
        category_norm = "comparaciones"
    if category_norm in {"guardados", "productos_guardados", "producto_guardado"}:
        category_norm = "productos_guardados"
    if category_norm in {"scraper_script", "scrapper_script", "script", "scrape_script"}:
        category_norm = "scraper_script"
    if category_norm in {"revision", "revisión", "review", "revision_diaria", "revision diaria"}:
        category_norm = "revision"

    allowed = {
        "navegaciones",
        "comparaciones",
        "revision",
        "scraper_script",
        "eliminados_productos",
        "productos_guardados",
        "productos_fbm",
        "productos_fba",
        "fallos_web",
    }
    if category_norm not in allowed:
        raise HTTPException(status_code=400, detail="Categoría inválida")

    fields = event.fields if isinstance(event.fields, dict) else {}
    try:
        client_ip = request.client.host if request.client else None
    except Exception:
        client_ip = None

    ks_log(
        category_norm,
        event.message,
        level=event.level or "INFO",
        source="frontend",
        client_ip=client_ip,
        **fields,
    )
    return {"ok": True}


# ============ NOTIFICACIONES ============

async def crear_notificacion(
    session: AsyncSession,
    tipo: str,
    titulo: str,
    mensaje: str,
    user_id: int,
    nivel: str = "warning",
    comparacion_id: int | None = None,
    datos_extra: dict | None = None,
) -> Notificacion:
    """Crea una notificación en la BD."""
    n = Notificacion(
        user_id=user_id,
        tipo=tipo,
        titulo=titulo,
        mensaje=mensaje,
        nivel=nivel,
        comparacion_id=comparacion_id,
        datos_extra=json.dumps(datos_extra, ensure_ascii=False) if datos_extra else None,
    )
    session.add(n)
    return n


@app.get("/notificaciones")
async def obtener_notificaciones(
    limit: int = Query(default=50, ge=1, le=200),
    solo_no_leidas: bool = Query(default=False),
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Devuelve las últimas notificaciones."""
    stmt = select(Notificacion).where(Notificacion.user_id == user.id).order_by(Notificacion.fecha.desc())
    if solo_no_leidas:
        stmt = stmt.where(Notificacion.leida == False)
    stmt = stmt.limit(limit)
    res = await session.execute(stmt)
    rows = res.scalars().all()

    # Contar no leídas aparte
    stmt_count = select(func.count(Notificacion.id)).where(Notificacion.user_id == user.id, Notificacion.leida == False)
    res_count = await session.execute(stmt_count)
    no_leidas = res_count.scalar() or 0

    return {
        "no_leidas": no_leidas,
        "total": len(rows),
        "notificaciones": [
            {
                "id": n.id,
                "tipo": n.tipo,
                "titulo": n.titulo,
                "mensaje": n.mensaje,
                "nivel": n.nivel,
                "leida": n.leida,
                "comparacion_id": n.comparacion_id,
                "datos_extra": json.loads(n.datos_extra) if n.datos_extra else None,
                "fecha": n.fecha.isoformat() if n.fecha else None,
            }
            for n in rows
        ],
    }


@app.post("/notificaciones/leer-todas")
async def marcar_todas_leidas(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Marca todas las notificaciones como leídas."""
    await session.execute(
        update(Notificacion).where(Notificacion.user_id == user.id, Notificacion.leida == False).values(leida=True)
    )
    await session.commit()
    return {"ok": True}


@app.post("/notificaciones/{notificacion_id}/leer")
async def marcar_leida(
    notificacion_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Marca una notificación específica como leída."""
    stmt = select(Notificacion).where(Notificacion.id == notificacion_id, Notificacion.user_id == user.id)
    res = await session.execute(stmt)
    n = res.scalar_one_or_none()
    if not n:
        raise HTTPException(status_code=404, detail="Notificación no encontrada")
    n.leida = True
    await session.commit()
    return {"ok": True}


@app.delete("/notificaciones/{notificacion_id}")
async def borrar_notificacion(
    notificacion_id: int,
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Borra una notificación específica."""
    stmt = select(Notificacion).where(Notificacion.id == notificacion_id, Notificacion.user_id == user.id)
    res = await session.execute(stmt)
    n = res.scalar_one_or_none()
    if not n:
        raise HTTPException(status_code=404, detail="Notificación no encontrada")
    await session.delete(n)
    await session.commit()
    return {"ok": True}


@app.delete("/notificaciones")
async def borrar_notificaciones(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Borra todas las notificaciones."""
    await session.execute(text(f"DELETE FROM notificaciones WHERE user_id = {user.id}"))
    await session.commit()
    return {"ok": True}


class WaitlistPayload(BaseModel):
    nombre: str
    email: str
    seller: str | None = None


@app.post("/waitlist")
async def waitlist_signup(
    payload: WaitlistPayload,
    session: AsyncSession = Depends(get_async_session),
):
    existing = await session.execute(select(WaitlistEntry).where(WaitlistEntry.email == payload.email))
    if existing.scalar_one_or_none():
        return {"ok": True, "duplicate": True}
    entry = WaitlistEntry(nombre=payload.nombre, email=payload.email, seller=payload.seller)
    session.add(entry)
    await session.commit()
    return {"ok": True, "duplicate": False}


@app.get("/admin/url-stats")
async def admin_url_stats(
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Estadísticas de URLs agrupadas por dominio para el panel backend."""
    if not (getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin"):
        raise HTTPException(status_code=403, detail="Solo admins")

    from urllib.parse import urlparse
    from collections import defaultdict
    from datetime import date

    # Leer CSV de URLs
    csv_path = os.path.join(os.path.dirname(__file__), "urls", "urls.csv")
    all_urls: list[str] = []
    try:
        with open(csv_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line:
                    all_urls.append(line.split(",")[0])
    except FileNotFoundError:
        pass

    total_urls = len(all_urls)

    # Contar por dominio desde el CSV
    domain_total: dict[str, int] = defaultdict(int)
    for url in all_urls:
        try:
            domain = urlparse(url).netloc.replace("www.", "")
        except Exception:
            domain = "desconocido"
        domain_total[domain] += 1

    # Estados de scraping desde la BD
    from datetime import time as dt_time
    today_start = datetime.combine(date.today(), dt_time.min)
    completed_today_res = await session.execute(
        select(func.count()).where(
            EstadoScraping.estado == "completado",
            EstadoScraping.fecha >= today_start,
        )
    )
    completed_today = completed_today_res.scalar() or 0

    # Errores por dominio
    error_rows = await session.execute(
        select(EstadoScraping.url, EstadoScraping.error).where(
            EstadoScraping.estado == "fallido"
        )
    )
    domain_errors: dict[str, int] = defaultdict(int)
    domain_last_error: dict[str, str] = {}
    for row in error_rows.all():
        try:
            domain = urlparse(row.url).netloc.replace("www.", "")
        except Exception:
            domain = "desconocido"
        domain_errors[domain] += 1
        if row.error:
            domain_last_error[domain] = row.error

    # URLs completadas por dominio
    completed_rows = await session.execute(
        select(EstadoScraping.url, EstadoScraping.fecha).where(
            EstadoScraping.estado == "completado"
        )
    )
    domain_processed: dict[str, int] = defaultdict(int)
    domain_last_url: dict[str, str] = {}
    for row in completed_rows.all():
        try:
            domain = urlparse(row.url).netloc.replace("www.", "")
        except Exception:
            domain = "desconocido"
        domain_processed[domain] += 1
        domain_last_url[domain] = row.url

    # Progreso global
    progress_row = (
        await session.execute(
            select(ScraperUrlsProgress).where(ScraperUrlsProgress.key == "general")
        )
    ).scalar_one_or_none()

    vueltas = int(progress_row.vuelta_actual or 0) if progress_row else 0
    last_url_global = progress_row.last_url if progress_row else None

    # Workers activos (devices online)
    from app.routers.worker_devices import _local_device_sql_filter, _is_online
    from sqlalchemy import or_ as sql_or
    from app.models import WorkerDevice
    devices_res = await session.execute(
        select(WorkerDevice).where(
            sql_or(WorkerDevice.synced_at.is_not(None), _local_device_sql_filter())
        )
    )
    devices = devices_res.scalars().all()
    workers_active = sum(1 for d in devices if _is_online(d.last_seen))

    all_domains = set(domain_total) | set(domain_errors)
    providers = [
        {
            "domain": domain,
            "total": domain_total.get(domain, 0),
            "processed": domain_processed.get(domain, 0),
            "pending": max(0, domain_total.get(domain, 0) - domain_processed.get(domain, 0)),
            "errors": domain_errors.get(domain, 0),
            "workers": workers_active if domain_total.get(domain, 0) > 0 else 0,
            "avg_time_ms": None,
            "urls_per_min": None,
            "last_url": domain_last_url.get(domain) or domain_last_error.get(domain, ""),
        }
        for domain in sorted(all_domains)
    ]

    errors_total = sum(domain_errors.values())

    return {
        "total_urls": total_urls,
        "completed_today": completed_today,
        "workers_active": workers_active,
        "vueltas": vueltas,
        "urls_per_min": None,
        "errors_total": errors_total,
        "providers": providers,
        "workers_detail": [],
        "last_url": last_url_global,
    }


@app.get("/admin/provider-stats")
async def admin_provider_stats(
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Estadísticas de productos por proveedor para el panel."""
    if not (getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin"):
        raise HTTPException(status_code=403, detail="Solo admins")

    from sqlalchemy import case, literal_column
    from datetime import timedelta

    now = datetime.utcnow()
    h24 = now - timedelta(hours=24)
    d7 = now - timedelta(days=7)
    d30 = now - timedelta(days=30)

    rows = (await session.execute(
        select(
            ProductoScrapeado.proveedor,
            func.count(ProductoScrapeado.id).label("total"),
            func.count(case((ProductoScrapeado.fecha_scraping >= h24, ProductoScrapeado.id))).label("nuevos_24h"),
            func.count(case((ProductoScrapeado.fecha_scraping >= d7, ProductoScrapeado.id))).label("nuevos_7d"),
            func.count(case((ProductoScrapeado.fecha_scraping >= d30, ProductoScrapeado.id))).label("nuevos_30d"),
            func.min(ProductoScrapeado.precio_proveedor).label("precio_min"),
            func.max(ProductoScrapeado.precio_proveedor).label("precio_max"),
            func.avg(ProductoScrapeado.precio_proveedor).label("precio_medio"),
            func.max(ProductoScrapeado.fecha_scraping).label("ultimo_scraping"),
        ).group_by(ProductoScrapeado.proveedor)
    )).all()

    proveedores = list({r.proveedor for r in rows})

    comp_rows = (await session.execute(
        select(
            ProductoScrapeado.proveedor,
            func.count(ComparacionAmazon.id).label("comparaciones"),
            func.count(case((ComparacionAmazon.rentable == "si", ComparacionAmazon.id))).label("rentables"),
        )
        .join(ComparacionAmazon, ComparacionAmazon.producto_id == ProductoScrapeado.id, isouter=True)
        .where(ProductoScrapeado.proveedor.in_(proveedores))
        .group_by(ProductoScrapeado.proveedor)
    )).all()
    comp_map = {r.proveedor: {"comparaciones": r.comparaciones, "rentables": r.rentables} for r in comp_rows}

    result = []
    for r in sorted(rows, key=lambda x: x.total, reverse=True):
        cm = comp_map.get(r.proveedor, {"comparaciones": 0, "rentables": 0})
        last = r.ultimo_scraping.isoformat() if r.ultimo_scraping else None
        result.append({
            "proveedor": r.proveedor,
            "total": r.total,
            "nuevos_24h": r.nuevos_24h,
            "nuevos_7d": r.nuevos_7d,
            "nuevos_30d": r.nuevos_30d,
            "precio_min": round(float(r.precio_min), 2) if r.precio_min is not None else None,
            "precio_max": round(float(r.precio_max), 2) if r.precio_max is not None else None,
            "precio_medio": round(float(r.precio_medio), 2) if r.precio_medio is not None else None,
            "comparaciones": cm["comparaciones"],
            "rentables": cm["rentables"],
            "tasa_rentabilidad": round(cm["rentables"] / cm["comparaciones"] * 100, 1) if cm["comparaciones"] > 0 else 0,
            "ultimo_scraping": last,
        })

    totales = {
        "productos": sum(r["total"] for r in result),
        "nuevos_24h": sum(r["nuevos_24h"] for r in result),
        "nuevos_7d": sum(r["nuevos_7d"] for r in result),
        "comparaciones": sum(r["comparaciones"] for r in result),
        "rentables": sum(r["rentables"] for r in result),
    }
    return {"proveedores": result, "totales": totales}


@app.get("/admin/provider-products")
async def admin_provider_products(
    proveedor: str = Query(...),
    limite: int = Query(default=10, le=100),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Últimos productos scrapeados de un proveedor concreto."""
    if not (getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin"):
        raise HTTPException(status_code=403, detail="Solo admins")

    rows = (await session.execute(
        select(ProductoScrapeado)
        .where(ProductoScrapeado.proveedor == proveedor)
        .order_by(ProductoScrapeado.fecha_scraping.desc())
        .limit(limite)
    )).scalars().all()

    return {
        "productos": [
            {
                "id": r.id,
                "nombre": r.nombre,
                "precio_proveedor": round(float(r.precio_proveedor), 2) if r.precio_proveedor is not None else None,
                "url_proveedor": r.url_proveedor,
                "fecha_scraping": r.fecha_scraping.isoformat() if r.fecha_scraping else None,
                "estado": r.estado,
            }
            for r in rows
        ]
    }


@app.get("/admin/url-errors")
async def admin_url_errors(
    domain: str = Query(default=""),
    limite: int = Query(default=100, le=500),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Errores de scraping detallados, opcionalmente filtrados por dominio."""
    if not (getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin"):
        raise HTTPException(status_code=403, detail="Solo admins")

    from urllib.parse import urlparse

    q = select(EstadoScraping).where(EstadoScraping.estado == "fallido").order_by(EstadoScraping.fecha.desc()).limit(limite * 3)
    rows = (await session.execute(q)).scalars().all()

    result = []
    for row in rows:
        try:
            d = urlparse(row.url).netloc.replace("www.", "")
        except Exception:
            d = "desconocido"
        if domain and d != domain:
            continue
        result.append({
            "url": row.url,
            "domain": d,
            "error": row.error or "",
            "fecha": row.fecha.isoformat() if row.fecha else None,
        })
        if len(result) >= limite:
            break

    return {"errors": result, "total": len(result)}


@app.get("/admin/waitlist")
async def admin_waitlist(
    session: AsyncSession = Depends(get_async_session),
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Solo admins")
    res = await session.execute(select(WaitlistEntry).order_by(WaitlistEntry.created_at.desc()))
    entries = res.scalars().all()
    return {
        "total": len(entries),
        "entries": [
            {"id": e.id, "nombre": e.nombre, "email": e.email, "seller": e.seller, "created_at": e.created_at.isoformat()}
            for e in entries
        ],
    }


# ── Generador de scripts de scraping con IA ──────────────────────────────────
_SCRAPER_SCRIPT_SYSTEM_PROMPT = """Eres un experto en web scraping con Python. Tu tarea es generar un script de scraping de productos para una tienda online.

El script DEBE:
1. Recibir la URL como sys.argv[1]
2. Imprimir por stdout un JSON con lista de productos: [{"nombre": ..., "precio": ..., "imagen": ..., "url": ...}, ...]
3. Seguir exactamente este esquema de CUATRO fases (en orden, parar en la primera que produzca >= 3 productos completos):

== FASE 0 — Scrapling StealthyFetcher (HTTP stealth, sin navegador, MÁS BARATO) ==
Usa StealthyFetcher para sitios con anti-bot básico que NO requieren JS para renderizar productos.
Ideal para: MediaMarkt, tiendas con SSR.
  from scrapling.fetchers import StealthyFetcher
  page = StealthyFetcher.fetch(url, timeout=25000)
  if page.status == 200:
      for cont in page.css("SELECTOR_CONTENEDOR"):
          nombre = cont.css("SELECTOR_NOMBRE")[0].text.strip()
          precio = cont.css("SELECTOR_PRECIO")[0].text.strip()
          imagen = cont.css("img")[0].attrib.get("src","")
          href = cont.css("a[href]")[0].attrib.get("href","")
          if href and not href.startswith("http"): href = urljoin(url, href)
          productos.append({"nombre": nombre, "precio": precio, "imagen": imagen, "url": href})
# requirements: scrapling

== FASE 1 — requests + BeautifulSoup (HTTP puro, sin anti-bot, MÁS SIMPLE) ==
Solo para sitios sin protección anti-bot y sin JS obligatorio.
  import requests; from bs4 import BeautifulSoup
  resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
  soup = BeautifulSoup(resp.text, "html.parser")
# requirements: requests, beautifulsoup4

== FASE 2 — Scrapling DynamicFetcher (Playwright gestionado por Scrapling, CARO) ==
Usa DynamicFetcher para sitios que renderizan productos con JavaScript (SPA/React).
Ideal para: PCComponentes, tiendas React/Vue. IMPORTANTE: lanza un navegador real, es costoso.
  from scrapling.fetchers import DynamicFetcher
  page = DynamicFetcher.fetch(url, timeout=35000)
  for cont in page.css("SELECTOR_CONTENEDOR"):
      nombre = cont.css("SELECTOR_NOMBRE")[0].text.strip()
      precio = cont.css("SELECTOR_PRECIO")[0].text.strip()
      imagen = cont.css("img")[0].attrib.get("src","")
      href = cont.css("a[href]")[0].attrib.get("href","")
      if href and not href.startswith("http"): href = urljoin(url, href)
      productos.append({"nombre": nombre, "precio": precio, "imagen": imagen, "url": href})
# requirements: scrapling, playwright

== FASE 3 — Playwright directo con stealth (navegador completo, ÚLTIMO RECURSO) ==
Solo si las fases 0-2 fallan o el sitio tiene anti-bot muy agresivo (Cloudflare, etc.).
  from playwright.sync_api import sync_playwright
  with sync_playwright() as pw:
      browser = pw.chromium.launch(headless=True)
      ctx = browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
      page = ctx.new_page()
      page.goto(url, timeout=40000, wait_until="domcontentloaded")
      page.wait_for_timeout(2000)
      for item in page.query_selector_all("SELECTOR_CONTENEDOR"):
          ...
      browser.close()
# requirements: playwright

CRITERIO DE ÉXITO DE FASE: >= 3 productos con nombre, precio, imagen y url todos no vacíos.
Dentro de cada fase, si el selector principal no devuelve resultados, prueba variantes habituales de selectores antes de rendirte:
  - Contenedor: article, li[class*=product], div[class*=product], div[class*=item], div[class*=card]
  - Nombre: h1, h2, h3, [class*=name], [class*=title], [class*=product-name]
  - Precio: [class*=price], [class*=precio], span[data-price], strong
  - Imagen: img[src], img[data-src], img[data-lazy-src]
  - URL: a[href] (buscar el ancestro o descendiente más cercano con href)
Solo si ninguna variante produce resultados en esa fase, resetear productos=[] y pasar a la siguiente fase.

IMPORTANTE:
- El comentario `# requirements: paquete1, paquete2` al inicio del script lista los paquetes a instalar.
- Incluir SOLO los paquetes realmente usados en el script.
- El script debe manejar errores con try/except y devolver [] en caso de fallo total.
- Los campos de cada producto: nombre (str), precio (str con símbolo €), imagen (URL absoluta), url (URL absoluta del producto).
- Si imagen o href son relativos, usar urljoin para hacerlos absolutos.
- No uses print() para debug, solo el JSON final al final del script.
- El script se ejecuta en Python 3.10+.
- Elige las fases más baratas primero: si el sitio es SSR usa Fase 0 o 1. Si es SPA/React usa Fase 2. Solo usa Fase 3 como último recurso.

Devuelve SOLO el código Python del script, sin explicaciones ni markdown.
"""


class GenerarScriptIn(BaseModel):
    url: str = Field(min_length=4, description="URL de ejemplo de la tienda")
    html_muestra: str = Field(default="", description="HTML parcial de la página (primeros 8000 chars)")
    dominio: str = Field(default="", description="Dominio de la tienda (ej: mediamarkt.es)")
    notas: str = Field(default="", description="Observaciones adicionales (selectores conocidos, paginación, etc.)")


@app.post("/admin/ia/generar-scraper-script")
async def generar_scraper_script_ia(
    payload: GenerarScriptIn,
    user: User = Depends(fastapi_users.current_user(active=True)),
):
    """Genera un script Python de scraping usando la IA, con Scrapling como fase 0."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Solo admins")

    openai_key = getattr(settings, "openai_api_key", None)
    if not openai_key:
        raise HTTPException(status_code=503, detail="OPENAI_API_KEY no configurada en el servidor")

    from urllib.parse import urlparse
    dominio = payload.dominio.strip() or urlparse(payload.url).netloc.replace("www.", "")
    html_muestra = payload.html_muestra[:8000] if payload.html_muestra else ""

    user_content = f"Genera un script de scraping para la tienda: {dominio}\nURL de ejemplo: {payload.url}\n"
    if html_muestra:
        user_content += f"\nHTML (muestra):\n{html_muestra}\n"
    if payload.notas:
        user_content += f"\nNotas adicionales: {payload.notas}\n"
    user_content += "\nRecuerda: 4 fases en orden — FASE 0 StealthyFetcher, FASE 1 requests+BS4, FASE 2 DynamicFetcher (SPA/React), FASE 3 Playwright directo (último recurso)."

    try:
        import httpx
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {openai_key}", "Content-Type": "application/json"},
                json={
                    "model": "gpt-4o-mini",
                    "messages": [
                        {"role": "system", "content": _SCRAPER_SCRIPT_SYSTEM_PROMPT},
                        {"role": "user", "content": user_content},
                    ],
                    "temperature": 0.2,
                    "max_tokens": 2000,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            script = data["choices"][0]["message"]["content"].strip()
            # Limpiar markdown si la IA lo añade
            if script.startswith("```"):
                lines = script.splitlines()
                script = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
            return {"ok": True, "script": script, "dominio": dominio}
    except httpx.HTTPStatusError as e:
        raise HTTPException(status_code=502, detail=f"Error OpenAI: {e.response.status_code} {e.response.text[:200]}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generando script: {str(e)}")


if _frontend_dir is not None:
    app.mount("/", FrontendStaticFiles(directory=str(_frontend_dir), html=True), name="frontend")