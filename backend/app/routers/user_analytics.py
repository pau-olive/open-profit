from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select, func, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_active_user
from app.database import get_async_session
from app.models import User, UserActivity, UserProductView, ComparacionAmazon, AccountingMovement

router = APIRouter(prefix="/analytics", tags=["analytics"])


def _is_admin(user: User) -> bool:
    return bool(getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin")


# ── Schemas ──────────────────────────────────────────────────────────────────

class TabEventIn(BaseModel):
    tab: str
    event_type: str  # "tab_visit" | "tab_leave"
    duration_s: Optional[int] = None


class ActionEventIn(BaseModel):
    action: str
    extra: Optional[dict] = None


class ProductViewIn(BaseModel):
    comparacion_id: int
    proveedor: Optional[str] = None


# ── Tracking endpoints (llamados desde el frontend del usuario) ───────────────

@router.post("/tab-event", status_code=204)
async def track_tab_event(
    payload: TabEventIn,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    ev = UserActivity(
        user_id=user.id,
        event_type=payload.event_type,
        tab=payload.tab,
        duration_s=payload.duration_s,
    )
    session.add(ev)
    await session.commit()


@router.post("/action", status_code=204)
async def track_action(
    payload: ActionEventIn,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    ev = UserActivity(
        user_id=user.id,
        event_type="action",
        action=payload.action,
        extra=json.dumps(payload.extra) if payload.extra else None,
    )
    session.add(ev)
    await session.commit()


@router.post("/product-view", status_code=204)
async def track_product_view(
    payload: ProductViewIn,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    res = await session.execute(
        select(UserProductView).where(
            UserProductView.user_id == user.id,
            UserProductView.comparacion_id == payload.comparacion_id,
        )
    )
    existing = res.scalar_one_or_none()
    if existing:
        existing.last_seen = datetime.utcnow()
        existing.view_count += 1
    else:
        session.add(UserProductView(
            user_id=user.id,
            comparacion_id=payload.comparacion_id,
            proveedor=payload.proveedor,
        ))
    await session.commit()


# ── Admin: detalle de un usuario ──────────────────────────────────────────────

@router.get("/user/{user_id}")
async def get_user_analytics(
    user_id: int,
    days: int = Query(default=30, ge=1, le=365),
    admin: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    if not _is_admin(admin):
        from fastapi import HTTPException, status
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Solo administrador")

    since = datetime.utcnow() - timedelta(days=days)

    # Tiempo por tab (suma duration_s de tab_leave)
    tab_time_res = await session.execute(
        select(UserActivity.tab, func.sum(UserActivity.duration_s).label("total_s"))
        .where(
            UserActivity.user_id == user_id,
            UserActivity.event_type == "tab_leave",
            UserActivity.ts >= since,
        )
        .group_by(UserActivity.tab)
        .order_by(func.sum(UserActivity.duration_s).desc())
    )
    tab_time = [{"tab": r.tab, "total_s": int(r.total_s or 0)} for r in tab_time_res]

    # Visitas por tab
    tab_visits_res = await session.execute(
        select(UserActivity.tab, func.count().label("visits"))
        .where(
            UserActivity.user_id == user_id,
            UserActivity.event_type == "tab_visit",
            UserActivity.ts >= since,
        )
        .group_by(UserActivity.tab)
        .order_by(func.count().desc())
    )
    tab_visits = [{"tab": r.tab, "visits": r.visits} for r in tab_visits_res]

    # Acciones críticas recientes
    actions_res = await session.execute(
        select(UserActivity)
        .where(
            UserActivity.user_id == user_id,
            UserActivity.event_type == "action",
            UserActivity.ts >= since,
        )
        .order_by(UserActivity.ts.desc())
        .limit(50)
    )
    actions = [
        {
            "action": a.action,
            "extra": json.loads(a.extra) if a.extra else None,
            "ts": a.ts.isoformat(),
        }
        for a in actions_res.scalars()
    ]

    # Productos vistos por proveedor
    pv_res = await session.execute(
        select(UserProductView.proveedor, func.count().label("seen"))
        .where(UserProductView.user_id == user_id)
        .group_by(UserProductView.proveedor)
        .order_by(func.count().desc())
    )
    products_by_provider = [{"proveedor": r.proveedor or "desconocido", "seen": r.seen} for r in pv_res]

    # Total productos vistos
    total_seen_res = await session.execute(
        select(func.count()).where(UserProductView.user_id == user_id)
    )
    total_seen = total_seen_res.scalar() or 0

    # Total productos en BD
    total_products_res = await session.execute(select(func.count()).select_from(ComparacionAmazon))
    total_products = total_products_res.scalar() or 0

    # Contabilidad: liquidaciones (ingresos) y gastos del usuario
    try:
        sales_res = await session.execute(
            select(func.count(), func.sum(AccountingMovement.amount))
            .where(
                AccountingMovement.user_id == user_id,
                AccountingMovement.type == "liquidation",
            )
        )
        sales_row = sales_res.one()
        sales_count = sales_row[0] or 0
        sales_total = float(sales_row[1] or 0)

        losses_res = await session.execute(
            select(func.count(), func.sum(AccountingMovement.amount))
            .where(
                AccountingMovement.user_id == user_id,
                AccountingMovement.type == "expense",
            )
        )
        losses_row = losses_res.one()
        losses_count = losses_row[0] or 0
        losses_total = float(losses_row[1] or 0)
    except Exception:
        sales_count = sales_total = losses_count = losses_total = None

    # Última actividad
    last_activity_res = await session.execute(
        select(UserActivity.ts)
        .where(UserActivity.user_id == user_id)
        .order_by(UserActivity.ts.desc())
        .limit(1)
    )
    last_activity = last_activity_res.scalar()

    # Config del usuario
    user_res = await session.execute(select(User).where(User.id == user_id))
    u = user_res.scalar_one_or_none()

    config = None
    if u:
        # API keys activas
        from app.models import ApiKey
        ak_res = await session.execute(
            select(func.count()).where(ApiKey.user_id == user_id, ApiKey.is_active == True)
        )
        api_keys_active = ak_res.scalar() or 0

        # BillingConfig
        try:
            from app.models import BillingConfig
            bc_res = await session.execute(select(BillingConfig).where(BillingConfig.user_id == user_id))
            bc = bc_res.scalar_one_or_none()
            billing_configured = bc is not None and bool(getattr(bc, "nif_cif", None))
        except Exception:
            billing_configured = False

        config = {
            "plan": getattr(u, "plan", None),
            "role": getattr(u, "role", None),
            "is_active": u.is_active,
            "is_superuser": u.is_superuser,
            "country": getattr(u, "country", None),
            "seller_account_name": getattr(u, "seller_account_name", None),
            "amazon_extra_commission": getattr(u, "amazon_extra_commission", False),
            "api_keys_active": api_keys_active,
            "billing_configured": billing_configured,
            "created_at": u.created_at.isoformat() if getattr(u, "created_at", None) else None,
        }

    return {
        "user_id": user_id,
        "last_activity": last_activity.isoformat() if last_activity else None,
        "tab_time": tab_time,
        "tab_visits": tab_visits,
        "actions": actions,
        "products_by_provider": products_by_provider,
        "total_seen": total_seen,
        "total_products": total_products,
        "pending_discovery": max(0, total_products - total_seen),
        "sales_count": sales_count,
        "sales_total": sales_total,
        "losses_count": losses_count,
        "losses_total": losses_total,
        "config": config,
    }


# ── Admin: resumen global para CEO ───────────────────────────────────────────

@router.get("/summary")
async def get_analytics_summary(
    days: int = Query(default=7, ge=1, le=365),
    admin: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    if not _is_admin(admin):
        from fastapi import HTTPException, status
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Solo administrador")

    since = datetime.utcnow() - timedelta(days=days)

    # Usuarios activos en el periodo (al menos 1 tab_visit)
    active_users_res = await session.execute(
        select(func.count(func.distinct(UserActivity.user_id)))
        .where(UserActivity.ts >= since, UserActivity.event_type == "tab_visit")
    )
    active_users = active_users_res.scalar() or 0

    # Tab más visitado (global)
    top_tabs_res = await session.execute(
        select(UserActivity.tab, func.count().label("visits"))
        .where(UserActivity.event_type == "tab_visit", UserActivity.ts >= since)
        .group_by(UserActivity.tab)
        .order_by(func.count().desc())
        .limit(10)
    )
    top_tabs = [{"tab": r.tab, "visits": r.visits} for r in top_tabs_res]

    # Tiempo medio por tab (global)
    avg_time_res = await session.execute(
        select(UserActivity.tab, func.avg(UserActivity.duration_s).label("avg_s"))
        .where(UserActivity.event_type == "tab_leave", UserActivity.ts >= since, UserActivity.duration_s.isnot(None))
        .group_by(UserActivity.tab)
        .order_by(func.avg(UserActivity.duration_s).desc())
        .limit(10)
    )
    avg_time = [{"tab": r.tab, "avg_s": round(float(r.avg_s or 0), 1)} for r in avg_time_res]

    # Usuarios con más actividad
    top_users_res = await session.execute(
        select(UserActivity.user_id, func.count().label("events"))
        .where(UserActivity.ts >= since)
        .group_by(UserActivity.user_id)
        .order_by(func.count().desc())
        .limit(10)
    )
    top_users = [{"user_id": r.user_id, "events": r.events} for r in top_users_res]

    # Enriquecer con username/email
    if top_users:
        user_ids = [r["user_id"] for r in top_users]
        users_res = await session.execute(select(User).where(User.id.in_(user_ids)))
        users_map = {u.id: u for u in users_res.scalars()}
        for r in top_users:
            u = users_map.get(r["user_id"])
            r["username"] = getattr(u, "username", None) if u else None
            r["email"] = u.email if u else None

    # Productos vistos por proveedor (global)
    global_pv_res = await session.execute(
        select(UserProductView.proveedor, func.count().label("views"))
        .group_by(UserProductView.proveedor)
        .order_by(func.count().desc())
    )
    global_products_by_provider = [
        {"proveedor": r.proveedor or "desconocido", "views": r.views} for r in global_pv_res
    ]

    # Total productos vistos únicos (user+product) vs total en BD
    total_upv_res = await session.execute(select(func.count()).select_from(UserProductView))
    total_upv = total_upv_res.scalar() or 0

    total_products_res = await session.execute(select(func.count()).select_from(ComparacionAmazon))
    total_products = total_products_res.scalar() or 0

    # Acciones críticas en el periodo
    actions_res = await session.execute(
        select(UserActivity.action, func.count().label("n"))
        .where(UserActivity.event_type == "action", UserActivity.ts >= since)
        .group_by(UserActivity.action)
        .order_by(func.count().desc())
        .limit(15)
    )
    top_actions = [{"action": r.action, "n": r.n} for r in actions_res]

    return {
        "period_days": days,
        "active_users": active_users,
        "top_tabs": top_tabs,
        "avg_time_per_tab": avg_time,
        "top_users": top_users,
        "global_products_by_provider": global_products_by_provider,
        "total_unique_product_views": total_upv,
        "total_products": total_products,
        "top_actions": top_actions,
    }


# ── Admin: lista resumen de todos los usuarios para la tabla ─────────────────

@router.get("/users-overview")
async def get_users_overview(
    days: int = Query(default=30, ge=1, le=365),
    admin: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    if not _is_admin(admin):
        from fastapi import HTTPException, status
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Solo administrador")

    since = datetime.utcnow() - timedelta(days=days)

    # Última actividad por usuario
    last_act_res = await session.execute(
        select(UserActivity.user_id, func.max(UserActivity.ts).label("last_ts"))
        .where(UserActivity.ts >= since)
        .group_by(UserActivity.user_id)
    )
    last_act = {r.user_id: r.last_ts for r in last_act_res}

    # Número de tab_visits por usuario
    visits_res = await session.execute(
        select(UserActivity.user_id, func.count().label("visits"))
        .where(UserActivity.event_type == "tab_visit", UserActivity.ts >= since)
        .group_by(UserActivity.user_id)
    )
    visits = {r.user_id: r.visits for r in visits_res}

    # Tiempo total en panel por usuario (suma duration_s)
    time_res = await session.execute(
        select(UserActivity.user_id, func.sum(UserActivity.duration_s).label("total_s"))
        .where(UserActivity.event_type == "tab_leave", UserActivity.ts >= since)
        .group_by(UserActivity.user_id)
    )
    total_time = {r.user_id: int(r.total_s or 0) for r in time_res}

    # Tab favorito por usuario
    fav_tab_res = await session.execute(
        select(UserActivity.user_id, UserActivity.tab, func.count().label("n"))
        .where(UserActivity.event_type == "tab_visit", UserActivity.ts >= since)
        .group_by(UserActivity.user_id, UserActivity.tab)
    )
    fav_tabs: dict[int, tuple[str, int]] = {}
    for r in fav_tab_res:
        uid = r.user_id
        if uid not in fav_tabs or r.n > fav_tabs[uid][1]:
            fav_tabs[uid] = (r.tab, r.n)

    # Productos vistos por usuario
    prod_res = await session.execute(
        select(UserProductView.user_id, func.count().label("seen"))
        .group_by(UserProductView.user_id)
    )
    prod_seen = {r.user_id: r.seen for r in prod_res}

    # Total productos en BD
    total_products_res = await session.execute(select(func.count()).select_from(ComparacionAmazon))
    total_products = total_products_res.scalar() or 0

    # Todos los usuarios
    users_res = await session.execute(select(User).order_by(User.id.asc()).limit(500))
    users = users_res.scalars().all()

    return [
        {
            "user_id": u.id,
            "username": getattr(u, "username", None),
            "email": u.email,
            "plan": getattr(u, "plan", None),
            "role": getattr(u, "role", None),
            "is_active": u.is_active,
            "last_activity": last_act.get(u.id).isoformat() if last_act.get(u.id) else None,
            "tab_visits": visits.get(u.id, 0),
            "total_time_s": total_time.get(u.id, 0),
            "fav_tab": fav_tabs.get(u.id, (None, 0))[0],
            "products_seen": prod_seen.get(u.id, 0),
            "products_pending": max(0, total_products - prod_seen.get(u.id, 0)),
        }
        for u in users
    ]
