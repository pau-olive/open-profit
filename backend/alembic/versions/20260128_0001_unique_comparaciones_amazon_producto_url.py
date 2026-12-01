"""unique comparaciones_amazon producto_id+url

Revision ID: 20260128_0001
Revises: 20260127_1200
Create Date: 2026-01-28

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260128_0001"
down_revision = "20260127_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Normalizar URLs existentes a formato /dp/ASIN cuando sea posible.
    # Esto reduce duplicados históricos por variantes (/gp/product/, query params, etc.).
    op.execute(
        """
        UPDATE comparaciones_amazon
        SET url = 'https://www.amazon.es/dp/' || upper(substring(url from '([A-Za-z0-9]{10})'))
        WHERE url IS NOT NULL
          AND url ~* '([A-Za-z0-9]{10})'
        """
    )

    # Eliminar duplicados existentes manteniendo el menor id por (producto_id, url)
    op.execute(
        """
        DELETE FROM comparaciones_amazon a
        USING comparaciones_amazon b
        WHERE a.id > b.id
          AND a.producto_id = b.producto_id
          AND a.url = b.url
        """
    )

    op.create_unique_constraint(
        "uq_comparacion_producto_url",
        "comparaciones_amazon",
        ["producto_id", "url"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_comparacion_producto_url",
        "comparaciones_amazon",
        type_="unique",
    )
