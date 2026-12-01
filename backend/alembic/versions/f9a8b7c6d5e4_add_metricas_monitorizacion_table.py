"""add metricas_monitorizacion table

Revision ID: f9a8b7c6d5e4
Revises: 7dea2b71a388
Create Date: 2025-07-11

Nota:
- Este archivo estaba vacío y rompía Alembic (no podía inferir revision id).
- Se deja como no-op para desbloquear la cadena de migraciones.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f9a8b7c6d5e4"
down_revision: Union[str, Sequence[str], None] = "7dea2b71a388"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
	"""Upgrade schema."""
	# No-op (ver nota en docstring).
	pass


def downgrade() -> None:
	"""Downgrade schema."""
	# No-op (ver nota en docstring).
	pass

