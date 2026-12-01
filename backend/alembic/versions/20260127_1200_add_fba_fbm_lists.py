"""add fba/fbm lists

Revision ID: 20260127_1200
Revises: f9a8b7c6d5e4
Create Date: 2026-01-27

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260127_1200"
down_revision = "f9a8b7c6d5e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "comparaciones_fba",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("comparacion_id", sa.Integer(), sa.ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("aprobado_id", sa.String(), sa.ForeignKey("productos_aprobados.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("fecha_creacion", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("comparacion_id", name="uq_comparaciones_fba_comparacion_id"),
    )

    op.create_table(
        "comparaciones_fbm",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("comparacion_id", sa.Integer(), sa.ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("aprobado_id", sa.String(), sa.ForeignKey("productos_aprobados.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("fecha_creacion", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("comparacion_id", name="uq_comparaciones_fbm_comparacion_id"),
    )


def downgrade() -> None:
    op.drop_table("comparaciones_fbm")
    op.drop_table("comparaciones_fba")
