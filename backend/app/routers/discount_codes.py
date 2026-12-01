from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_active_user, current_superuser
from app.database import get_async_session
from app.models import DiscountCode

router = APIRouter(tags=["discount_codes"])

# ── Schemas ───────────────────────────────────────────────────────────────

class DiscountCodeCreateIn(BaseModel):
    code: str = Field(min_length=3, max_length=50)
    discount_type: str = Field(default="percent")   # "percent" | "fixed"
    discount_value: float = Field(gt=0)
    expires_at: Optional[datetime] = None
    max_uses: Optional[int] = None
    plan_required: Optional[str] = None


class DiscountCodeOut(BaseModel):
    id: int
    code: str
    discount_type: str
    discount_value: float
    expires_at: Optional[datetime]
    max_uses: Optional[int]
    uses_count: int
    plan_required: Optional[str]
    is_active: bool
    created_at: datetime


class ValidateIn(BaseModel):
    code: str
    plan: Optional[str] = None


# ── Admin endpoints ────────────────────────────────────────────────────────

@router.post("/admin/discount-codes", status_code=status.HTTP_201_CREATED, response_model=DiscountCodeOut)
async def create_discount_code(
    payload: DiscountCodeCreateIn,
    _user=Depends(current_superuser),
    session: AsyncSession = Depends(get_async_session),
):
    if payload.discount_type not in ("percent", "fixed"):
        raise HTTPException(status_code=400, detail="discount_type debe ser 'percent' o 'fixed'")
    if payload.discount_type == "percent" and payload.discount_value > 100:
        raise HTTPException(status_code=400, detail="El porcentaje no puede superar 100")

    dc = DiscountCode(
        code=payload.code.strip().upper(),
        discount_type=payload.discount_type,
        discount_value=payload.discount_value,
        expires_at=payload.expires_at,
        max_uses=payload.max_uses,
        plan_required=payload.plan_required,
    )
    session.add(dc)
    try:
        await session.commit()
        await session.refresh(dc)
    except Exception:
        await session.rollback()
        raise HTTPException(status_code=400, detail="El código ya existe")
    return dc


@router.get("/admin/discount-codes", response_model=list[DiscountCodeOut])
async def list_discount_codes(
    _user=Depends(current_superuser),
    session: AsyncSession = Depends(get_async_session),
):
    result = await session.execute(select(DiscountCode).order_by(DiscountCode.created_at.desc()))
    return result.scalars().all()


@router.patch("/admin/discount-codes/{dc_id}", response_model=DiscountCodeOut)
async def toggle_discount_code(
    dc_id: int,
    _user=Depends(current_superuser),
    session: AsyncSession = Depends(get_async_session),
):
    dc = await session.get(DiscountCode, dc_id)
    if not dc:
        raise HTTPException(status_code=404, detail="Código no encontrado")
    dc.is_active = not dc.is_active
    await session.commit()
    await session.refresh(dc)
    return dc


@router.delete("/admin/discount-codes/{dc_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_discount_code(
    dc_id: int,
    _user=Depends(current_superuser),
    session: AsyncSession = Depends(get_async_session),
):
    dc = await session.get(DiscountCode, dc_id)
    if not dc:
        raise HTTPException(status_code=404, detail="Código no encontrado")
    await session.delete(dc)
    await session.commit()


# ── Public validation endpoint ─────────────────────────────────────────────

@router.post("/discount-codes/validate")
async def validate_discount_code(
    payload: ValidateIn,
    session: AsyncSession = Depends(get_async_session),
):
    code = payload.code.strip().upper()
    result = await session.execute(select(DiscountCode).where(DiscountCode.code == code))
    dc = result.scalar_one_or_none()

    if not dc or not dc.is_active:
        raise HTTPException(status_code=400, detail="Código inválido o desactivado")

    now = datetime.utcnow()
    if dc.expires_at and dc.expires_at < now:
        raise HTTPException(status_code=400, detail="El código ha expirado")

    if dc.max_uses is not None and dc.uses_count >= dc.max_uses:
        raise HTTPException(status_code=400, detail="El código ha alcanzado el límite de usos")

    if dc.plan_required and payload.plan and dc.plan_required.lower() != payload.plan.lower():
        raise HTTPException(status_code=400, detail=f"Este código solo es válido para el plan {dc.plan_required}")

    return {
        "valid": True,
        "code": dc.code,
        "discount_type": dc.discount_type,
        "discount_value": dc.discount_value,
        "plan_required": dc.plan_required,
    }
