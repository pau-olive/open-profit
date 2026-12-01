"""add reclamaciones table

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-05-01
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "reclamaciones",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("texto", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_reclamaciones_user_id", "reclamaciones", ["user_id"])
    op.create_index("ix_reclamaciones_created_at", "reclamaciones", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_reclamaciones_created_at", table_name="reclamaciones")
    op.drop_index("ix_reclamaciones_user_id", table_name="reclamaciones")
    op.drop_table("reclamaciones")
