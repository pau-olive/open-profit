"""
Plan diario de scraping: cuántos productos rentables debe producir cada proveedor.

Lógica:
  1. Se ejecuta una vez al día (03:00 UTC) o al pedir /monitor/daily-plan?force=true
  2. Por cada proveedor calcula:
     - consume_rate_daily: media de los últimos 7 días de productos vistos/día
     - stock_actual: rentables disponibles sin consumir
     - target_stock_days: cuántos días de colchón queremos (default 3)
     - deficit: stock_actual - consume_rate_daily * target_stock_days
     - productos_needed: max(0, -deficit)  ← lo que falta para cubrir el colchón
     - scrape_quota: productos_needed / hit_rate  ← URLs que hay que scrappear
     - worker_weight: scrape_quota normalizado → proporción de workers
  3. Proveedores sin usuarios (nadie los mira) reciben un peso mínimo de mantenimiento
     para que no queden vacíos si algún día empiezan a usarse.
  4. El plan se guarda en memoria con TTL hasta el día siguiente y se expone via API.
  5. demand_algorithm.py lo importa para ajustar el score en tiempo real.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


# ── Configuración ────────────────────────────────────────────────────────────

# Cuántos días de colchón queremos tener por proveedor
TARGET_STOCK_DAYS: float = float(3)

# Peso mínimo para proveedores sin actividad (% del total de workers)
MIN_WEIGHT_NO_ACTIVITY: float = 0.02  # 2%

# Hit-rate mínimo asumido si no hay datos históricos
DEFAULT_HIT_RATE: float = 0.05  # 5%: de cada 100 scraped, 5 son rentables

# Umbral de "nadie mira" — si un proveedor tiene < N vistas/día en 7d, es inactivo
INACTIVE_THRESHOLD_VIEWS_DAY: float = 0.1


# ── Cache en memoria ─────────────────────────────────────────────────────────

_PLAN_CACHE: dict[str, Any] = {}
_PLAN_DATE: str | None = None    # "YYYY-MM-DD" del último cálculo


def _today_str() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d")


def _now() -> datetime:
    return datetime.utcnow()


def get_cached_plan() -> dict[str, Any] | None:
    """Devuelve el plan del día si está calculado, None si no."""
    if _PLAN_DATE == _today_str() and _PLAN_CACHE:
        return _PLAN_CACHE
    return None


def invalidate_plan() -> None:
    global _PLAN_DATE
    _PLAN_DATE = None


async def compute_daily_plan(
    session: AsyncSession,
    *,
    force: bool = False,
    target_stock_days: float = TARGET_STOCK_DAYS,
) -> dict[str, Any]:
    """Calcula (o devuelve cacheado) el plan diario de scraping.

    Retorna:
      date:         "YYYY-MM-DD"
      computed_at:  ISO timestamp
      global:       resumen global
      by_provider:  lista ordenada por scrape_quota descendente
    """
    global _PLAN_CACHE, _PLAN_DATE

    today = _today_str()
    if not force and _PLAN_DATE == today and _PLAN_CACHE:
        return _PLAN_CACHE

    from app.models import (
        ComparacionAmazon,
        ComparacionFBA,
        ComparacionFBM,
        ProductoScrapeado,
        UserProductView,
    )

    now = _now()
    window_30d = now - timedelta(days=30)
    window_7d = now - timedelta(days=7)
    window_24h = now - timedelta(hours=24)

    subq_fba = select(ComparacionFBA.comparacion_id)
    subq_fbm = select(ComparacionFBM.comparacion_id)

    # ── 1. Stock rentable disponible por proveedor ───────────────────────────
    stock_rows = (await session.execute(
        select(
            ProductoScrapeado.proveedor,
            func.count(ComparacionAmazon.id).label("cnt"),
        )
        .join(ProductoScrapeado, ProductoScrapeado.id == ComparacionAmazon.producto_id)
        .where(
            ComparacionAmazon.rentable != "no",
            ~ComparacionAmazon.id.in_(subq_fba),
            ~ComparacionAmazon.id.in_(subq_fbm),
        )
        .group_by(ProductoScrapeado.proveedor)
    )).all()
    stock_by_prov: dict[str, int] = {r.proveedor: r.cnt for r in stock_rows}

    # ── 2a. Consumo últimos 30 días (señal histórica base) ───────────────────
    views_30d_rows = (await session.execute(
        select(
            UserProductView.proveedor,
            func.count(UserProductView.id).label("cnt"),
        )
        .where(UserProductView.last_seen >= window_30d)
        .group_by(UserProductView.proveedor)
    )).all()
    views_30d_by_prov: dict[str, float] = {
        r.proveedor: r.cnt / 30.0 for r in views_30d_rows
    }

    # ── 2b. Consumo de usuarios últimos 7 días ───────────────────────────────
    views_7d_rows = (await session.execute(
        select(
            UserProductView.proveedor,
            func.count(UserProductView.id).label("cnt"),
        )
        .where(UserProductView.last_seen >= window_7d)
        .group_by(UserProductView.proveedor)
    )).all()
    views_7d_by_prov: dict[str, float] = {
        r.proveedor: r.cnt / 7.0 for r in views_7d_rows
    }

    # ── 3. Consumo últimas 24h (señal más reciente) ──────────────────────────
    views_24h_rows = (await session.execute(
        select(
            UserProductView.proveedor,
            func.count(UserProductView.id).label("cnt"),
        )
        .where(UserProductView.last_seen >= window_24h)
        .group_by(UserProductView.proveedor)
    )).all()
    views_24h_by_prov: dict[str, int] = {r.proveedor: r.cnt for r in views_24h_rows}

    # ── 4. Total productos scrapeados por proveedor (para hit-rate) ──────────
    total_scraped_rows = (await session.execute(
        select(
            ProductoScrapeado.proveedor,
            func.count(ProductoScrapeado.id).label("cnt"),
        ).group_by(ProductoScrapeado.proveedor)
    )).all()
    total_scraped_by_prov: dict[str, int] = {r.proveedor: r.cnt for r in total_scraped_rows}

    # ── 5. Total rentables por proveedor (para hit-rate) ─────────────────────
    total_rent_rows = (await session.execute(
        select(
            ProductoScrapeado.proveedor,
            func.count(ComparacionAmazon.id).label("cnt"),
        )
        .join(ProductoScrapeado, ProductoScrapeado.id == ComparacionAmazon.producto_id)
        .where(ComparacionAmazon.rentable != "no")
        .group_by(ProductoScrapeado.proveedor)
    )).all()
    total_rent_by_prov: dict[str, int] = {r.proveedor: r.cnt for r in total_rent_rows}

    # ── 6. Número de usuarios activos con actividad en 7d (señal de demanda) ─
    active_users_7d = (await session.execute(
        select(func.count(func.distinct(UserProductView.user_id)))
        .where(UserProductView.last_seen >= window_7d)
    )).scalar() or 0

    # ── 7. Calcular plan por proveedor ───────────────────────────────────────
    all_provs: set[str] = set(
        list(stock_by_prov.keys())
        + list(views_30d_by_prov.keys())
        + list(views_7d_by_prov.keys())
        + list(total_scraped_by_prov.keys())
    )

    provider_plans: list[dict[str, Any]] = []
    total_scrape_quota = 0.0

    for prov in all_provs:
        if not prov:
            continue

        stock = float(stock_by_prov.get(prov, 0))
        consume_30d = views_30d_by_prov.get(prov, 0.0)   # media diaria 30d
        consume_7d = views_7d_by_prov.get(prov, 0.0)     # media diaria 7d
        consume_24h = float(views_24h_by_prov.get(prov, 0))  # total ayer
        total_scraped = float(total_scraped_by_prov.get(prov, 0))
        total_rent = float(total_rent_by_prov.get(prov, 0))

        # Hit-rate: de cada producto scrapeado, cuántos acaban siendo rentables
        hit_rate = max(DEFAULT_HIT_RATE, total_rent / max(1.0, total_scraped))

        # Media ponderada con más peso al día anterior (más reciente),
        # pero sin perder el contexto histórico de 7d y 30d.
        # 24h → 50%  (lo que pasó ayer importa más)
        # 7d  → 35%  (tendencia reciente)
        # 30d → 15%  (base histórica de largo plazo)
        effective_daily_consume = (consume_24h * 0.50) + (consume_7d * 0.35) + (consume_30d * 0.15)

        # ¿Tiene actividad de usuarios?
        is_active = effective_daily_consume >= INACTIVE_THRESHOLD_VIEWS_DAY

        # Stock objetivo: N días de colchón al ritmo de consumo actual
        # Si nadie mira, queremos al menos 3 productos de stock mínimo de mantenimiento
        if is_active:
            target_stock = effective_daily_consume * target_stock_days
        else:
            target_stock = 3.0  # mantenimiento mínimo

        # Déficit: cuántos rentables faltan para llegar al objetivo
        deficit = target_stock - stock
        products_needed = max(0.0, deficit)

        # Cuántas URLs hay que scrappear para producir esos rentables
        scrape_quota = math.ceil(products_needed / hit_rate)

        # Urgency ratio: qué fracción del colchón objetivo está cubierta
        coverage = stock / max(1.0, target_stock)
        urgency = max(0.0, 1.0 - coverage)  # 0=bien cubierto, 1=vacío total

        provider_plans.append({
            "proveedor": prov,
            "stock_actual": int(stock),
            "target_stock": round(target_stock, 1),
            "deficit": round(deficit, 1),
            "products_needed": int(products_needed),
            "scrape_quota": int(scrape_quota),
            "hit_rate_pct": round(hit_rate * 100, 2),
            "daily_consume": round(effective_daily_consume, 2),
            "consume_24h": int(consume_24h),
            "consume_7d_avg": round(consume_7d, 2),
            "consume_30d_avg": round(consume_30d, 2),
            "is_active": is_active,
            "coverage": round(min(1.0, coverage), 3),
            "urgency": round(urgency, 3),
            # worker_weight se calcula después de normalizar
            "worker_weight": 0.0,
        })
        total_scrape_quota += scrape_quota

    # ── 8. Normalizar pesos de workers ───────────────────────────────────────
    # Proveedores inactivos reciben peso mínimo; el resto proporcional al quota
    active_plans = [p for p in provider_plans if p["is_active"] and p["scrape_quota"] > 0]
    inactive_plans = [p for p in provider_plans if not p["is_active"] or p["scrape_quota"] == 0]

    n_inactive = len(inactive_plans)
    # Reservar MIN_WEIGHT_NO_ACTIVITY por proveedor inactivo (como mínimo hay que seguir
    # scrapeándolos un poco para detectar nuevos productos rentables si aparecen)
    inactive_reserve = n_inactive * MIN_WEIGHT_NO_ACTIVITY
    active_budget = max(0.0, 1.0 - inactive_reserve)

    active_quota_total = sum(p["scrape_quota"] for p in active_plans) or 1.0
    for p in active_plans:
        p["worker_weight"] = round(active_budget * p["scrape_quota"] / active_quota_total, 4)
    for p in inactive_plans:
        p["worker_weight"] = round(MIN_WEIGHT_NO_ACTIVITY, 4)

    # Renormalizar al 1.0 exacto
    total_w = sum(p["worker_weight"] for p in provider_plans) or 1.0
    for p in provider_plans:
        p["worker_weight"] = round(p["worker_weight"] / total_w, 4)

    # Ordenar por urgency × scrape_quota descendente
    provider_plans.sort(
        key=lambda x: (x["urgency"] * (x["scrape_quota"] + 1), x["scrape_quota"]),
        reverse=True,
    )

    # ── 9. Resumen global ────────────────────────────────────────────────────
    total_stock = sum(p["stock_actual"] for p in provider_plans)
    total_needed = sum(p["products_needed"] for p in provider_plans)
    total_quota = sum(p["scrape_quota"] for p in provider_plans)
    fully_covered = sum(1 for p in provider_plans if p["coverage"] >= 1.0)
    critical_provs = sum(1 for p in provider_plans if p["urgency"] >= 0.7)
    low_provs = sum(1 for p in provider_plans if 0.3 <= p["urgency"] < 0.7)

    plan: dict[str, Any] = {
        "date": today,
        "computed_at": now.isoformat(),
        "config": {
            "target_stock_days": target_stock_days,
            "min_weight_inactive": MIN_WEIGHT_NO_ACTIVITY,
            "default_hit_rate_pct": DEFAULT_HIT_RATE * 100,
        },
        "global": {
            "active_users_7d": int(active_users_7d),
            "total_stock_rentables": int(total_stock),
            "total_products_needed": int(total_needed),
            "total_scrape_quota": int(total_quota),
            "providers_total": len(provider_plans),
            "providers_fully_covered": int(fully_covered),
            "providers_critical": int(critical_provs),
            "providers_low": int(low_provs),
            "providers_active": len(active_plans),
            "providers_inactive": len(inactive_plans),
        },
        "by_provider": provider_plans,
    }

    _PLAN_CACHE = plan
    _PLAN_DATE = today
    return plan


def get_provider_worker_weights(
    daily_plan: dict[str, Any] | None,
) -> dict[str, float]:
    """Extrae {proveedor: worker_weight} del plan diario.
    Si no hay plan, devuelve dict vacío (se usa distribución uniforme).
    """
    if not daily_plan:
        return {}
    return {
        p["proveedor"]: p["worker_weight"]
        for p in daily_plan.get("by_provider", [])
        if p["worker_weight"] > 0
    }


def get_provider_urgency(daily_plan: dict[str, Any] | None) -> dict[str, float]:
    """Extrae {proveedor: urgency} del plan diario (0=cubierto, 1=crítico)."""
    if not daily_plan:
        return {}
    return {
        p["proveedor"]: p["urgency"]
        for p in daily_plan.get("by_provider", [])
    }
