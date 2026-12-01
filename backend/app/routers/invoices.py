from __future__ import annotations

import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from functools import partial

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_active_user
from app.database import get_async_session
from app.models import BillingConfig, Invoice, User

router = APIRouter(prefix="/invoices", tags=["invoices"])

_pdf_executor = ThreadPoolExecutor(max_workers=2)


# ── Schemas ──────────────────────────────────────────────────────────────────

class InvoiceOut(BaseModel):
    id: str
    movement_id: str
    invoice_number: str
    invoice_date: str
    product_description: str
    quantity: float
    unit_price: float
    discount_pct: float | None
    iva_pct: float
    irpf_pct: float | None
    iva_exento: bool
    order_date: str | None
    amazon_order_id: str | None
    payment_method: str
    shipping_cost: float
    subtotal: float
    iva_amount: float
    irpf_amount: float | None
    total: float
    seller_legal_name: str | None
    seller_nif_cif: str | None
    seller_address: str | None
    created_at: str
    updated_at: str


class InvoiceCreateIn(BaseModel):
    movement_id: str
    invoice_date: str | None = None
    product_description: str = ""
    quantity: float = 1.0
    unit_price: float = 0.0
    discount_pct: float | None = None
    iva_pct: float = 21.0
    irpf_pct: float | None = None
    iva_exento: bool = False
    order_date: str | None = None
    amazon_order_id: str | None = None
    payment_method: str = "Transferencia"
    shipping_cost: float = 0.0


class InvoiceUpdateIn(BaseModel):
    invoice_date: str | None = None
    product_description: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    discount_pct: float | None = None
    iva_pct: float | None = None
    irpf_pct: float | None = None
    iva_exento: bool | None = None
    order_date: str | None = None
    amazon_order_id: str | None = None
    payment_method: str | None = None
    shipping_cost: float | None = None


# ── Helpers ───────────────────────────────────────────────────────────────────

def _calc_totals(
    quantity: float,
    unit_price: float,
    discount_pct: float | None,
    shipping_cost: float,
    iva_pct: float,
    irpf_pct: float | None,
    iva_exento: bool,
) -> dict:
    disc = discount_pct or 0.0
    base = quantity * unit_price * (1 - disc / 100)
    base_total = base + shipping_cost
    iva_amount = 0.0 if iva_exento else base_total * iva_pct / 100
    irpf_amount = base_total * irpf_pct / 100 if irpf_pct else None
    total = base_total + iva_amount - (irpf_amount or 0.0)
    return {
        "subtotal": round(base_total, 2),
        "iva_amount": round(iva_amount, 2),
        "irpf_amount": round(irpf_amount, 2) if irpf_amount is not None else None,
        "total": round(total, 2),
    }


def _invoice_to_out(inv: Invoice) -> InvoiceOut:
    return InvoiceOut(
        id=inv.id,
        movement_id=inv.movement_id,
        invoice_number=inv.invoice_number,
        invoice_date=str(inv.invoice_date),
        product_description=inv.product_description,
        quantity=inv.quantity,
        unit_price=inv.unit_price,
        discount_pct=inv.discount_pct,
        iva_pct=inv.iva_pct,
        irpf_pct=inv.irpf_pct,
        iva_exento=inv.iva_exento,
        order_date=str(inv.order_date) if inv.order_date else None,
        amazon_order_id=inv.amazon_order_id,
        payment_method=inv.payment_method,
        shipping_cost=inv.shipping_cost,
        subtotal=inv.subtotal,
        iva_amount=inv.iva_amount,
        irpf_amount=inv.irpf_amount,
        total=inv.total,
        seller_legal_name=inv.seller_legal_name,
        seller_nif_cif=inv.seller_nif_cif,
        seller_address=inv.seller_address,
        created_at=inv.created_at.isoformat(),
        updated_at=inv.updated_at.isoformat(),
    )


def _build_invoice_html(inv: Invoice) -> str:
    def fmt_eur(v):
        try:
            return f"{float(v):,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")
        except Exception:
            return "0,00 €"

    discount_row = ""
    if inv.discount_pct:
        discount_row = f"<tr><td>Descuento</td><td></td><td></td><td>{inv.discount_pct:.1f}%</td><td></td></tr>"

    irpf_row = ""
    if inv.irpf_pct and inv.irpf_amount is not None:
        irpf_row = f"<tr><td>IRPF ({inv.irpf_pct:.1f}%)</td><td class='amount neg'>- {fmt_eur(inv.irpf_amount)}</td></tr>"

    iva_note = "Operación exenta de IVA" if inv.iva_exento else f"IVA {inv.iva_pct:.0f}%: {fmt_eur(inv.iva_amount)}"

    order_row = ""
    if inv.amazon_order_id:
        order_row = f"<p><strong>Nº Pedido Amazon:</strong> {inv.amazon_order_id}</p>"
    if inv.order_date:
        order_row += f"<p><strong>Fecha Pedido:</strong> {inv.order_date}</p>"

    seller_addr = inv.seller_address or ""
    seller_block = f"""
        <p><strong>{inv.seller_legal_name or ''}</strong></p>
        <p>NIF/CIF: {inv.seller_nif_cif or ''}</p>
        <p>{seller_addr}</p>
    """

    html = f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<style>
  body {{ font-family: Arial, sans-serif; font-size: 12px; color: #1e1e2e; margin: 40px; }}
  h1 {{ font-size: 20px; color: #10b981; }}
  .header {{ display: flex; justify-content: space-between; margin-bottom: 24px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 16px 0; }}
  th {{ background: #f3f4f6; text-align: left; padding: 8px; border-bottom: 2px solid #e5e7eb; }}
  td {{ padding: 8px; border-bottom: 1px solid #e5e7eb; }}
  .amount {{ text-align: right; }}
  .neg {{ color: #dc2626; }}
  .total-row {{ font-size: 15px; font-weight: bold; color: #10b981; }}
  .section {{ margin-top: 16px; padding: 12px; background: #fafafa; border-radius: 6px; }}
  .label {{ color: #6b7280; font-size: 11px; }}
</style>
</head>
<body>
<div class="header">
  <div>
    <h1>FACTURA</h1>
    <p class="label">Número: <strong>{inv.invoice_number}</strong></p>
    <p class="label">Fecha: {inv.invoice_date}</p>
  </div>
  <div style="text-align:right">
    {seller_block}
  </div>
</div>

<table>
  <thead>
    <tr>
      <th>Descripción</th>
      <th>Cant.</th>
      <th>Precio unit.</th>
      <th>Descuento</th>
      <th class="amount">Subtotal</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td>{inv.product_description}</td>
      <td>{inv.quantity:g}</td>
      <td>{fmt_eur(inv.unit_price)}</td>
      <td>{f'{inv.discount_pct:.1f}%' if inv.discount_pct else '—'}</td>
      <td class="amount">{fmt_eur(inv.quantity * inv.unit_price)}</td>
    </tr>
    {discount_row}
  </tbody>
</table>

<div class="section">
  <table>
    <tr><td>Base imponible</td><td class="amount">{fmt_eur(inv.subtotal)}</td></tr>
    <tr><td>{iva_note}</td><td class="amount">{fmt_eur(inv.iva_amount)}</td></tr>
    {irpf_row}
    <tr class="total-row"><td>TOTAL</td><td class="amount">{fmt_eur(inv.total)}</td></tr>
  </table>
</div>

<div class="section">
  {order_row}
</div>
</body>
</html>"""
    return html


def _generate_pdf_sync(html: str) -> bytes:
    from weasyprint import HTML
    return HTML(string=html).write_pdf()


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("", response_model=list[InvoiceOut])
async def list_invoices(
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    result = await session.execute(
        select(Invoice).where(Invoice.user_id == user.id).order_by(Invoice.invoice_date.desc())
    )
    return [_invoice_to_out(inv) for inv in result.scalars().all()]


@router.post("", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED)
async def create_invoice(
    data: InvoiceCreateIn,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    # Check billing enabled
    result = await session.execute(
        select(BillingConfig).where(BillingConfig.user_id == user.id).with_for_update()
    )
    cfg = result.scalar_one_or_none()
    if cfg is None or not cfg.enabled:
        raise HTTPException(status_code=400, detail="La facturación automática no está habilitada")

    # Check movement doesn't already have invoice
    existing = await session.execute(
        select(Invoice).where(Invoice.movement_id == data.movement_id)
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Ya existe una factura para este movimiento")

    # Build invoice number and increment counter atomically
    prefix = cfg.invoice_prefix or "FAC-"
    next_num = cfg.invoice_next_number
    invoice_number = f"{prefix}{str(next_num).zfill(4)}"
    cfg.invoice_next_number = next_num + 1
    cfg.updated_at = datetime.utcnow()

    inv_date = date.fromisoformat(data.invoice_date) if data.invoice_date else date.today()
    order_date = date.fromisoformat(data.order_date) if data.order_date else None

    totals = _calc_totals(
        data.quantity, data.unit_price, data.discount_pct,
        data.shipping_cost, data.iva_pct, data.irpf_pct, data.iva_exento
    )

    seller_address_parts = [
        cfg.address_street or "", cfg.address_number or "",
        cfg.address_zip or "", cfg.address_city or "", cfg.address_country or ""
    ]
    seller_address = " ".join(p for p in seller_address_parts if p).strip()

    inv = Invoice(
        id=str(uuid.uuid4()),
        user_id=user.id,
        movement_id=data.movement_id,
        invoice_number=invoice_number,
        invoice_date=inv_date,
        product_description=data.product_description,
        quantity=data.quantity,
        unit_price=data.unit_price,
        discount_pct=data.discount_pct,
        iva_pct=data.iva_pct,
        irpf_pct=data.irpf_pct,
        iva_exento=data.iva_exento,
        order_date=order_date,
        amazon_order_id=data.amazon_order_id,
        payment_method=data.payment_method,
        shipping_cost=data.shipping_cost,
        subtotal=totals["subtotal"],
        iva_amount=totals["iva_amount"],
        irpf_amount=totals["irpf_amount"],
        total=totals["total"],
        seller_legal_name=cfg.legal_name,
        seller_nif_cif=cfg.nif_cif,
        seller_address=seller_address,
    )
    session.add(inv)
    await session.commit()
    await session.refresh(inv)
    return _invoice_to_out(inv)


@router.get("/{movement_id}", response_model=InvoiceOut)
async def get_invoice_by_movement(
    movement_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    result = await session.execute(
        select(Invoice).where(
            Invoice.movement_id == movement_id,
            Invoice.user_id == user.id,
        )
    )
    inv = result.scalar_one_or_none()
    if inv is None:
        raise HTTPException(status_code=404, detail="Factura no encontrada")
    return _invoice_to_out(inv)


@router.put("/{invoice_id}", response_model=InvoiceOut)
async def update_invoice(
    invoice_id: str,
    data: InvoiceUpdateIn,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    result = await session.execute(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.user_id == user.id)
    )
    inv = result.scalar_one_or_none()
    if inv is None:
        raise HTTPException(status_code=404, detail="Factura no encontrada")

    if data.invoice_date is not None:
        inv.invoice_date = date.fromisoformat(data.invoice_date)
    if data.product_description is not None:
        inv.product_description = data.product_description
    if data.quantity is not None:
        inv.quantity = data.quantity
    if data.unit_price is not None:
        inv.unit_price = data.unit_price
    if data.discount_pct is not None:
        inv.discount_pct = data.discount_pct
    if data.iva_pct is not None:
        inv.iva_pct = data.iva_pct
    if data.irpf_pct is not None:
        inv.irpf_pct = data.irpf_pct
    if data.iva_exento is not None:
        inv.iva_exento = data.iva_exento
    if data.order_date is not None:
        inv.order_date = date.fromisoformat(data.order_date)
    if data.amazon_order_id is not None:
        inv.amazon_order_id = data.amazon_order_id
    if data.payment_method is not None:
        inv.payment_method = data.payment_method
    if data.shipping_cost is not None:
        inv.shipping_cost = data.shipping_cost

    totals = _calc_totals(
        inv.quantity, inv.unit_price, inv.discount_pct,
        inv.shipping_cost, inv.iva_pct, inv.irpf_pct, inv.iva_exento
    )
    inv.subtotal = totals["subtotal"]
    inv.iva_amount = totals["iva_amount"]
    inv.irpf_amount = totals["irpf_amount"]
    inv.total = totals["total"]
    inv.updated_at = datetime.utcnow()

    await session.commit()
    await session.refresh(inv)
    return _invoice_to_out(inv)


@router.delete("/{invoice_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_invoice(
    invoice_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    result = await session.execute(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.user_id == user.id)
    )
    inv = result.scalar_one_or_none()
    if inv is None:
        raise HTTPException(status_code=404, detail="Factura no encontrada")
    await session.delete(inv)
    await session.commit()


@router.get("/{invoice_id}/pdf")
async def download_invoice_pdf(
    invoice_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
):
    result = await session.execute(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.user_id == user.id)
    )
    inv = result.scalar_one_or_none()
    if inv is None:
        raise HTTPException(status_code=404, detail="Factura no encontrada")

    html = _build_invoice_html(inv)
    loop = asyncio.get_event_loop()
    pdf_bytes = await loop.run_in_executor(_pdf_executor, partial(_generate_pdf_sync, html))

    filename = f"factura-{inv.invoice_number}.pdf"
    return StreamingResponse(
        iter([pdf_bytes]),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
