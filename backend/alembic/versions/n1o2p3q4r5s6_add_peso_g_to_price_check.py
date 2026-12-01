"""add peso_g to comparaciones_price_checks

Revision ID: n1o2p3q4r5s6
Revises: m1n2o3p4q5r6
Create Date: 2026-05-12
"""
from alembic import op
import sqlalchemy as sa

revision = 'n1o2p3q4r5s6'
down_revision = 'm1n2o3p4q5r6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('comparaciones_price_checks',
                  sa.Column('peso_g', sa.Integer(), nullable=True))


def downgrade():
    op.drop_column('comparaciones_price_checks', 'peso_g')
