"""
Algoritmo de demanda para scraping inteligente.

Combina señales de consumo de usuarios, stock disponible, tasa de rentabilidad
y urgencia por proveedor para calcular la prioridad de scraping óptima.

Señales que usa:
  - UserProductView: cuántos productos ve cada usuario y con qué frecuencia
  - ComparacionAmazon: cuántos rentables hay por proveedor
  - ComparacionFBA/FBM: cuántos ya fueron consumidos (movidos a listas)
  - ProductoScrapeado: descubrimiento por proveedor y velocidad
  - EstadoScraping: progreso de URLs (completadas / total)
  - MetricasMonitorizacion: histórico de rendimiento

Salidas:
  - score_prioridad por proveedor (0-100): cuánto urge scrappear ese proveedor
  - n_workers_sugeridos: cuántos workers normales dedicar a cada proveedor
  - dias_stock: cuántos días de stock de productos rentables quedan al ritmo actual
  - demand_state: "critica" | "baja" | "normal" | "abundante"
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


_DEMAND_CACHE: dict[str, Any] = {}
_DEMAND_CACHE_TS: datetime | None = None
_DEMAND_CACHE_TTL_S = 120  # 2 minutos de caché


def _now() -> datetime:
    return datetime.utcnow()


async def compute_demand(session: AsyncSession, *, force: bool = False) -> dict[str, Any]:
    """Calcula el estado de demanda global y por proveedor.

    Retorna un dict con:
      global:        resumen global
      by_provider:   lista ordenada por prioridad descendente
      updated_at:    timestamp del cálculo
    """
    global _DEMAND_CACHE, _DEMAND_CACHE_TS
    if (
        not force
        and _DEMAND_CACHE_TS is not None
        and (_now() - _DEMAND_CACHE_TS).total_seconds() < _DEMAND_CACHE_TTL_S
    ):
        return _DEMAND_CACHE

    from app.models import (
        ComparacionAmazon,
        ComparacionFBA,
        ComparacionFBM,
        ProductoScrapeado,
        UserProductView,
        ProductoIgnoradoUsuario,
        MetricasMonitorizacion,
    )

    now = _now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    window_7d = now - timedelta(days=7)
    window_24h = now - timedelta(hours=24)
    window_1h = now - timedelta(hours=1)

    # ── 1. Usuarios activos ─────────────────────────────────────────────────
    # Usuarios con actividad en las últimas 24h (vieron al menos 1 producto)
    active_users_24h_rows = (await session.execute(
        select(func.count(func.distinct(UserProductView.user_id)))
        .where(UserProductView.last_seen >= window_24h)
    )).scalar() or 0

    active_users_1h_rows = (await session.execute(
        select(func.count(func.distinct(UserProductView.user_id)))
        .where(UserProductView.last_seen >= window_1h)
    )).scalar() or 0

    # Velocidad de consumo global: productos vistos en últimas 24h
    views_24h = (await session.execute(
        select(func.count(UserProductView.id))
        .where(UserProductView.last_seen >= window_24h)
    )).scalar() or 0

    views_1h = (await session.execute(
        select(func.count(UserProductView.id))
        .where(UserProductView.last_seen >= window_1h)
    )).scalar() or 0

    # Velocidad de consumo en productos/hora (media ponderada 1h y 24h)
    consume_rate_per_hour = max(
        float(views_1h),
        float(views_24h) / 24.0,
    )

    # ── 2. Stock disponible de comparaciones rentables ──────────────────────
    # Sub-queries: comparaciones ya movidas a listas FBA/FBM
    subq_fba = select(ComparacionFBA.comparacion_id)
    subq_fbm = select(ComparacionFBM.comparacion_id)

    # Rentables no consumidas (no están en listas) y no ignoradas
    available_total = (await session.execute(
        select(func.count(ComparacionAmazon.id))
        .where(
            ComparacionAmazon.rentable != "no",
            ~ComparacionAmazon.id.in_(subq_fba),
            ~ComparacionAmazon.id.in_(subq_fbm),
        )
    )).scalar() or 0

    # ── 3. Por proveedor ────────────────────────────────────────────────────

    # a) Rentables disponibles por proveedor
    rent_rows = (await session.execute(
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
    rentables_by_prov: dict[str, int] = {r.proveedor: r.cnt for r in rent_rows}

    # b) Rentables creadas en las últimas 24h (velocidad de producción)
    rent_24h_rows = (await session.execute(
        select(
            ProductoScrapeado.proveedor,
            func.count(ComparacionAmazon.id).label("cnt"),
        )
        .join(ProductoScrapeado, ProductoScrapeado.id == ComparacionAmazon.producto_id)
        .where(
            ComparacionAmazon.rentable != "no",
            ComparacionAmazon.fecha_creacion >= window_24h,
        )
        .group_by(ProductoScrapeado.proveedor)
    )).all()
    rentables_24h_by_prov: dict[str, int] = {r.proveedor: r.cnt for r in rent_24h_rows}

    # c) Consumo (vistas) por proveedor últimas 24h
    views_prov_rows = (await session.execute(
        select(
            UserProductView.proveedor,
            func.count(UserProductView.id).label("cnt"),
        )
        .where(UserProductView.last_seen >= window_24h)
        .group_by(UserProductView.proveedor)
    )).all()
    views_24h_by_prov: dict[str, int] = {r.proveedor: r.cnt for r in views_prov_rows}

    # d) Consumo por proveedor en los últimos 7 días (para tendencia)
    views_7d_prov_rows = (await session.execute(
        select(
            UserProductView.proveedor,
            func.count(UserProductView.id).label("cnt"),
        )
        .where(UserProductView.last_seen >= window_7d)
        .group_by(UserProductView.proveedor)
    )).all()
    views_7d_by_prov: dict[str, int] = {r.proveedor: r.cnt for r in views_7d_prov_rows}

    # e) Total de productos scrapeados por proveedor
    total_scrap_rows = (await session.execute(
        select(
            ProductoScrapeado.proveedor,
            func.count(ProductoScrapeado.id).label("cnt"),
        ).group_by(ProductoScrapeado.proveedor)
    )).all()
    total_scraped_by_prov: dict[str, int] = {r.proveedor: r.cnt for r in total_scrap_rows}

    # f) Productos scrapeados hoy (velocidad de descubrimiento)
    scraped_today_rows = (await session.execute(
        select(
            ProductoScrapeado.proveedor,
            func.count(ProductoScrapeado.id).label("cnt"),
        )
        .where(ProductoScrapeado.created_at >= today_start)
        .group_by(ProductoScrapeado.proveedor)
    )).all()
    scraped_today_by_prov: dict[str, int] = {r.proveedor: r.cnt for r in scraped_today_rows}

    # g) Histórico de rendimiento: tasa_exito_comparacion promedio (últimas 24h de métricas)
    hist_rows = (await session.execute(
        select(MetricasMonitorizacion.tasa_exito_comparacion)
        .where(MetricasMonitorizacion.timestamp >= window_24h)
        .order_by(MetricasMonitorizacion.timestamp.desc())
        .limit(20)
    )).scalars().all()
    avg_hit_rate = float(sum(h for h in hist_rows if h is not None) / max(1, len(hist_rows))) if hist_rows else 5.0

    # ── 4. Calcular score por proveedor ─────────────────────────────────────
    all_provs = set(
        list(rentables_by_prov.keys())
        + list(views_24h_by_prov.keys())
        + list(total_scraped_by_prov.keys())
    )

    # Pre-cargar urgencia del plan diario para mezclar con urgencia en tiempo real.
    # Usamos compute_daily_plan (no get_cached_plan): si el cron de las 03:00 aún
    # no ha corrido, lo calcula ahora y lo cachea, en vez de devolver {} y dejar la
    # priorización dependiendo solo de la señal de tiempo real (inestable según hora).
    try:
        from app.daily_scraping_plan import compute_daily_plan, get_provider_urgency
        _plan = await compute_daily_plan(session)
        _daily_plan_urgency: dict[str, float] = get_provider_urgency(_plan)
    except Exception:
        _daily_plan_urgency = {}

    provider_stats: list[dict[str, Any]] = []
    for prov in all_provs:
        if not prov:
            continue

        stock = rentables_by_prov.get(prov, 0)
        prod_24h = rentables_24h_by_prov.get(prov, 0)  # rentables nuevas en 24h
        consumed_24h = views_24h_by_prov.get(prov, 0)
        consumed_7d = views_7d_by_prov.get(prov, 0)
        total_scraped = total_scraped_by_prov.get(prov, 0)
        scraped_today = scraped_today_by_prov.get(prov, 0)

        # Velocidad de consumo diaria (suavizada entre 24h y media semanal)
        weekly_daily_avg = consumed_7d / 7.0
        daily_consume = max(float(consumed_24h), weekly_daily_avg * 0.6)

        # Días de stock: cuántos días dura el stock actual al ritmo de consumo
        # Si produce más de lo que consume → stock creciente → baja urgencia
        net_daily = daily_consume - prod_24h  # consumo neto (consume - produce)
        if stock <= 0:
            # Sin stock rentable disponible: urgente, haya o no consumo.
            # (Antes, si el consumo era 0 esto caía en la rama net_daily<=0 y
            #  marcaba como "abundante" a proveedores con stock 0.)
            dias_stock = 0.0
        elif net_daily <= 0:
            # Producimos al menos tanto como se consume → el stock no decrece.
            dias_stock = 999.0
        else:
            dias_stock = stock / net_daily

        # Tasa de rentabilidad del proveedor: rentables / total_scraped
        hit_rate = (rentables_by_prov.get(prov, 0) / max(1, total_scraped)) * 100.0

        # Score de urgencia basado en días de stock:
        # 0 días → urgencia 100, 1 día → 80, 3 días → 50, 7 días → 20, ∞ → 0
        if dias_stock <= 0:
            urgency_score = 100.0
        elif dias_stock >= 30:
            urgency_score = 0.0
        else:
            urgency_score = 100.0 * math.exp(-0.15 * dias_stock)

        # Mezcla con la urgencia del plan diario (35% tiempo real + 65% plan)
        # El plan diario tiene más peso porque usa media 7d + objetivo de stock buffer,
        # evitando que picos de tráfico momentáneos distorsionen la distribución
        if prov in _daily_plan_urgency:
            plan_urg_score = _daily_plan_urgency[prov] * 100.0  # 0-100
            urgency_score = (urgency_score * 0.35) + (plan_urg_score * 0.65)

        # Score de valor: cuánto vale scrappear este proveedor
        # Considera la tasa de aciertos relativa al promedio global
        relative_hit = hit_rate / max(0.1, avg_hit_rate)
        value_score = min(100.0, 50.0 * relative_hit)

        # Score de actividad de usuarios: si los usuarios están mirando este proveedor activamente
        activity_score = min(100.0, (daily_consume / max(1.0, consume_rate_per_hour * 24.0)) * 100.0)

        # Score final ponderado:
        # 50% urgencia (stock agotándose) + 30% valor (tasa rentabilidad) + 20% actividad usuarios
        score = (urgency_score * 0.50) + (value_score * 0.30) + (activity_score * 0.20)
        score = max(0.0, min(100.0, score))

        # Estado de demanda
        if dias_stock <= 0.5:
            demand_state = "critica"
        elif dias_stock <= 2:
            demand_state = "baja"
        elif dias_stock <= 7:
            demand_state = "normal"
        else:
            demand_state = "abundante"

        provider_stats.append({
            "proveedor": prov,
            "score": round(score, 1),
            "demand_state": demand_state,
            "dias_stock": round(min(dias_stock, 999.0), 1),
            "stock_rentables": stock,
            "rentables_24h": prod_24h,
            "consumed_24h": consumed_24h,
            "consumed_7d": consumed_7d,
            "daily_consume_rate": round(daily_consume, 2),
            "hit_rate_pct": round(hit_rate, 2),
            "total_scraped": total_scraped,
            "scraped_today": scraped_today,
            # sub-scores
            "urgency_score": round(urgency_score, 1),
            "value_score": round(value_score, 1),
            "activity_score": round(activity_score, 1),
            "plan_urgency": round(_daily_plan_urgency.get(prov, 0.0), 3),
        })

    # Ordenar por score descendente
    provider_stats.sort(key=lambda x: x["score"], reverse=True)

    # ── 5. Distribución de workers sugerida ─────────────────────────────────
    # Se calcula aquí pero los workers reales los asigna _apply_demand_to_workers
    total_score = sum(p["score"] for p in provider_stats) or 1.0
    for p in provider_stats:
        # Peso relativo de este proveedor (fracción del total)
        p["weight"] = round(p["score"] / total_score, 4)

    result: dict[str, Any] = {
        "updated_at": now.isoformat(),
        "global": {
            "active_users_1h": int(active_users_1h_rows),
            "active_users_24h": int(active_users_24h_rows),
            "consume_rate_per_hour": round(consume_rate_per_hour, 2),
            "views_24h": int(views_24h),
            "available_rentables": int(available_total),
            "avg_hit_rate_pct": round(avg_hit_rate, 2),
        },
        "by_provider": provider_stats,
    }

    _DEMAND_CACHE = result
    _DEMAND_CACHE_TS = now
    return result


def compute_provider_worker_distribution(
    demand: dict[str, Any],
    *,
    total_workers: int,
    min_per_active_prov: int = 1,
) -> list[tuple[str, int]]:
    """Dado el resultado de compute_demand y el total de workers disponibles,
    devuelve [(proveedor, n_workers)] ordenados por prioridad.

    Proveedores con demand_state='abundante' y score bajo quedan a 0.
    Al menos min_per_active_prov worker a cada proveedor con score > 0.
    """
    if total_workers <= 0:
        return []

    providers = [p for p in demand.get("by_provider", []) if p["score"] > 0]
    if not providers:
        return []

    # Quitar proveedores abundantes si hay muchos (reducir dispersión)
    critical = [p for p in providers if p["demand_state"] in {"critica", "baja"}]
    normal = [p for p in providers if p["demand_state"] == "normal"]
    abundant = [p for p in providers if p["demand_state"] == "abundante"]

    # Prioridad: siempre atendemos críticos y bajos, luego normal y abundante según capacidad
    active = list(critical) + list(normal)
    if len(active) == 0:
        active = list(abundant[:max(1, total_workers)])
    elif total_workers > len(active):
        # Hay capacidad sobrante → añadir algunos abundantes
        slots_left = total_workers - max(len(active), len(active) * min_per_active_prov)
        for p in abundant:
            if slots_left <= 0:
                break
            active.append(p)
            slots_left -= 1

    if not active:
        return []

    total_score = sum(p["score"] for p in active) or 1.0

    # Asignación proporcional con floor + reparto de restos
    raw = [(p["proveedor"], total_workers * p["score"] / total_score) for p in active]
    floored = [(name, int(v)) for name, v in raw]
    assigned = sum(v for _, v in floored)
    remainder = total_workers - assigned

    # Ordenar por la fracción decimal descendente para repartir restos
    fracs = sorted(
        [(name, raw_v - int(raw_v), int_v) for (name, raw_v), (_, int_v) in zip(raw, floored)],
        key=lambda x: x[1],
        reverse=True,
    )
    result_map: dict[str, int] = dict(floored)
    for i in range(remainder):
        result_map[fracs[i][0]] += 1

    # Garantizar mínimo
    for name in result_map:
        if result_map[name] < min_per_active_prov:
            result_map[name] = min_per_active_prov

    # Recortar al total máximo si el mínimo hizo que se pasara
    while sum(result_map.values()) > total_workers and len(result_map) > 1:
        # Quitar 1 al proveedor con menor score
        min_prov = min(result_map, key=lambda n: next(
            (p["score"] for p in active if p["proveedor"] == n), 0
        ))
        if result_map[min_prov] > 1:
            result_map[min_prov] -= 1
        else:
            break

    ordered = sorted(result_map.items(), key=lambda kv: next(
        (p["score"] for p in active if p["proveedor"] == kv[0]), 0
    ), reverse=True)
    return ordered


def invalidate_demand_cache() -> None:
    global _DEMAND_CACHE_TS
    _DEMAND_CACHE_TS = None
