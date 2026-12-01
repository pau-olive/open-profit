"""add accounting tables

Revision ID: 20260302_0001
Revises: 20260224_0500
Create Date: 2026-03-02

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260302_0001"
down_revision = "20260224_0500"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounting_liquidations",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("start", sa.Date(), nullable=False),
        sa.Column("end", sa.Date(), nullable=True),
        sa.Column("status", sa.String(), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("user_id", "number", name="uq_accounting_liquidations_user_number"),
    )
    op.create_index("ix_accounting_liquidations_user_id", "accounting_liquidations", ["user_id"], unique=False)
    op.create_index("ix_accounting_liquidations_status", "accounting_liquidations", ["status"], unique=False)

    op.create_table(
        "accounting_movements",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "liquidation_id",
            sa.String(),
            sa.ForeignKey("accounting_liquidations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("channel", sa.String(), nullable=False, server_default=""),
        sa.Column("category", sa.String(), nullable=True),
        sa.Column("description", sa.String(), nullable=False, server_default=""),
        sa.Column("amazon_aligned", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("meta", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
    )

    op.create_index("ix_accounting_movements_user_id", "accounting_movements", ["user_id"], unique=False)
    op.create_index("ix_accounting_movements_liquidation_id", "accounting_movements", ["liquidation_id"], unique=False)
    op.create_index("ix_accounting_movements_type", "accounting_movements", ["type"], unique=False)
    op.create_index("ix_accounting_movements_date", "accounting_movements", ["date"], unique=False)
    op.create_index("ix_accounting_movements_created_at", "accounting_movements", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_accounting_movements_created_at", table_name="accounting_movements")
    op.drop_index("ix_accounting_movements_date", table_name="accounting_movements")
    op.drop_index("ix_accounting_movements_type", table_name="accounting_movements")
    op.drop_index("ix_accounting_movements_liquidation_id", table_name="accounting_movements")
    op.drop_index("ix_accounting_movements_user_id", table_name="accounting_movements")
    op.drop_table("accounting_movements")

    op.drop_index("ix_accounting_liquidations_status", table_name="accounting_liquidations")
    op.drop_index("ix_accounting_liquidations_user_id", table_name="accounting_liquidations")
    op.drop_table("accounting_liquidations")
