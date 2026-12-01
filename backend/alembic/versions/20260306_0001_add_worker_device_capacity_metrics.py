"""add worker device capacity metrics

Revision ID: 20260306_0001
Revises: 20260303_0004
Create Date: 2026-03-06

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260306_0001"
down_revision = "20260303_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("worker_devices", sa.Column("cpu_cores", sa.Integer(), nullable=True))
    op.add_column("worker_devices", sa.Column("ram_used_mb", sa.Integer(), nullable=True))
    op.add_column("worker_devices", sa.Column("ram_total_mb", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("worker_devices", "ram_total_mb")
    op.drop_column("worker_devices", "ram_used_mb")
    op.drop_column("worker_devices", "cpu_cores")
