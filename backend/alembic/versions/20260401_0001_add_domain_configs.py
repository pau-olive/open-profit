"""add domain configs

Revision ID: 20260401_0001
Revises: 20260312_0001
Create Date: 2026-04-01 00:01:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260401_0001"
down_revision = "20260312_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "domain_configs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("domain", sa.String(length=255), nullable=False),
        sa.Column("scrape_script", sa.Text(), nullable=False, server_default=""),
        sa.Column("normalize_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("scrape_script_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_domain_configs_domain"), "domain_configs", ["domain"], unique=True)
    op.create_index(op.f("ix_domain_configs_updated_at"), "domain_configs", ["updated_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_domain_configs_updated_at"), table_name="domain_configs")
    op.drop_index(op.f("ix_domain_configs_domain"), table_name="domain_configs")
    op.drop_table("domain_configs")