from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi_users import exceptions
from sqlalchemy.exc import IntegrityError

from app.auth import current_active_user, get_user_manager
from app.database import get_async_session
from app.models import User
from app.users import UserCreate
from app.email_sender import email_plan_activado, email_bienvenida


router = APIRouter(prefix="/admin/users", tags=["admin"])

VALID_PLANS = {"starter", "essential", "pro", "enterprise", "gratis", "premium"}


def _is_admin(user: User) -> bool:
    return bool(getattr(user, "is_superuser", False) or str(getattr(user, "role", "")).lower() == "admin")


async def require_admin(user: User = Depends(current_active_user)) -> User:
    if not _is_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Solo administrador")
    return user


class AdminUserCreateIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    email: EmailStr
    password: str = Field(min_length=12)
    role: str = Field(default="usuario")
    plan: str = Field(default="gratis")
    is_active: bool = True
    seller_account_name: Optional[str] = Field(default=None, max_length=120)
    amazon_extra_commission: bool = False


class AdminUserUpdateIn(BaseModel):
    username: Optional[str] = Field(default=None, min_length=3, max_length=64)
    role: Optional[str] = None
    plan: Optional[str] = None
    is_active: Optional[bool] = None
    seller_account_name: Optional[str] = Field(default=None, max_length=120)
    amazon_extra_commission: Optional[bool] = None


class AdminSetPasswordIn(BaseModel):
    password: str = Field(min_length=12)


@router.get("")
async def list_users(
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    res = await session.execute(select(User).order_by(User.id.asc()).limit(500))
    rows = res.scalars().all()
    return [
        {
            "id": u.id,
            "username": getattr(u, "username", None),
            "email": u.email,
            "created_at": (getattr(u, "created_at", None).isoformat() if getattr(u, "created_at", None) else None),
            "display_name": getattr(u, "display_name", None),
            "role": u.role,
            "plan": getattr(u, "plan", None),
            "is_active": u.is_active,
            "is_superuser": u.is_superuser,
            "is_verified": u.is_verified,
        }
        for u in rows
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: AdminUserCreateIn,
    _: User = Depends(require_admin),
    user_manager=Depends(get_user_manager),
):
    username = str(payload.username or "").strip().lower()
    if not username or "@" in username:
        raise HTTPException(status_code=400, detail="username inválido")

    role = str(payload.role or "usuario").strip().lower()
    if role == "vendedor":
        role = "usuario"
    if role not in {"admin", "usuario"}:
        raise HTTPException(status_code=400, detail="role inválido")

    plan = str(payload.plan or "starter").strip().lower()
    if plan not in VALID_PLANS:
        raise HTTPException(status_code=400, detail="plan inválido")

    try:
        user_create = UserCreate(username=username, email=payload.email, password=payload.password, role=role, plan=plan)
        user = await user_manager.create(user_create, safe=False)
    except IntegrityError:
        raise HTTPException(status_code=400, detail="username o email ya existe")

    # Ajustes extra (activo + superuser si admin)
    extra: dict = {
        "role": role,
        "plan": plan,
        "is_active": payload.is_active,
        "is_superuser": (role == "admin"),
        "amazon_extra_commission": bool(payload.amazon_extra_commission),
    }
    if payload.seller_account_name:
        extra["seller_account_name"] = payload.seller_account_name.strip()
    user = await user_manager._update(user, extra)

    user_name = getattr(user, "display_name", None) or getattr(user, "username", None) or "Usuario"
    asyncio.create_task(email_bienvenida(user.email, user_name))
    if plan not in ("gratis", "starter"):
        asyncio.create_task(email_plan_activado(user.email, user_name, plan, "gratis"))

    return {
        "id": user.id,
        "username": getattr(user, "username", None),
        "email": user.email,
        "role": user.role,
        "plan": getattr(user, "plan", None),
        "is_active": user.is_active,
        "is_superuser": user.is_superuser,
    }


@router.patch("/{user_id}")
async def update_user(
    user_id: int,
    payload: AdminUserUpdateIn,
    _: User = Depends(require_admin),
    user_manager=Depends(get_user_manager),
):
    user = await user_manager.get(user_id)

    username = None
    if payload.username is not None:
        username = str(payload.username or "").strip().lower()
        if not username or "@" in username:
            raise HTTPException(status_code=400, detail="username inválido")

    role = None
    if payload.role is not None:
        role = str(payload.role).strip().lower()
        if role == "vendedor":
            role = "usuario"
        if role not in {"admin", "usuario"}:
            raise HTTPException(status_code=400, detail="role inválido")

    plan = None
    plan_anterior = getattr(user, "plan", "gratis")
    if payload.plan is not None:
        plan = str(payload.plan).strip().lower()
        if plan not in VALID_PLANS:
            raise HTTPException(status_code=400, detail="plan inválido")

    update_data = {}
    if username is not None:
        update_data["username"] = username
    if role is not None:
        update_data["role"] = role
        update_data["is_superuser"] = (role == "admin")
    if plan is not None:
        update_data["plan"] = plan
    if payload.is_active is not None:
        update_data["is_active"] = payload.is_active
    if payload.seller_account_name is not None:
        update_data["seller_account_name"] = payload.seller_account_name.strip() or None
    if payload.amazon_extra_commission is not None:
        update_data["amazon_extra_commission"] = bool(payload.amazon_extra_commission)

    try:
        user = await user_manager._update(user, update_data)
    except IntegrityError:
        raise HTTPException(status_code=400, detail="username ya existe")

    # Email de plan activado cuando se asigna un plan de pago
    if plan and plan not in ("gratis", "starter") and plan != plan_anterior:
        user_name = getattr(user, "display_name", None) or getattr(user, "username", None) or "Usuario"
        asyncio.create_task(email_plan_activado(user.email, user_name, plan, plan_anterior))

    return {
        "id": user.id,
        "username": getattr(user, "username", None),
        "email": user.email,
        "role": user.role,
        "plan": getattr(user, "plan", None),
        "is_active": user.is_active,
        "is_superuser": user.is_superuser,
    }


@router.post("/{user_id}/set-password", status_code=status.HTTP_204_NO_CONTENT)
async def admin_set_password(
    user_id: int,
    payload: AdminSetPasswordIn,
    _: User = Depends(require_admin),
    user_manager=Depends(get_user_manager),
):
    user = await user_manager.get(user_id)
    if not user.is_active:
        raise HTTPException(status_code=400, detail="Usuario inactivo")

    try:
        await user_manager.validate_password(payload.password, user)
    except exceptions.InvalidPasswordException as exc:
        raise HTTPException(status_code=400, detail=str(getattr(exc, "reason", "Password inválido")))

    user.hashed_password = user_manager.password_helper.hash(payload.password)
    await user_manager.user_db.update(user)
    return None


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    admin: User = Depends(require_admin),
    user_manager=Depends(get_user_manager),
):
    if user_id == admin.id:
        raise HTTPException(status_code=400, detail="No puedes eliminar tu propio usuario")
    user = await user_manager.get(user_id)
    await user_manager.delete(user)
    return None
