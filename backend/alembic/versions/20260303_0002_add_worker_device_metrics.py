"""add worker device metrics

Revision ID: 20260303_0002
Revises: 20260303_0001
Create Date: 2026-03-03

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260303_0002"
down_revision = "20260303_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("worker_devices", sa.Column("cpu_percent", sa.Float(), nullable=True))
    op.add_column("worker_devices", sa.Column("ram_mb", sa.Integer(), nullable=True))
    op.add_column("worker_devices", sa.Column("uptime_seconds", sa.Integer(), nullable=True))
    op.add_column("worker_devices", sa.Column("last_heartbeat", sa.DateTime(), nullable=True))

    op.create_index("ix_worker_devices_last_heartbeat", "worker_devices", ["last_heartbeat"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_worker_devices_last_heartbeat", table_name="worker_devices")

    op.drop_column("worker_devices", "last_heartbeat")
    op.drop_column("worker_devices", "uptime_seconds")
    op.drop_column("worker_devices", "ram_mb")
    op.drop_column("worker_devices", "cpu_percent")
