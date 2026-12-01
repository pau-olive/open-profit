"""add ean to productos_scrapeados

Revision ID: p1q2r3s4t5u6
Revises: o1p2q3r4s5t6
Create Date: 2026-05-16
"""
from alembic import op
import sqlalchemy as sa

revision = 'p1q2r3s4t5u6'
down_revision = 'o1p2q3r4s5t6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('productos_scrapeados', sa.Column('ean', sa.String(), nullable=True))


def downgrade():
    op.drop_column('productos_scrapeados', 'ean')
