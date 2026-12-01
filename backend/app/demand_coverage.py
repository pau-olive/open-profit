"""Cobertura de demanda y regulación de workers para Open-Profit.

Dos algoritmos complementarios al plan diario (`daily_scraping_plan.py`) y al
score de demanda (`demand_algorithm.py`):

1. compute_url_coverage()  → ¿cuántas URLs me faltan HOY para cubrir la demanda?
   Compara la quota diaria (URLs que hay que scrapear) con lo ya scrapeado y la
   PROYECCIÓN al ritmo actual. Marca `notificar=True` si no se llegará al objetivo.

2. recommend_worker_allocation() → ¿cuántos scrapers (normales) y cuántos
   comparadores (Amazon) debería tener corriendo, según la demanda de scraping,
   el backlog de comparación y cuántos workers activos hay?
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

# Umbral de backlog de comparación que se considera "presión máxima" (full)
BACKLOG_FULL_PRESSURE = 1000
# Suelo mínimo de scraping aunque la cobertura esté bien (mantener descubrimiento)
SCRAPING_FLOOR_FRACTION = 0.30
# Ventana (segundos) para considerar a un worker "activo" por su último heartbeat
WORKER_ONLINE_SECONDS = 90


def _now() -> datetime:
    return datetime.utcnow()


def _estado_cobertura(cobertura: float, objetivo: float) -> str:
    if objetivo <= 0:
        return "sin_objetivo"
    if cobertura >= 1.0:
        return "ok"
    if cobertura >= 0.8:
        return "riesgo"
    return "deficit"


async def compute_url_coverage(session: AsyncSession) -> dict[str, Any]:
    """Calcula el déficit de URLs respecto a la demanda diaria, con proyección.

    Por proveedor y global devuelve:
      urls_objetivo       quota diaria de URLs a scrapear (del plan diario)
      urls_hechas_hoy     URLs/productos scrapeados hoy (desde 00:00 UTC)
      pendientes_ahora    objetivo - hechas (lo que queda en bruto)
      ritmo_urls_h        velocidad de scraping (URLs/hora)
      proyeccion_fin_dia  hechas + ritmo · horas_restantes
      urls_faltantes      max(0, objetivo - proyeccion)  ← lo que NO se cubrirá
      cobertura_pct       proyeccion / objetivo (cap 100)
      estado              ok | riesgo | deficit | sin_objetivo
    """
    from app.daily_scraping_plan import compute_daily_plan
    from app.models import ProductoScrapeado

    plan = await compute_daily_plan(session)
    by_prov = {p["proveedor"]: p for p in plan.get("by_provider", [])}

    now = _now()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    horas_transcurridas = max(0.25, (now - day_start).total_seconds() / 3600.0)
    horas_restantes = max(0.0, 24.0 - horas_transcurridas)

    # URLs/productos scrapeados hoy por proveedor
    scraped_rows = (await session.execute(
        select(ProductoScrapeado.proveedor, func.count(ProductoScrapeado.id).label("cnt"))
        .where(ProductoScrapeado.created_at >= day_start)
        .group_by(ProductoScrapeado.proveedor)
    )).all()
    scraped_today: dict[str, int] = {r.proveedor: r.cnt for r in scraped_rows}

    # Ritmo global reciente (últimos 15 min ×4 = por hora); fallback a media del día
    scraped_15m = (await session.execute(
        select(func.count(ProductoScrapeado.id))
        .where(ProductoScrapeado.created_at >= now - timedelta(minutes=15))
    )).scalar() or 0
    total_hoy = sum(scraped_today.values())
    ritmo_global_h = float(scraped_15m) * 4.0
    if ritmo_global_h <= 0:
        ritmo_global_h = total_hoy / horas_transcurridas

    # Reparto del ritmo global entre proveedores proporcional a lo hecho hoy
    proveedores: list[dict[str, Any]] = []
    obj_total = hecho_total = proy_total = faltan_total = 0.0

    for prov, p in by_prov.items():
        objetivo = float(p.get("scrape_quota", 0))
        hechas = float(scraped_today.get(prov, 0))
        # Ritmo del proveedor: su media de hoy; si no tiene, parte proporcional del global
        ritmo_h = hechas / horas_transcurridas if hechas > 0 else (
            ritmo_global_h * (p.get("worker_weight", 0.0))
        )
        proyeccion = hechas + ritmo_h * horas_restantes
        faltan = max(0.0, objetivo - proyeccion)
        pendientes = max(0.0, objetivo - hechas)
        cobertura = min(1.0, proyeccion / objetivo) if objetivo > 0 else 1.0

        obj_total += objetivo
        hecho_total += hechas
        proy_total += proyeccion
        faltan_total += faltan

        proveedores.append({
            "proveedor": prov,
            "urls_objetivo": int(round(objetivo)),
            "urls_hechas_hoy": int(hechas),
            "pendientes_ahora": int(round(pendientes)),
            "ritmo_urls_h": round(ritmo_h, 1),
            "proyeccion_fin_dia": int(round(proyeccion)),
            "urls_faltantes": int(round(faltan)),
            "cobertura_pct": round(cobertura * 100, 1),
            "estado": _estado_cobertura(cobertura, objetivo),
            "urgency": p.get("urgency", 0.0),
        })

    # Ordena: primero los que más URLs faltan
    proveedores.sort(key=lambda x: x["urls_faltantes"], reverse=True)

    cobertura_global = min(1.0, proy_total / obj_total) if obj_total > 0 else 1.0
    estado_global = _estado_cobertura(cobertura_global, obj_total)
    proveedores_en_deficit = [p["proveedor"] for p in proveedores if p["estado"] in ("riesgo", "deficit")]

    return {
        "computed_at": now.isoformat(),
        "horas_restantes_jornada": round(horas_restantes, 1),
        "ritmo_global_urls_h": round(ritmo_global_h, 1),
        "global": {
            "urls_objetivo": int(round(obj_total)),
            "urls_hechas_hoy": int(round(hecho_total)),
            "proyeccion_fin_dia": int(round(proy_total)),
            "urls_faltantes": int(round(faltan_total)),
            "cobertura_pct": round(cobertura_global * 100, 1),
            "estado": estado_global,
            "proveedores_en_deficit": len(proveedores_en_deficit),
        },
        # El panel usa esto para mostrar/ocultar la notificación
        "notificar": estado_global in ("riesgo", "deficit") and obj_total > 0,
        "mensaje": (
            f"Faltan ~{int(round(faltan_total))} URLs por scrapear hoy para cubrir la demanda "
            f"({len(proveedores_en_deficit)} proveedor(es) en déficit)."
            if estado_global in ("riesgo", "deficit") and obj_total > 0
            else "Demanda de scraping cubierta al ritmo actual."
        ),
        "by_provider": proveedores,
    }


async def recommend_worker_allocation(session: AsyncSession) -> dict[str, Any]:
    """Recomienda cuántos scrapers normales y comparadores Amazon ejecutar.

    Regula según:
      • Presión de scraping  → déficit de cobertura de URLs (compute_url_coverage)
      • Presión de comparación → backlog de productos sin comparar + price-checks pendientes
      • Capacidad agregada de los workers ACTIVOS (CPU/RAM por heartbeat)
    """
    from app.capacity_utils import estimate_capacity_limits
    from app.models import (
        WorkerDevice, ProductoScrapeado, ComparacionAmazon, ComparacionPriceCheck,
    )

    now = _now()
    online_cutoff = now - timedelta(seconds=WORKER_ONLINE_SECONDS)

    # ── Workers activos y capacidad agregada ─────────────────────────────────
    devices = (await session.execute(
        select(WorkerDevice).where(
            WorkerDevice.enabled == True,  # noqa: E712
            WorkerDevice.last_seen.isnot(None),
            WorkerDevice.last_seen >= online_cutoff,
        )
    )).scalars().all()

    nmax_total = amax_total = 0
    amazon_weight = 1
    cur_normal = cur_amazon = 0
    por_worker: list[dict[str, Any]] = []

    for d in devices:
        ram_total = int(d.ram_total_mb or 0)
        ram_used = int(d.ram_used_mb or 0)
        ram_free = max(0, ram_total - ram_used) if ram_total else None
        cap = estimate_capacity_limits(
            cpu_cores=d.cpu_cores or None,
            ram_total_mb=ram_total or None,
            ram_free_mb=ram_free,
            autodetect=False,
        )
        nmax_total += cap["normal_max"]
        amax_total += cap["amazon_max"]
        amazon_weight = max(amazon_weight, cap.get("amazon_slot_weight", 1))

        mode = (d.mode or "off").lower()
        n_now = int(d.normal_concurrency or 0) if mode in ("normal", "both") else 0
        a_now = int(d.amazon_processes or 0) if mode in ("amazon", "both") else 0
        cur_normal += n_now
        cur_amazon += a_now
        por_worker.append({
            "id": d.id, "name": d.name, "mode": mode,
            "normal_actual": n_now, "amazon_actual": a_now,
            "normal_max": cap["normal_max"], "amazon_max": cap["amazon_max"],
        })

    n_active = len(devices)

    # ── Presión de scraping (déficit de cobertura) ───────────────────────────
    cobertura = await compute_url_coverage(session)
    cob_pct = cobertura["global"]["cobertura_pct"] / 100.0
    objetivo_urls = cobertura["global"]["urls_objetivo"]
    presion_scraping = max(0.0, 1.0 - cob_pct) if objetivo_urls > 0 else 0.0

    # ── Presión de comparación (backlog REAL y acotado) ──────────────────────
    # No usamos (total_productos − total_comparaciones): la mayoría de productos
    # se filtran y nunca generan comparación, así que esa resta no es un backlog.
    # Medimos el FLUJO pendiente: productos nuevos de 24h aún sin comparar +
    # comparaciones sin price-check + comparaciones con price-check caducado.
    h24 = now - timedelta(hours=24)
    nuevos_24h = (await session.execute(
        select(func.count(ProductoScrapeado.id)).where(ProductoScrapeado.created_at >= h24)
    )).scalar() or 0
    comparados_24h = (await session.execute(
        select(func.count(ComparacionAmazon.id)).where(ComparacionAmazon.fecha_creacion >= h24)
    )).scalar() or 0
    backlog_sin_comparar = max(0, int(nuevos_24h) - int(comparados_24h))

    subq_pc = select(ComparacionPriceCheck.comparacion_id)
    pendientes_precio = (await session.execute(
        select(func.count(ComparacionAmazon.id)).where(ComparacionAmazon.id.not_in(subq_pc))
    )).scalar() or 0
    # Comparaciones cuya verificación de precio ha caducado (> 3 días)
    stale_cut = now - timedelta(days=3)
    stale_precio = (await session.execute(
        select(func.count(ComparacionPriceCheck.comparacion_id))
        .where(ComparacionPriceCheck.last_checked_at < stale_cut)
    )).scalar() or 0

    backlog_total = backlog_sin_comparar + int(pendientes_precio) + int(stale_precio)
    presion_comparacion = min(1.0, backlog_total / float(BACKLOG_FULL_PRESSURE))

    # ── Recomendación ────────────────────────────────────────────────────────
    if n_active == 0:
        rec_normal = rec_amazon = 0
        motivo = "No hay workers activos. Enciende al menos uno (modo normal/amazon/both)."
    else:
        # Comparadores: proporcional al backlog. Si hay backlog, al menos 1.
        rec_amazon = round(amax_total * presion_comparacion)
        if backlog_total > 0:
            rec_amazon = max(1, rec_amazon)
        rec_amazon = min(rec_amazon, amax_total)

        # Scrapers: proporcional al déficit, con un suelo de descubrimiento.
        frac_normal = max(SCRAPING_FLOOR_FRACTION, presion_scraping)
        rec_normal = round(nmax_total * frac_normal)
        if objetivo_urls > 0:
            rec_normal = max(1, rec_normal)
        rec_normal = min(rec_normal, nmax_total)

        # Prioridad: sin comparación no hay rentabilidad → si el backlog es alto
        # y la cobertura de scraping ya va bien, desplaza esfuerzo a comparadores.
        if presion_comparacion > 0.7 and presion_scraping < 0.3:
            motivo = ("Backlog de comparación alto y scraping cubierto → prioriza comparadores Amazon.")
        elif presion_scraping > 0.7:
            motivo = ("Scraping por debajo de la demanda → sube scrapers normales para cubrir la quota.")
        else:
            motivo = "Carga equilibrada entre scraping y comparación según demanda actual."

    return {
        "computed_at": now.isoformat(),
        "workers_activos": n_active,
        "capacidad": {
            "scrapers_max_total": nmax_total,
            "comparadores_max_total": amax_total,
            "amazon_slot_weight": amazon_weight,
        },
        "demanda": {
            "presion_scraping": round(presion_scraping, 2),
            "presion_comparacion": round(presion_comparacion, 2),
            "cobertura_scraping_pct": cobertura["global"]["cobertura_pct"],
            "urls_faltantes": cobertura["global"]["urls_faltantes"],
            "backlog_sin_comparar": backlog_sin_comparar,
            "price_checks_pendientes": int(pendientes_precio),
            "price_checks_caducados": int(stale_precio),
            "backlog_total": int(backlog_total),
        },
        "recomendado": {
            "scrapers_normales": rec_normal,
            "comparadores_amazon": rec_amazon,
        },
        "actual": {
            "scrapers_normales": cur_normal,
            "comparadores_amazon": cur_amazon,
        },
        "ajuste": {
            "scrapers_normales": rec_normal - cur_normal,
            "comparadores_amazon": rec_amazon - cur_amazon,
        },
        "motivo": motivo,
        "por_worker": por_worker,
    }
