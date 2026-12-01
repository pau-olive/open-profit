"""add worker os_platform

Revision ID: 20260312_0001
Revises: 20260308_0003
Create Date: 2026-03-12 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260312_0001"
down_revision = "20260308_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("worker_devices", sa.Column("os_platform", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("worker_devices", "os_platform")
