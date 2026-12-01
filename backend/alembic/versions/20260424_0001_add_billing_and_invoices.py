"""add billing_configs and invoices tables

Revision ID: 20260424_0001
Revises: 20260411_0001
Create Date: 2026-04-24 00:01:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260424_0001"
down_revision = "20260411_0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "billing_configs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("legal_name", sa.String(length=200), nullable=True),
        sa.Column("nif_cif", sa.String(length=30), nullable=True),
        sa.Column("address_street", sa.String(length=200), nullable=True),
        sa.Column("address_number", sa.String(length=20), nullable=True),
        sa.Column("address_zip", sa.String(length=20), nullable=True),
        sa.Column("address_city", sa.String(length=100), nullable=True),
        sa.Column("address_country", sa.String(length=100), nullable=True, server_default="España"),
        sa.Column("vat_intracomunitario", sa.String(length=30), nullable=True),
        sa.Column("iva_default", sa.Float(), nullable=False, server_default="21.0"),
        sa.Column("recargo_equivalencia", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("currency", sa.String(length=10), nullable=False, server_default="EUR"),
        sa.Column("invoice_prefix", sa.String(length=20), nullable=True, server_default="FAC-"),
        sa.Column("invoice_next_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("user_id", name="uq_billing_configs_user_id"),
    )
    op.create_index("ix_billing_configs_user_id", "billing_configs", ["user_id"])

    op.create_table(
        "invoices",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("movement_id", sa.String(), sa.ForeignKey("accounting_movements.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("invoice_number", sa.String(length=50), nullable=False),
        sa.Column("invoice_date", sa.Date(), nullable=False),
        sa.Column("product_description", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("quantity", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("unit_price", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("discount_pct", sa.Float(), nullable=True),
        sa.Column("iva_pct", sa.Float(), nullable=False, server_default="21.0"),
        sa.Column("irpf_pct", sa.Float(), nullable=True),
        sa.Column("iva_exento", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("order_date", sa.Date(), nullable=True),
        sa.Column("amazon_order_id", sa.String(length=30), nullable=True),
        sa.Column("payment_method", sa.String(length=50), nullable=False, server_default="Transferencia"),
        sa.Column("shipping_cost", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("subtotal", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("iva_amount", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("irpf_amount", sa.Float(), nullable=True),
        sa.Column("total", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("seller_legal_name", sa.String(length=200), nullable=True),
        sa.Column("seller_nif_cif", sa.String(length=30), nullable=True),
        sa.Column("seller_address", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("movement_id", name="uq_invoices_movement_id"),
    )
    op.create_index("ix_invoices_user_id", "invoices", ["user_id"])
    op.create_index("ix_invoices_movement_id", "invoices", ["movement_id"])


def downgrade():
    op.drop_table("invoices")
    op.drop_table("billing_configs")
