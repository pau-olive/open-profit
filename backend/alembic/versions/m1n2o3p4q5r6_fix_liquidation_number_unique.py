"""fix accounting_liquidations unique constraint to include marketplace

Revision ID: m1n2o3p4q5r6
Revises: l1m2n3o4p5q6
Create Date: 2026-05-10
"""
from alembic import op

revision = 'm1n2o3p4q5r6'
down_revision = 'l1m2n3o4p5q6'
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint('uq_accounting_liquidations_user_number', 'accounting_liquidations', type_='unique')
    op.create_unique_constraint(
        'uq_accounting_liquidations_user_marketplace_number',
        'accounting_liquidations',
        ['user_id', 'marketplace', 'number'],
    )


def downgrade():
    op.drop_constraint('uq_accounting_liquidations_user_marketplace_number', 'accounting_liquidations', type_='unique')
    op.create_unique_constraint(
        'uq_accounting_liquidations_user_number',
        'accounting_liquidations',
        ['user_id', 'number'],
    )
