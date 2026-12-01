"""add worker device automation profile

Revision ID: 20260308_0002
Revises: 20260308_0001
Create Date: 2026-03-08

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260308_0002"
down_revision = "20260308_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "worker_devices",
        sa.Column("automation_profile", sa.String(), nullable=False, server_default="manual"),
    )


def downgrade() -> None:
    op.drop_column("worker_devices", "automation_profile")
