"""add user activity tracking tables

Revision ID: q1r2s3t4u5v6
Revises: p1q2r3s4t5u6
Create Date: 2026-05-19
"""
from alembic import op
import sqlalchemy as sa

revision = 'q1r2s3t4u5v6'
down_revision = 'p1q2r3s4t5u6'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'user_activity',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('event_type', sa.String(30), nullable=False, index=True),
        sa.Column('tab', sa.String(50), nullable=True, index=True),
        sa.Column('action', sa.String(100), nullable=True),
        sa.Column('duration_s', sa.Integer(), nullable=True),
        sa.Column('extra', sa.Text(), nullable=True),
        sa.Column('ts', sa.DateTime(), nullable=False, index=True),
    )

    op.create_table(
        'user_product_views',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('comparacion_id', sa.Integer(), sa.ForeignKey('comparaciones_amazon.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('proveedor', sa.String(100), nullable=True, index=True),
        sa.Column('first_seen', sa.DateTime(), nullable=False),
        sa.Column('last_seen', sa.DateTime(), nullable=False),
        sa.Column('view_count', sa.Integer(), nullable=False, default=1),
        sa.UniqueConstraint('user_id', 'comparacion_id', name='uq_upv_user_comp'),
    )


def downgrade():
    op.drop_table('user_product_views')
    op.drop_table('user_activity')
