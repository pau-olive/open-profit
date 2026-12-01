"""add created_at to productos_scrapeados

Revision ID: r1s2t3u4v5w6
Revises: q1r2s3t4u5v6
Create Date: 2026-05-19
"""
from alembic import op
import sqlalchemy as sa

revision = 'r1s2t3u4v5w6'
down_revision = 'q1r2s3t4u5v6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'productos_scrapeados',
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_productos_scrapeados_created_at', 'productos_scrapeados', ['created_at'])
    # Rellenar con fecha_scraping para los registros existentes (mejor aproximación)
    op.execute("UPDATE productos_scrapeados SET created_at = fecha_scraping WHERE created_at IS NULL")


def downgrade():
    op.drop_index('ix_productos_scrapeados_created_at', table_name='productos_scrapeados')
    op.drop_column('productos_scrapeados', 'created_at')
