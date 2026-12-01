"""add user username + created_at

Revision ID: 20260224_0500
Revises: 20260224_0405
Create Date: 2026-02-24

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260224_0500"
down_revision = "20260224_0405"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1) Añadir columnas como NULL para poder rellenar datos existentes
    op.add_column("user", sa.Column("username", sa.String(length=64), nullable=True))
    op.add_column(
        "user",
        sa.Column("created_at", sa.DateTime(), nullable=True, server_default=sa.text("now()")),
    )

    # 2) Rellenar created_at si faltaba
    op.execute('UPDATE "user" SET created_at = now() WHERE created_at IS NULL')

    # 3) Rellenar username a partir del email (local-part)
    op.execute(
        'UPDATE "user" '
        'SET username = lower(split_part(email, \'@\', 1)) '
        'WHERE (username IS NULL OR username = \'\')'
    )

    # 4) Resolver duplicados: añadir _<id> a los repetidos (excepto el primero)
    op.execute(
        'WITH ranked AS (\n'
        '  SELECT id, username, ROW_NUMBER() OVER (PARTITION BY username ORDER BY id) AS rn\n'
        '  FROM "user"\n'
        ')\n'
        'UPDATE "user" u\n'
        'SET username = u.username || \'_\' || u.id\n'
        'FROM ranked r\n'
        'WHERE u.id = r.id AND r.rn > 1'
    )

    # 5) Hacer NOT NULL y único
    op.alter_column("user", "username", existing_type=sa.String(length=64), nullable=False)
    op.alter_column("user", "created_at", existing_type=sa.DateTime(), nullable=False)

    op.create_index("ix_user_username", "user", ["username"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_user_username", table_name="user")
    op.drop_column("user", "created_at")
    op.drop_column("user", "username")
