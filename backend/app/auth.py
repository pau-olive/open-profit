from __future__ import annotations

from fastapi import Depends
from fastapi_users import FastAPIUsers
from fastapi_users.authentication import (
    AuthenticationBackend,
    BearerTransport,
    CookieTransport,
    JWTStrategy,
)
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
from fastapi_users import exceptions
from fastapi_users.manager import BaseUserManager, IntegerIDMixin
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import AsyncGenerator

from app.config import settings
from app.database import AsyncSessionLocal
from app.models import User
from app.users import UserCreate

import os


ACCESS_TOKEN_LIFETIME_SECONDS = 60 * 60 * 24 * 365 * 10  # 10 años


def get_jwt_strategy() -> JWTStrategy:
    return JWTStrategy(secret=settings.secret_key, lifetime_seconds=ACCESS_TOKEN_LIFETIME_SECONDS)


# Preferimos Bearer para la UI estática (evita CORS+cookies).
bearer_transport = BearerTransport(tokenUrl="auth/bearer/login")
bearer_backend = AuthenticationBackend(
    name="bearer",
    transport=bearer_transport,
    get_strategy=get_jwt_strategy,
)


# Cookie opcional (más seguro en navegadores si configuras CORS + credentials).
cookie_transport = CookieTransport(
    cookie_max_age=ACCESS_TOKEN_LIFETIME_SECONDS,
    cookie_name="ks_auth",
    cookie_secure=str(os.getenv("KS_COOKIE_SECURE", "")).strip().lower() in {"1", "true", "yes", "on"},
    cookie_httponly=True,
    cookie_samesite=str(os.getenv("KS_COOKIE_SAMESITE", "lax")).strip().lower(),
)
cookie_backend = AuthenticationBackend(
    name="cookie",
    transport=cookie_transport,
    get_strategy=get_jwt_strategy,
)


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def get_user_db(session: AsyncSession = Depends(get_async_session)):
    yield SQLAlchemyUserDatabase(session, User)


class UserManager(IntegerIDMixin, BaseUserManager[User, int]):
    reset_password_token_secret = settings.secret_key
    verification_token_secret = settings.secret_key

    async def validate_password(self, password: str, user: UserCreate | User):
        if password is None or len(password) < 12:
            raise exceptions.InvalidPasswordException(reason="Password must be at least 12 characters")

    async def _get_by_username(self, username: str) -> User | None:
        uname = (username or "").strip().lower()
        if not uname:
            return None

        session = getattr(self.user_db, "session", None)
        if session is None:
            return None

        res = await session.execute(select(User).where(User.username == uname))
        return res.scalars().first()

    async def authenticate(self, credentials: OAuth2PasswordRequestForm) -> User | None:
        identifier = (credentials.username or "").strip()
        if not identifier:
            return None

        user: User | None = None
        ident_norm = identifier.lower()

        # 1) Intentar por email (fastapi-users)
        try:
            user = await self.user_db.get_by_email(ident_norm)
        except exceptions.UserNotExists:
            user = None

        # 2) Si no existe, intentar por username
        if user is None:
            user = await self._get_by_username(ident_norm)

        if user is None:
            return None

        verified, updated_hash = self.password_helper.verify_and_update(credentials.password, user.hashed_password)
        if not verified:
            return None

        if updated_hash:
            user.hashed_password = updated_hash
            await self.user_db.update(user)

        return user


async def get_user_manager(user_db=Depends(get_user_db)):
    yield UserManager(user_db)


fastapi_users = FastAPIUsers[User, int](
    get_user_manager,
    [cookie_backend, bearer_backend],
)


current_active_user = fastapi_users.current_user(active=True)
current_superuser = fastapi_users.current_user(active=True, superuser=True)
optional_current_user = fastapi_users.current_user(active=True, optional=True)