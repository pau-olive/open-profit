"""add url_order to worker_devices

Revision ID: a1b2c3d4e5f6
Revises: f9a8b7c6d5e4
Create Date: 2026-05-03 21:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '20260503_url_order'
down_revision: Union[str, Sequence[str], None] = '20260503_0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'worker_devices',
        sa.Column('url_order', sa.String(), nullable=False, server_default='mixto'),
    )


def downgrade() -> None:
    op.drop_column('worker_devices', 'url_order')
