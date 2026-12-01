"""add marketplace to accounting liquidations and movements

Revision ID: l1m2n3o4p5q6
Revises: k1l2m3n4o5p6
Create Date: 2026-05-10
"""
from alembic import op
import sqlalchemy as sa

revision = 'l1m2n3o4p5q6'
down_revision = 'k1l2m3n4o5p6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('accounting_liquidations',
        sa.Column('marketplace', sa.String(), nullable=True, server_default=None))
    op.add_column('accounting_movements',
        sa.Column('marketplace', sa.String(), nullable=True, server_default=None))
    op.create_index('ix_accounting_liquidations_marketplace', 'accounting_liquidations', ['marketplace'])
    op.create_index('ix_accounting_movements_marketplace', 'accounting_movements', ['marketplace'])


def downgrade():
    op.drop_index('ix_accounting_movements_marketplace', 'accounting_movements')
    op.drop_index('ix_accounting_liquidations_marketplace', 'accounting_liquidations')
    op.drop_column('accounting_movements', 'marketplace')
    op.drop_column('accounting_liquidations', 'marketplace')
