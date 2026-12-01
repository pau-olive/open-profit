"""add worker report receipts

Revision ID: 20260303_0001
Revises: 20260302_0002
Create Date: 2026-03-03

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260303_0001"
down_revision = "20260302_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "worker_report_receipts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("idempotency_key", sa.String(), nullable=False),
        sa.Column("device_id", sa.String(), sa.ForeignKey("worker_devices.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="started"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("response", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.UniqueConstraint("idempotency_key", name="uq_worker_report_idempotency_key"),
    )

    op.create_index(
        "ix_worker_report_receipts_idempotency_key",
        "worker_report_receipts",
        ["idempotency_key"],
        unique=False,
    )
    op.create_index("ix_worker_report_receipts_device_id", "worker_report_receipts", ["device_id"], unique=False)
    op.create_index("ix_worker_report_receipts_kind", "worker_report_receipts", ["kind"], unique=False)
    op.create_index("ix_worker_report_receipts_status", "worker_report_receipts", ["status"], unique=False)
    op.create_index("ix_worker_report_receipts_created_at", "worker_report_receipts", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_worker_report_receipts_created_at", table_name="worker_report_receipts")
    op.drop_index("ix_worker_report_receipts_status", table_name="worker_report_receipts")
    op.drop_index("ix_worker_report_receipts_kind", table_name="worker_report_receipts")
    op.drop_index("ix_worker_report_receipts_device_id", table_name="worker_report_receipts")
    op.drop_index("ix_worker_report_receipts_idempotency_key", table_name="worker_report_receipts")
    op.drop_table("worker_report_receipts")
