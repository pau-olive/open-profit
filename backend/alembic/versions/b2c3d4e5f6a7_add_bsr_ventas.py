"""add bsr ventas

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-04-26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Añadir columnas BSR a comparaciones_price_checks
    with op.batch_alter_table("comparaciones_price_checks") as batch_op:
        batch_op.add_column(sa.Column("bsr", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("bsr_categoria", sa.String(200), nullable=True))
        batch_op.add_column(sa.Column("badge_compras", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("num_reseñas", sa.Integer(), nullable=True))

    # Añadir override de ventas a comparaciones_amazon
    with op.batch_alter_table("comparaciones_amazon") as batch_op:
        batch_op.add_column(sa.Column("ventas_estimadas_override", sa.Integer(), nullable=True))

    # Tabla bsr_snapshots
    op.create_table(
        "bsr_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("comparacion_id", sa.Integer(), nullable=True),
        sa.Column("asin", sa.String(20), nullable=False),
        sa.Column("bsr", sa.Integer(), nullable=False),
        sa.Column("bsr_categoria", sa.String(200), nullable=True),
        sa.Column("badge_compras", sa.Integer(), nullable=True),
        sa.Column("num_reseñas", sa.Integer(), nullable=True),
        sa.Column("precio", sa.Float(), nullable=True),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["comparacion_id"], ["comparaciones_amazon.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_bsr_snapshots_comparacion_id", "bsr_snapshots", ["comparacion_id"])
    op.create_index("ix_bsr_snapshots_asin", "bsr_snapshots", ["asin"])
    op.create_index("ix_bsr_snapshots_checked_at", "bsr_snapshots", ["checked_at"])

    # Tabla bsr_calibration_data
    op.create_table(
        "bsr_calibration_data",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("comparacion_id", sa.Integer(), nullable=True),
        sa.Column("asin", sa.String(20), nullable=False),
        sa.Column("bsr_en_el_momento", sa.Integer(), nullable=False),
        sa.Column("categoria", sa.String(200), nullable=True),
        sa.Column("mercado", sa.String(10), nullable=True),
        sa.Column("ventas_reales_mes", sa.Integer(), nullable=False),
        sa.Column("fuente", sa.String(30), nullable=False),
        sa.Column("usuario_id", sa.Integer(), nullable=True),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["comparacion_id"], ["comparaciones_amazon.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["usuario_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_bsr_calibration_data_comparacion_id", "bsr_calibration_data", ["comparacion_id"])
    op.create_index("ix_bsr_calibration_data_asin", "bsr_calibration_data", ["asin"])

    # Tabla category_multipliers
    op.create_table(
        "category_multipliers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("categoria_raw", sa.String(200), nullable=False),
        sa.Column("mercado", sa.String(10), nullable=False),
        sa.Column("ratio", sa.Float(), nullable=False),
        sa.Column("num_samples", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("categoria_raw", "mercado"),
    )
    op.create_index("ix_category_multipliers_categoria_raw", "category_multipliers", ["categoria_raw"])


def downgrade() -> None:
    op.drop_table("category_multipliers")
    op.drop_table("bsr_calibration_data")
    op.drop_table("bsr_snapshots")

    with op.batch_alter_table("comparaciones_amazon") as batch_op:
        batch_op.drop_column("ventas_estimadas_override")

    with op.batch_alter_table("comparaciones_price_checks") as batch_op:
        batch_op.drop_column("num_reseñas")
        batch_op.drop_column("badge_compras")
        batch_op.drop_column("bsr_categoria")
        batch_op.drop_column("bsr")
