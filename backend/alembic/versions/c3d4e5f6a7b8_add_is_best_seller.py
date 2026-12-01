"""add is_best_seller to price check

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-04-27

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, None] = 'b2c3d4e5f6a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('comparaciones_price_checks') as batch_op:
        batch_op.add_column(sa.Column('is_best_seller', sa.Boolean(), nullable=False, server_default='false'))


def downgrade() -> None:
    with op.batch_alter_table('comparaciones_price_checks') as batch_op:
        batch_op.drop_column('is_best_seller')
