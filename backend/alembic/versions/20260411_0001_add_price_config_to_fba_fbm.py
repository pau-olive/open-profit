"""add price config columns to fba and fbm lists

Revision ID: 20260411_0001
Revises: 20260401_0001
Create Date: 2026-04-11 00:01:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260411_0001"
down_revision = "20260401_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("comparaciones_fba", "comparaciones_fbm"):
        op.add_column(table, sa.Column("precio_subida", sa.Float(), nullable=True))
        op.add_column(table, sa.Column("precio_min", sa.Float(), nullable=True))
        op.add_column(table, sa.Column("precio_max", sa.Float(), nullable=True))


def downgrade() -> None:
    for table in ("comparaciones_fba", "comparaciones_fbm"):
        op.drop_column(table, "precio_max")
        op.drop_column(table, "precio_min")
        op.drop_column(table, "precio_subida")
