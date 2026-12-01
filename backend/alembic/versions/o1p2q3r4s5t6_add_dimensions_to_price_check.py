"""add dimensions to price check

Revision ID: o1p2q3r4s5t6
Revises: n1o2p3q4r5s6
Create Date: 2026-05-13
"""
from alembic import op
import sqlalchemy as sa

revision = 'o1p2q3r4s5t6'
down_revision = 'n1o2p3q4r5s6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('comparaciones_price_checks', sa.Column('largo_cm', sa.Float(), nullable=True))
    op.add_column('comparaciones_price_checks', sa.Column('ancho_cm', sa.Float(), nullable=True))
    op.add_column('comparaciones_price_checks', sa.Column('alto_cm',  sa.Float(), nullable=True))


def downgrade():
    op.drop_column('comparaciones_price_checks', 'alto_cm')
    op.drop_column('comparaciones_price_checks', 'ancho_cm')
    op.drop_column('comparaciones_price_checks', 'largo_cm')
