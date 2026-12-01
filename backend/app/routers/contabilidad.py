from __future__ import annotations

from sqlalchemy.exc import IntegrityError

from datetime import date, datetime, time, timedelta
from typing import Any

import os
import shutil
import uuid as _uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, func, desc, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_active_user
from app.database import get_async_session
from app.models import AccountingLiquidation, AccountingMovement, AccountingSnapshot, User, ComparacionFBA, ComparacionFBM, ComparacionAmazon
from app.amazon_url_utils import extract_asin


router = APIRouter(prefix="/contabilidad", tags=["contabilidad"])

_ATTACHMENTS_DIR = Path(os.getenv("KS_ATTACHMENTS_DIR", "/tmp/ks_attachments"))
_MAX_ATTACHMENT_BYTES = int(os.getenv("KS_MAX_ATTACHMENT_BYTES", str(10 * 1024 * 1024)))  # 10 MB
_ALLOWED_MIME = {
    "application/pdf", "image/jpeg", "image/png", "image/webp",
    "image/gif", "image/heic", "image/heif",
}

ALLOWED_MOVEMENT_TYPES = {"liquidation", "expense"}


class LiquidationOut(BaseModel):
    id: str
    number: int
    start: str
    end: str | None
    status: str
    marketplace: str | None = None
    createdAt: str | None = None


class MovementOut(BaseModel):
    id: str
    type: str
    periodId: str
    date: str
    amount: float
    channel: str
    category: str | None = None
    description: str
    amazonAligned: bool = True
    marketplace: str | None = None
    createdAt: str
    meta: dict[str, Any] | None = None
    iva_pct: float | None = None
    iva_amount: float | None = None
    iva_base: float | None = None
    iva_nota: str | None = None
    has_attachment: bool = False


class StateOut(BaseModel):
    liquidations: list[LiquidationOut]
    movements: list[MovementOut]


class MovementCreateIn(BaseModel):
    type: str = Field(..., description="liquidation|expense")
    periodId: str
    date: date
    amount: float
    channel: str = ""
    category: str | None = None
    description: str = ""
    amazonAligned: bool = True
    marketplace: str | None = None
    meta: dict[str, Any] | None = None
    iva_pct: float | None = None
    iva_amount: float | None = None
    iva_base: float | None = None
    iva_nota: str | None = None


class MovementBulkIn(BaseModel):
    movements: list[MovementCreateIn] = Field(default_factory=list)


class LiquidationCreateIn(BaseModel):
    start: date
    end: date | None = None
    status: str = Field("open", description="open|paid")
    marketplace: str | None = None


def _liq_out(liq: AccountingLiquidation) -> LiquidationOut:
    return LiquidationOut(
        id=str(liq.id),
        number=int(liq.number),
        start=liq.start.isoformat() if liq.start else "",
        end=liq.end.isoformat() if liq.end else None,
        status=str(liq.status),
        marketplace=str(liq.marketplace) if getattr(liq, "marketplace", None) else None,
        createdAt=liq.created_at.isoformat() if getattr(liq, "created_at", None) else None,
    )


def _state_to_jsonable(state: StateOut) -> dict[str, Any]:
    return {
        "liquidations": [l.model_dump() for l in state.liquidations],
        "movements": [m.model_dump() for m in state.movements],
    }


async def _ensure_daily_snapshot(session: AsyncSession, user_id: int) -> None:
    """Compat: mantenido por nombre. Crea snapshots diarios faltantes (hasta ayer)."""
    await _ensure_daily_snapshots(session, user_id)


async def _create_snapshot_for_day(session: AsyncSession, user_id: int, snapshot_date: date) -> None:
    """Crea un snapshot para una fecha concreta, si no existe.

    El snapshot representa el estado al FINAL de `snapshot_date`, reconstruyendo
    el estado desde la BD usando `created_at < (snapshot_date + 1 día) 00:00`.
    """

    existing_stmt = select(AccountingSnapshot.id).where(
        AccountingSnapshot.user_id == user_id,
        AccountingSnapshot.snapshot_date == snapshot_date,
    )
    existing = (await session.execute(existing_stmt)).scalar_one_or_none()
    if existing:
        return

    cutoff = datetime.combine(snapshot_date + timedelta(days=1), time.min)

    liq_stmt = (
        select(AccountingLiquidation)
        .where(AccountingLiquidation.user_id == user_id)
        .where(AccountingLiquidation.created_at < cutoff)
        .order_by(desc(AccountingLiquidation.number))
        .limit(50)
    )
    mov_stmt = (
        select(AccountingMovement)
        .where(AccountingMovement.user_id == user_id)
        .where(AccountingMovement.created_at < cutoff)
        .order_by(AccountingMovement.date.asc(), AccountingMovement.created_at.asc())
        .limit(5000)
    )

    liqs = (await session.execute(liq_stmt)).scalars().all()
    movs = (await session.execute(mov_stmt)).scalars().all()

    state = StateOut(
        liquidations=[_liq_out(l) for l in liqs],
        movements=[_mov_out(m) for m in movs],
    )

    snap = AccountingSnapshot(
        user_id=user_id,
        snapshot_date=snapshot_date,
        data=_state_to_jsonable(state),
    )
    session.add(snap)


async def _ensure_daily_snapshots(session: AsyncSession, user_id: int) -> None:
    """Asegura que exista un backup por cada día (hasta ayer).

    Sin cron: al entrar a la app o antes de mutaciones, se rellenan los días
    perdidos desde el último snapshot guardado.
    """

    target = date.today() - timedelta(days=1)
    if target < date(1970, 1, 2):
        return

    last_stmt = select(func.max(AccountingSnapshot.snapshot_date)).where(AccountingSnapshot.user_id == user_id)
    last = (await session.execute(last_stmt)).scalar_one_or_none()

    start = target if not last else (last + timedelta(days=1))
    if start > target:
        return

    d = start
    while d <= target:
        await _create_snapshot_for_day(session, user_id, d)
        d = d + timedelta(days=1)

    try:
        await session.commit()
    except IntegrityError:
        # Otra peticion simultanea ya ha guardado el snapshot de ese dia (clave unica
        # user+fecha). Se deshace para que la sesion siga sirviendo la peticion.
        await session.rollback()


def _mov_out(m: AccountingMovement) -> MovementOut:
    mkt = getattr(m, "marketplace", None) or (m.meta or {}).get("marketplace") if isinstance(m.meta, dict) else getattr(m, "marketplace", None)
    return MovementOut(
        id=str(m.id),
        type=str(m.type),
        periodId=str(m.liquidation_id),
        date=m.date.isoformat() if m.date else "",
        amount=float(m.amount or 0),
        channel=str(m.channel or ""),
        category=str(m.category) if m.category is not None else None,
        description=str(m.description or ""),
        amazonAligned=bool(m.amazon_aligned),
        marketplace=str(mkt) if mkt else None,
        createdAt=m.created_at.isoformat() if m.created_at else datetime.utcnow().isoformat(),
        meta=m.meta if isinstance(m.meta, dict) else None,
        iva_pct=float(m.iva_pct) if m.iva_pct is not None else None,
        iva_amount=float(m.iva_amount) if m.iva_amount is not None else None,
        iva_base=float(m.iva_base) if m.iva_base is not None else None,
        iva_nota=str(m.iva_nota) if m.iva_nota is not None else None,
        has_attachment=bool(getattr(m, "attachment_path", None)),
    )


async def _ensure_seed(session: AsyncSession, user_id: int) -> None:
    stmt = select(func.count(AccountingLiquidation.id)).where(AccountingLiquidation.user_id == user_id)
    res = await session.execute(stmt)
    count = int(res.scalar_one() or 0)
    # Antes se creaba una liquidación automática. Ahora permitimos empezar vacío,
    # para que la UI pueda pedir al usuario que cree la primera manualmente.
    return


async def _get_state(session: AsyncSession, user_id: int, marketplace: str | None = None) -> StateOut:
    # Best-effort: generar backups diarios faltantes.
    try:
        await _ensure_daily_snapshots(session, user_id)
    except Exception:
        pass

    liq_stmt = (
        select(AccountingLiquidation)
        .where(AccountingLiquidation.user_id == user_id)
        .order_by(desc(AccountingLiquidation.number))
        .limit(50)
    )
    mov_stmt = (
        select(AccountingMovement)
        .where(AccountingMovement.user_id == user_id)
        .order_by(AccountingMovement.date.asc(), AccountingMovement.created_at.asc())
        .limit(5000)
    )

    # Filtrar por marketplace cuando se especifica (cada mercado tiene sus propios datos)
    if marketplace:
        liq_stmt = liq_stmt.where(AccountingLiquidation.marketplace == marketplace)
        mov_stmt = mov_stmt.where(AccountingMovement.marketplace == marketplace)

    liqs = (await session.execute(liq_stmt)).scalars().all()
    movs = (await session.execute(mov_stmt)).scalars().all()

    return StateOut(
        liquidations=[_liq_out(l) for l in liqs],
        movements=[_mov_out(m) for m in movs],
    )


class SnapshotListOut(BaseModel):
    dates: list[str] = Field(default_factory=list)


@router.get("/snapshots")
async def list_snapshots(
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> SnapshotListOut:
    user_id = int(user.id)
    # También intentamos asegurar backups diarios.
    try:
        await _ensure_daily_snapshots(session, user_id)
    except Exception:
        pass

    stmt = (
        select(AccountingSnapshot.snapshot_date)
        .where(AccountingSnapshot.user_id == user_id)
        .order_by(AccountingSnapshot.snapshot_date.desc())
        .limit(60)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return SnapshotListOut(dates=[d.isoformat() for d in rows])


@router.get("/snapshots/{snapshot_date}")
async def get_snapshot(
    snapshot_date: date,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> StateOut:
    user_id = int(user.id)
    stmt = select(AccountingSnapshot).where(
        AccountingSnapshot.user_id == user_id,
        AccountingSnapshot.snapshot_date == snapshot_date,
    )
    snap = (await session.execute(stmt)).scalars().first()
    if not snap:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Backup no encontrado")

    data = snap.data or {}
    return StateOut(
        liquidations=[LiquidationOut(**x) for x in (data.get("liquidations") or [])],
        movements=[MovementOut(**x) for x in (data.get("movements") or [])],
    )


@router.post("/snapshots/{snapshot_date}/restore")
async def restore_snapshot(
    snapshot_date: date,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> StateOut:
    user_id = int(user.id)

    # Antes de mutar: asegurar backups diarios.
    try:
        await _ensure_daily_snapshots(session, user_id)
    except Exception:
        pass

    stmt = select(AccountingSnapshot).where(
        AccountingSnapshot.user_id == user_id,
        AccountingSnapshot.snapshot_date == snapshot_date,
    )
    snap = (await session.execute(stmt)).scalars().first()
    if not snap:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Backup no encontrado")

    data = snap.data or {}
    liqs_in = list(data.get("liquidations") or [])
    movs_in = list(data.get("movements") or [])

    # Restaurar: sobrescribe todo lo del usuario con lo del snapshot.
    await session.execute(delete(AccountingMovement).where(AccountingMovement.user_id == user_id))
    await session.execute(delete(AccountingLiquidation).where(AccountingLiquidation.user_id == user_id))

    # Insertar liquidaciones
    for l in liqs_in:
        start_s = (l.get("start") or "")
        end_s = l.get("end")
        created_s = l.get("createdAt")
        liq = AccountingLiquidation(
            id=str(l.get("id")),
            user_id=user_id,
            number=int(l.get("number") or 0),
            start=date.fromisoformat(start_s) if start_s else date.today(),
            end=date.fromisoformat(end_s) if end_s else None,
            status=str(l.get("status") or "open"),
            created_at=datetime.fromisoformat(created_s) if created_s else datetime.combine(snapshot_date, time(hour=23, minute=59)),
        )
        session.add(liq)

    # Insertar movimientos
    for m in movs_in:
        created_s = m.get("createdAt")
        mov = AccountingMovement(
            id=str(m.get("id")),
            user_id=user_id,
            liquidation_id=str(m.get("periodId")),
            type=str(m.get("type")),
            date=date.fromisoformat(str(m.get("date"))) if m.get("date") else snapshot_date,
            amount=float(m.get("amount") or 0),
            channel=str(m.get("channel") or ""),
            category=str(m.get("category")) if m.get("category") is not None else None,
            description=str(m.get("description") or ""),
            amazon_aligned=bool(m.get("amazonAligned", True)),
            meta=m.get("meta"),
            iva_pct=float(m["iva_pct"]) if m.get("iva_pct") is not None else None,
            iva_amount=float(m["iva_amount"]) if m.get("iva_amount") is not None else None,
            iva_base=float(m["iva_base"]) if m.get("iva_base") is not None else None,
            iva_nota=str(m["iva_nota"]) if m.get("iva_nota") is not None else None,
            created_at=datetime.fromisoformat(created_s) if created_s else datetime.combine(snapshot_date, time(hour=23, minute=59)),
        )
        session.add(mov)

    await session.commit()

    return await _get_state(session, user_id)


@router.get("/state")
async def get_state(
    marketplace: str | None = Query(default=None),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> StateOut:
    return await _get_state(session, int(user.id), marketplace=marketplace or None)


@router.get("/liquidations")
async def list_liquidations(
    marketplace: str | None = Query(default=None),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> list[LiquidationOut]:
    stmt = (
        select(AccountingLiquidation)
        .where(AccountingLiquidation.user_id == int(user.id))
        .order_by(desc(AccountingLiquidation.number))
        .limit(50)
    )
    if marketplace:
        stmt = stmt.where(AccountingLiquidation.marketplace == marketplace)
    liqs = (await session.execute(stmt)).scalars().all()
    return [_liq_out(l) for l in liqs]


@router.get("/movements")
async def list_movements(
    marketplace: str | None = Query(default=None),
    liquidation_id: str | None = Query(default=None),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> list[MovementOut]:
    stmt = (
        select(AccountingMovement)
        .where(AccountingMovement.user_id == int(user.id))
        .order_by(AccountingMovement.date.asc(), AccountingMovement.created_at.asc())
        .limit(5000)
    )
    if marketplace:
        stmt = stmt.where(AccountingMovement.marketplace == marketplace)
    if liquidation_id:
        stmt = stmt.where(AccountingMovement.liquidation_id == liquidation_id)
    movs = (await session.execute(stmt)).scalars().all()
    return [_mov_out(m) for m in movs]


@router.post("/liquidations/liquidate")
async def liquidate(
    marketplace: str | None = Query(default=None),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> StateOut:
    user_id = int(user.id)
    mkt = marketplace or None
    try:
        await _ensure_daily_snapshots(session, user_id)
    except Exception:
        pass

    stmt_open = (
        select(AccountingLiquidation)
        .where(AccountingLiquidation.user_id == user_id)
        .where(AccountingLiquidation.status == "open")
    )
    if mkt:
        stmt_open = stmt_open.where(AccountingLiquidation.marketplace == mkt)
    stmt_open = stmt_open.order_by(desc(AccountingLiquidation.number)).limit(1)
    open_liq = (await session.execute(stmt_open)).scalars().first()

    if not open_liq:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No hay liquidación abierta. Crea una primero.")

    today = date.today()
    open_liq.status = "paid"
    open_liq.end = today

    max_stmt = select(func.max(AccountingLiquidation.number)).where(
        AccountingLiquidation.user_id == user_id,
        AccountingLiquidation.marketplace == mkt if mkt else AccountingLiquidation.marketplace.is_(None),
    )
    max_num = int((await session.execute(max_stmt)).scalar_one_or_none() or 0)

    new_open = AccountingLiquidation(
        user_id=user_id,
        number=max_num + 1,
        start=today,
        end=None,
        status="open",
        marketplace=mkt,
    )
    session.add(new_open)
    await session.commit()

    return await _get_state(session, user_id, marketplace=mkt)


@router.post("/liquidations", status_code=status.HTTP_201_CREATED)
async def create_liquidation(
    payload: LiquidationCreateIn,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> StateOut:
    user_id = int(user.id)

    # Antes de mutar: asegurar backups diarios.
    try:
        await _ensure_daily_snapshots(session, user_id)
    except Exception:
        pass

    start = payload.start
    end = payload.end
    status_value = str(payload.status or "open")
    if status_value not in {"open", "paid"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Estado inválido")

    if end and end < start:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La fecha fin no puede ser anterior al inicio")

    mkt = payload.marketplace or None
    if status_value == "open":
        if end is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Una liquidación abierta no debe tener fecha fin")
        stmt_open = select(AccountingLiquidation.id).where(
            AccountingLiquidation.user_id == user_id,
            AccountingLiquidation.status == "open",
        )
        if mkt:
            stmt_open = stmt_open.where(AccountingLiquidation.marketplace == mkt)
        else:
            stmt_open = stmt_open.where(AccountingLiquidation.marketplace.is_(None))
        has_open = (await session.execute(stmt_open)).scalar_one_or_none()
        if has_open:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ya existe una liquidación abierta")
    else:
        if end is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Una liquidación pagada requiere fecha fin")

    max_stmt = select(func.max(AccountingLiquidation.number)).where(
        AccountingLiquidation.user_id == user_id,
        AccountingLiquidation.marketplace == mkt if mkt else AccountingLiquidation.marketplace.is_(None),
    )
    max_num = int((await session.execute(max_stmt)).scalar_one_or_none() or 0)
    liq = AccountingLiquidation(
        user_id=user_id,
        number=max_num + 1,
        start=start,
        end=end,
        status=status_value,
        marketplace=mkt,
    )
    session.add(liq)
    await session.commit()

    return await _get_state(session, user_id, marketplace=mkt)


@router.post("/movements", status_code=status.HTTP_201_CREATED)
async def create_movement(
    payload: MovementCreateIn,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> MovementOut:
    if payload.type not in ALLOWED_MOVEMENT_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Tipo de movimiento inválido")

    user_id = int(user.id)

    # Antes de mutar: asegurar backups diarios.
    try:
        await _ensure_daily_snapshots(session, user_id)
    except Exception:
        pass

    liq_stmt = select(AccountingLiquidation.id).where(
        AccountingLiquidation.user_id == user_id,
        AccountingLiquidation.id == payload.periodId,
    )
    liq = (await session.execute(liq_stmt)).scalar_one_or_none()
    if not liq:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Liquidación no encontrada")

    mkt = payload.marketplace or (payload.meta or {}).get("marketplace") or None
    m = AccountingMovement(
        user_id=user_id,
        liquidation_id=str(payload.periodId),
        type=str(payload.type),
        date=payload.date,
        amount=float(payload.amount or 0),
        channel=str(payload.channel or ""),
        category=str(payload.category) if payload.category is not None else None,
        description=str(payload.description or ""),
        amazon_aligned=bool(payload.amazonAligned),
        marketplace=mkt,
        meta=payload.meta,
        iva_pct=payload.iva_pct,
        iva_amount=payload.iva_amount,
        iva_base=payload.iva_base,
        iva_nota=payload.iva_nota,
    )
    session.add(m)
    await session.commit()
    await session.refresh(m)
    return _mov_out(m)


@router.post("/movements/bulk", status_code=status.HTTP_201_CREATED)
async def create_movements_bulk(
    payload: MovementBulkIn,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> list[MovementOut]:
    user_id = int(user.id)

    # Antes de mutar: asegurar backups diarios.
    try:
        await _ensure_daily_snapshots(session, user_id)
    except Exception:
        pass
    items = payload.movements or []
    if not items:
        return []

    for it in items:
        if it.type not in ALLOWED_MOVEMENT_TYPES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Tipo de movimiento inválido")

    # Ensure all periodIds belong to user
    period_ids = sorted({str(it.periodId) for it in items})
    stmt = select(AccountingLiquidation.id).where(
        AccountingLiquidation.user_id == user_id,
        AccountingLiquidation.id.in_(period_ids),
    )
    found = {str(x) for x in (await session.execute(stmt)).scalars().all()}
    missing = [pid for pid in period_ids if pid not in found]
    if missing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Liquidación no encontrada")

    created: list[AccountingMovement] = []
    for it in items:
        it_mkt = it.marketplace or (it.meta or {}).get("marketplace") or None
        m = AccountingMovement(
            user_id=user_id,
            liquidation_id=str(it.periodId),
            type=str(it.type),
            date=it.date,
            amount=float(it.amount or 0),
            channel=str(it.channel or ""),
            category=str(it.category) if it.category is not None else None,
            description=str(it.description or ""),
            amazon_aligned=bool(it.amazonAligned),
            marketplace=str(it_mkt) if it_mkt else None,
            meta=it.meta,
            iva_pct=it.iva_pct,
            iva_amount=it.iva_amount,
            iva_base=it.iva_base,
            iva_nota=it.iva_nota,
        )
        session.add(m)
        created.append(m)

    await session.commit()
    for m in created:
        await session.refresh(m)

    # Auto-actualizar ventas reales en FBA/FBM para movimientos de venta
    for it in items:
        meta = it.meta or {}
        if not meta.get("sale"):
            continue
        raw_asin = str(meta.get("asin") or "").strip()
        if not raw_asin:
            continue
        # El campo asin puede venir como "B0XXXXX - Nombre" — extraemos solo el ASIN
        asin = extract_asin(raw_asin) or raw_asin.split()[0].upper()
        if len(asin) != 10:
            continue
        units = int(meta.get("units") or 1)
        it_mkt = it.marketplace or meta.get("marketplace") or None
        channel = str(it.channel or "").upper()
        destino_model = ComparacionFBA if channel == "FBA" else ComparacionFBM
        try:
            stmt_prod = (
                select(destino_model)
                .join(ComparacionAmazon, destino_model.comparacion_id == ComparacionAmazon.id)
                .where(destino_model.user_id == user_id)
                .where(ComparacionAmazon.url.contains(asin))
            )
            prod = (await session.execute(stmt_prod)).scalars().first()
            if prod is None:
                continue
            ppm = dict(prod.precios_por_mercado or {})
            mkt_key = it_mkt or "amazon.es"
            entry = dict(ppm.get(mkt_key) or {})
            entry["ventas_reales"] = int(entry.get("ventas_reales") or 0) + units
            ppm[mkt_key] = entry
            prod.precios_por_mercado = ppm
            from sqlalchemy.orm.attributes import flag_modified
            flag_modified(prod, "precios_por_mercado")
        except Exception:
            pass

    await session.commit()

    return [_mov_out(m) for m in created]


@router.post("/movements/{movement_id}/attachment", status_code=status.HTTP_200_OK)
async def upload_attachment(
    movement_id: str,
    file: UploadFile = File(...),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Adjunta una factura (PDF o imagen) a un gasto."""
    user_id = int(user.id)

    stmt = select(AccountingMovement).where(
        AccountingMovement.user_id == user_id,
        AccountingMovement.id == movement_id,
    )
    m = (await session.execute(stmt)).scalars().first()
    if not m:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Movimiento no encontrado")

    content_type = file.content_type or ""
    if content_type not in _ALLOWED_MIME:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Tipo de archivo no permitido: {content_type}. Solo PDF e imágenes.",
        )

    data = await file.read()
    if len(data) > _MAX_ATTACHMENT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"El archivo supera el límite de {_MAX_ATTACHMENT_BYTES // (1024*1024)} MB.",
        )

    user_dir = _ATTACHMENTS_DIR / str(user_id)
    user_dir.mkdir(parents=True, exist_ok=True)

    ext = Path(file.filename or "").suffix or (".pdf" if "pdf" in content_type else ".jpg")
    filename = f"{movement_id}{ext}"
    dest = user_dir / filename

    # Borrar adjunto anterior si existe
    if m.attachment_path and Path(m.attachment_path).exists():
        Path(m.attachment_path).unlink(missing_ok=True)

    dest.write_bytes(data)
    m.attachment_path = str(dest)
    await session.commit()

    return {"has_attachment": True, "filename": file.filename}


@router.get("/movements/{movement_id}/attachment")
async def download_attachment(
    movement_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Descarga el adjunto de un gasto."""
    user_id = int(user.id)

    stmt = select(AccountingMovement).where(
        AccountingMovement.user_id == user_id,
        AccountingMovement.id == movement_id,
    )
    m = (await session.execute(stmt)).scalars().first()
    if not m or not m.attachment_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sin adjunto")

    path = Path(m.attachment_path)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Archivo no encontrado")

    return FileResponse(
        path=str(path),
        filename=path.name,
        media_type="application/octet-stream",
    )


@router.delete("/movements/{movement_id}/attachment", status_code=status.HTTP_204_NO_CONTENT)
async def delete_attachment(
    movement_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Elimina el adjunto de un gasto."""
    user_id = int(user.id)

    stmt = select(AccountingMovement).where(
        AccountingMovement.user_id == user_id,
        AccountingMovement.id == movement_id,
    )
    m = (await session.execute(stmt)).scalars().first()
    if not m:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Movimiento no encontrado")

    if m.attachment_path:
        Path(m.attachment_path).unlink(missing_ok=True)
        m.attachment_path = None
        await session.commit()

    return None


@router.delete("/movements/{movement_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_movement(
    movement_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    user_id = int(user.id)

    # Antes de mutar: asegurar backups diarios.
    try:
        await _ensure_daily_snapshots(session, user_id)
    except Exception:
        pass
    stmt = select(AccountingMovement).where(
        AccountingMovement.user_id == user_id,
        AccountingMovement.id == movement_id,
    )
    m = (await session.execute(stmt)).scalars().first()
    if not m:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Movimiento no encontrado")

    if m.attachment_path:
        Path(m.attachment_path).unlink(missing_ok=True)

    await session.delete(m)
    await session.commit()
    return None
