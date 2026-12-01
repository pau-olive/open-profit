from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import sys


# Permite ejecutar como script (sys.path[0] = /app/scripts)
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import delete, select

from app.database import AsyncSessionLocal
from app.models import User
from app.auth import UserManager
from app.users import UserCreate
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase


def _normalize_email(email: str | None, username: str | None) -> str:
    email = (email or '').strip()
    username = (username or '').strip()

    if email:
        return email
    if not username:
        raise ValueError('Debes pasar --email o --username')

    # FastAPI-Users valida que sea email. Usamos example.com por defecto.
    return f"{username}@example.com"


async def run(email: str, password: str | None, wipe: bool):
    password = password or secrets.token_urlsafe(24)

    async with AsyncSessionLocal() as session:
        if wipe:
            print(' --wipe activado: borrando TODOS los usuarios...')
            await session.execute(delete(User))
            await session.commit()

        # Ya existe?
        res = await session.execute(select(User).where(User.email == email))
        existing = res.scalar_one_or_none()
        if existing:
            print(f"Admin ya existe: {existing.email} (id={existing.id})")
            return

        user_db = SQLAlchemyUserDatabase(session, User)
        user_manager = UserManager(user_db)

        username = (email.split('@', 1)[0] if email else '').strip().lower() or 'admin'

        user = await user_manager.create(
            UserCreate(username=username, email=email, password=password, role="admin", plan="premium"),
            safe=False,
        )
        await user_manager._update(
            user,
            {
                "role": "admin",
                "plan": "premium",
                "is_superuser": True,
                "is_active": True,
            },
        )

    print("Admin creado")
    print("EMAIL:", email)
    print("PASSWORD:", password)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--email", default=None)
    p.add_argument("--username", default=None)
    p.add_argument("--password", default=None)
    p.add_argument("--wipe", action="store_true", help="Borra todos los usuarios antes de crear el admin")
    args = p.parse_args()

    email = _normalize_email(args.email, args.username)

    asyncio.run(run(email, args.password, args.wipe))


if __name__ == "__main__":
    main()
