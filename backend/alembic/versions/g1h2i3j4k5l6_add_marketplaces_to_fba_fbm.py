"""add marketplaces to fba fbm

Revision ID: g1h2i3j4k5l6
Revises: c3d4e5f6a7b8
Create Date: 2026-05-06

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "g1h2i3j4k5l6"
down_revision: Union[str, None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("comparaciones_fba") as batch_op:
        batch_op.add_column(sa.Column("marketplaces", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("precios_por_mercado", sa.JSON(), nullable=True))

    with op.batch_alter_table("comparaciones_fbm") as batch_op:
        batch_op.add_column(sa.Column("marketplaces", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("precios_por_mercado", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("comparaciones_fba") as batch_op:
        batch_op.drop_column("precios_por_mercado")
        batch_op.drop_column("marketplaces")

    with op.batch_alter_table("comparaciones_fbm") as batch_op:
        batch_op.drop_column("precios_por_mercado")
        batch_op.drop_column("marketplaces")
