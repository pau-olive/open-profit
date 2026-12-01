"""add EU marketplace prices to comparaciones_price_history

Revision ID: 20260503_0001
Revises: 20260424_0001
Create Date: 2026-05-03 00:01:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "20260503_0001"
down_revision = "20260424_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("comparaciones_price_history", sa.Column("price_de", sa.Float(), nullable=True))
    op.add_column("comparaciones_price_history", sa.Column("price_fr", sa.Float(), nullable=True))
    op.add_column("comparaciones_price_history", sa.Column("price_it", sa.Float(), nullable=True))
    op.add_column("comparaciones_price_history", sa.Column("price_uk", sa.Float(), nullable=True))
    op.add_column("comparaciones_price_history", sa.Column("available_de", sa.Boolean(), nullable=True))
    op.add_column("comparaciones_price_history", sa.Column("available_fr", sa.Boolean(), nullable=True))
    op.add_column("comparaciones_price_history", sa.Column("available_it", sa.Boolean(), nullable=True))
    op.add_column("comparaciones_price_history", sa.Column("available_uk", sa.Boolean(), nullable=True))


def downgrade() -> None:
    for col in ("available_uk", "available_it", "available_fr", "available_de",
                "price_uk", "price_it", "price_fr", "price_de"):
        op.drop_column("comparaciones_price_history", col)
