"""add productos_ignorados_usuario and parejas_producto_baneadas

Revision ID: 20260506_0001
Revises: g1h2i3j4k5l6
Create Date: 2026-05-06

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260506_0001"
down_revision: Union[str, None] = "g1h2i3j4k5l6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "productos_ignorados_usuario",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("comparacion_id", sa.Integer(), sa.ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "comparacion_id", name="uq_ignorado_user_comp"),
    )

    op.create_table(
        "parejas_producto_baneadas",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("producto_id", sa.String(), sa.ForeignKey("productos_scrapeados.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amazon_url", sa.String(), nullable=False),
        sa.Column("votos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("producto_id", "amazon_url", name="uq_pareja_baneada"),
    )


def downgrade() -> None:
    op.drop_table("parejas_producto_baneadas")
    op.drop_table("productos_ignorados_usuario")
