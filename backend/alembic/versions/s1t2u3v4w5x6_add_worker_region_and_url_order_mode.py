"""add worker region and url_order_mode

Revision ID: s1t2u3v4w5x6
Revises: r1s2t3u4v5w6
Create Date: 2026-05-19 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "s1t2u3v4w5x6"
down_revision = "r1s2t3u4v5w6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "worker_devices",
        sa.Column("url_order_mode", sa.String(), nullable=False, server_default="manual"),
    )
    op.add_column(
        "worker_devices",
        sa.Column("region", sa.String(10), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("worker_devices", "url_order_mode")
    op.drop_column("worker_devices", "region")
