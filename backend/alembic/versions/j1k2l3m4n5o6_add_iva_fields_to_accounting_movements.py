"""Add IVA fields to accounting_movements table.

Revision ID: j1k2l3m4n5o6
Revises: i1j2k3l4m5n6
Create Date: 2026-05-07 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = 'j1k2l3m4n5o6'
down_revision = 'i1j2k3l4m5n6'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('accounting_movements', sa.Column('iva_pct', sa.Float(), nullable=True))
    op.add_column('accounting_movements', sa.Column('iva_amount', sa.Float(), nullable=True))
    op.add_column('accounting_movements', sa.Column('iva_base', sa.Float(), nullable=True))
    op.add_column('accounting_movements', sa.Column('iva_nota', sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column('accounting_movements', 'iva_nota')
    op.drop_column('accounting_movements', 'iva_base')
    op.drop_column('accounting_movements', 'iva_amount')
    op.drop_column('accounting_movements', 'iva_pct')
