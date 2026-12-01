"""moneda y precio_original en productos_scrapeados

Los precios de proveedores que no facturan en euros entraban como si lo
hicieran: el parseo borra el simbolo y el calculo de rentabilidad es en euros.
Medido el 2026-10-01: 15 de 270 tiendas configuradas facturan en SEK, GBP, HUF
o CZK, y sus comparaciones con Amazon eran falsas en los dos sentidos (1.000 kr
= 87 EUR entraba como 1.000 EUR y no se detectaba nunca como rentable; 100 GBP
= 117 EUR entraba como 100 EUR e inflaba el margen).

`precio_proveedor` queda siempre en euros; `precio_original` guarda el importe
en la moneda del proveedor y `moneda` dice cual es. Conversion en
app/moneda_utils.py con tasas del BCE.

Revision ID: a1c4e7moneda
Revises: u1v2w3x4y5z6
"""
from alembic import op
import sqlalchemy as sa

revision = "a1c4e7moneda"
down_revision = 'u1v2w3x4y5z6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("productos_scrapeados",
                  sa.Column("moneda", sa.String(length=3), nullable=False, server_default="EUR"))
    op.add_column("productos_scrapeados",
                  sa.Column("precio_original", sa.Float(), nullable=True))


def downgrade():
    op.drop_column("productos_scrapeados", "precio_original")
    op.drop_column("productos_scrapeados", "moneda")
