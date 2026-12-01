"""add worker device synced_at

Revision ID: 20260308_0001
Revises: 20260306_0001
Create Date: 2026-03-08

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260308_0001"
down_revision = "20260306_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("worker_devices", sa.Column("synced_at", sa.DateTime(), nullable=True))
    op.create_index("ix_worker_devices_synced_at", "worker_devices", ["synced_at"], unique=False)

    # Keep existing installations working: mark all current devices as synced.
    op.execute("UPDATE worker_devices SET synced_at = COALESCE(synced_at, created_at)")


def downgrade() -> None:
    op.drop_index("ix_worker_devices_synced_at", table_name="worker_devices")
    op.drop_column("worker_devices", "synced_at")
