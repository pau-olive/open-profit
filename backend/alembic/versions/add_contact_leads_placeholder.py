# Migración placeholder (pendiente de apply real por infraestructura)
"""add contact_leads table"""
revision = "add_contact_leads"
down_revision = "20260411_0001"
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa

def upgrade():
    op.create_table(
        'contact_leads',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('email', sa.String(length=120), nullable=False),
        sa.Column('phone', sa.String(length=50), nullable=False),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='new', nullable=False)
    )

def downgrade():
    op.drop_table('contact_leads')
