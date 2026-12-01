from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.exc import IntegrityError

from app.auth import get_user_manager
from app.users import UserCreate
from app.email_sender import email_bienvenida


router = APIRouter(prefix="/auth", tags=["auth"])

VALID_PLANS = {"starter", "essential", "pro", "enterprise", "gratis", "premium"}


class PublicRegisterIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    email: EmailStr
    password: str = Field(min_length=12)
    plan: str = Field(default="starter")
    dni: str | None = Field(default=None, max_length=20)
    seller_account_name: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=10)


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def public_register(
    payload: PublicRegisterIn,
    user_manager=Depends(get_user_manager),
):
    plan = str(payload.plan or "starter").strip().lower()
    if plan not in VALID_PLANS:
        raise HTTPException(status_code=400, detail="plan inválido")

    try:
        user_create = UserCreate(
            username=payload.username,
            email=payload.email,
            password=payload.password,
            role="usuario",
            plan=plan,
        )
        user = await user_manager.create(user_create, safe=False)
    except IntegrityError:
        raise HTTPException(status_code=400, detail="El username o email ya existe")
    except Exception as exc:
        detail = str(exc)
        raise HTTPException(status_code=400, detail=detail or "No se pudo crear la cuenta")

    # Ensure role, plan and dni are correct regardless of fastapi-users safe flag
    update_dict = {
        "role": "usuario",
        "plan": plan,
        "is_superuser": False,
        "is_active": True,
    }
    if payload.dni:
        update_dict["dni"] = payload.dni.strip().upper()
    if payload.seller_account_name:
        update_dict["seller_account_name"] = payload.seller_account_name.strip()
    if payload.country:
        update_dict["country"] = payload.country.strip().lower()
    user = await user_manager._update(user, update_dict)

    user_name = getattr(user, "display_name", None) or getattr(user, "username", None) or "Usuario"
    asyncio.create_task(email_bienvenida(user.email, user_name))

    return {
        "id": user.id,
        "username": getattr(user, "username", None),
        "email": getattr(user, "email", None),
        "plan": plan,
    }
