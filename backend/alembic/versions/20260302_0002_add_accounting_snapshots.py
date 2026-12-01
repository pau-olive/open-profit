"""add accounting snapshots

Revision ID: 20260302_0002
Revises: 20260302_0001
Create Date: 2026-03-02

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260302_0002"
down_revision = "20260302_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounting_snapshots",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("user_id", "snapshot_date", name="uq_accounting_snapshots_user_date"),
    )
    op.create_index("ix_accounting_snapshots_user_id", "accounting_snapshots", ["user_id"], unique=False)
    op.create_index("ix_accounting_snapshots_snapshot_date", "accounting_snapshots", ["snapshot_date"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_accounting_snapshots_snapshot_date", table_name="accounting_snapshots")
    op.drop_index("ix_accounting_snapshots_user_id", table_name="accounting_snapshots")
    op.drop_table("accounting_snapshots")
