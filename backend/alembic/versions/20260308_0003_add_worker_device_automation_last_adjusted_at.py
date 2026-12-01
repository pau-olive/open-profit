"""add worker device automation last adjusted at

Revision ID: 20260308_0003
Revises: 20260308_0002
Create Date: 2026-03-08 21:35:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260308_0003"
down_revision = "20260308_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("worker_devices", sa.Column("automation_last_adjusted_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("worker_devices", "automation_last_adjusted_at")
