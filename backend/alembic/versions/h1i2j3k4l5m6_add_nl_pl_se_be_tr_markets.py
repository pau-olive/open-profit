"""Add NL/PL/SE/BE/TR market columns to price_check and price_history tables.

Revision ID: h1i2j3k4l5m6
Revises: g1h2i3j4k5l6
Create Date: 2026-05-07 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'h1i2j3k4l5m6'
down_revision = 'g1h2i3j4k5l6'
branch_labels = None
depends_on = None

_NEW_COLS = ["nl", "pl", "se", "be", "tr"]


def upgrade():
    for tbl in ("comparaciones_price_checks", "comparaciones_price_history"):
        for code in _NEW_COLS:
            op.add_column(tbl, sa.Column(f"price_{code}", sa.Float(), nullable=True))
            op.add_column(tbl, sa.Column(f"available_{code}", sa.Boolean(), nullable=True))


def downgrade():
    for tbl in ("comparaciones_price_checks", "comparaciones_price_history"):
        for code in _NEW_COLS:
            op.drop_column(tbl, f"price_{code}")
            op.drop_column(tbl, f"available_{code}")
