"""add worker device access key plaintext

Revision ID: 20260303_0003
Revises: 20260303_0002
Create Date: 2026-03-03

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260303_0003"
down_revision = "20260303_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("worker_devices", sa.Column("access_key_plain", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("worker_devices", "access_key_plain")
