from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_active_user
from app.database import get_async_session
from app.models import BillingConfig, User

router = APIRouter(prefix="/billing", tags=["billing"])


class BillingConfigOut(BaseModel):
    enabled: bool
    legal_name: str | None
    nif_cif: str | None
    address_street: str | None
    address_number: str | None
    address_zip: str | None
    address_city: str | None
    address_country: str | None
    vat_intracomunitario: str | None
    iva_default: float
    recargo_equivalencia: bool
    currency: str
    invoice_prefix: str | None
    invoice_next_number: int


class BillingConfigIn(BaseModel):
    enabled: bool = False
    legal_name: str | None = None
    nif_cif: str | None = None
    address_street: str | None = None
    address_number: str | None = None
    address_zip: str | None = None
    address_city: str | None = None
    address_country: str | None = "España"
    vat_intracomunitario: str | None = None
    iva_default: float = 21.0
    recargo_equivalencia: bool = False
    currency: str = "EUR"
    invoice_prefix: str | None = "FAC-"
    invoice_next_number: int = 1


def _config_to_out(cfg: BillingConfig) -> BillingConfigOut:
    return BillingConfigOut(
        enabled=cfg.enabled,
        legal_name=cfg.legal_name,
        nif_cif=cfg.nif_cif,
        address_street=cfg.address_street,
        address_number=cfg.address_number,
        address_zip=cfg.address_zip,
        address_city=cfg.address_city,
        address_country=cfg.address_country,
        vat_intracomunitario=cfg.vat_intracomunitario,
        iva_default=cfg.iva_default,
        recargo_equivalencia=cfg.recargo_equivalencia,
        currency=cfg.currency,
        invoice_prefix=cfg.invoice_prefix,
        invoice_next_number=cfg.invoice_next_number,
    )


@router.get("/config", response_model=BillingConfigOut)
async def get_billing_config(
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    result = await session.execute(
        select(BillingConfig).where(BillingConfig.user_id == user.id)
    )
    cfg = result.scalar_one_or_none()
    if cfg is None:
        return BillingConfigOut(
            enabled=False,
            legal_name=None,
            nif_cif=None,
            address_street=None,
            address_number=None,
            address_zip=None,
            address_city=None,
            address_country="España",
            vat_intracomunitario=None,
            iva_default=21.0,
            recargo_equivalencia=False,
            currency="EUR",
            invoice_prefix="FAC-",
            invoice_next_number=1,
        )
    return _config_to_out(cfg)


@router.post("/config", response_model=BillingConfigOut)
async def upsert_billing_config(
    data: BillingConfigIn,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    result = await session.execute(
        select(BillingConfig).where(BillingConfig.user_id == user.id)
    )
    cfg = result.scalar_one_or_none()

    if cfg is None:
        import uuid
        cfg = BillingConfig(
            id=str(uuid.uuid4()),
            user_id=user.id,
        )
        session.add(cfg)

    cfg.enabled = data.enabled
    cfg.legal_name = data.legal_name
    cfg.nif_cif = data.nif_cif
    cfg.address_street = data.address_street
    cfg.address_number = data.address_number
    cfg.address_zip = data.address_zip
    cfg.address_city = data.address_city
    cfg.address_country = data.address_country
    cfg.vat_intracomunitario = data.vat_intracomunitario
    cfg.iva_default = data.iva_default
    cfg.recargo_equivalencia = data.recargo_equivalencia
    cfg.currency = data.currency
    cfg.invoice_prefix = data.invoice_prefix
    cfg.invoice_next_number = max(1, data.invoice_next_number)
    cfg.updated_at = datetime.utcnow()

    await session.commit()
    await session.refresh(cfg)
    return _config_to_out(cfg)
