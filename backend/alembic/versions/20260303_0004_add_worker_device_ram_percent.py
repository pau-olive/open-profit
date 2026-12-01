"""add worker device ram percent

Revision ID: 20260303_0004
Revises: 20260303_0003
Create Date: 2026-03-03

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260303_0004"
down_revision = "20260303_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("worker_devices", sa.Column("ram_percent", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("worker_devices", "ram_percent")
