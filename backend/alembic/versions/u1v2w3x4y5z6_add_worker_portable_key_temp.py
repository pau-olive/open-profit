"""add worker portable key temp fields

Revision ID: u1v2w3x4y5z6
Revises: t1u2v3w4x5y6
Create Date: 2026-05-26
"""
from alembic import op
import sqlalchemy as sa

revision = 'u1v2w3x4y5z6'
down_revision = 't1u2v3w4x5y6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('worker_devices', sa.Column('access_key_plain_temp', sa.String(), nullable=True))
    op.add_column('worker_devices', sa.Column('access_key_plain_temp_expires', sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column('worker_devices', 'access_key_plain_temp_expires')
    op.drop_column('worker_devices', 'access_key_plain_temp')
