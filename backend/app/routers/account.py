from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.auth import current_active_user, get_user_manager
from app.models import User
from app.users import UserRead


router = APIRouter(prefix="/account", tags=["account"])


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1)
    new_password: str = Field(min_length=12)


class DeleteProfileIn(BaseModel):
    current_password: str = Field(min_length=1)
    confirm: str = Field(min_length=1, max_length=32)


class UpdateProfileIn(BaseModel):
    username: str | None = Field(default=None, min_length=3, max_length=64)
    display_name: str = Field(default="", max_length=120)
    seller_account_name: str | None = Field(default=None, max_length=120)
    amazon_extra_commission: bool = False
    country: str | None = Field(default=None, max_length=10)


@router.get("/me")
async def get_me(user: User = Depends(current_active_user)) -> UserRead:
    return user


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(payload: ChangePasswordIn, user: User = Depends(current_active_user), user_manager=Depends(get_user_manager)):
    valid, _ = user_manager.password_helper.verify_and_update(payload.current_password, user.hashed_password)
    if not valid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Contraseña actual incorrecta")

    # Reutiliza la política de password + hashing de fastapi-users
    await user_manager._update(user, {"password": payload.new_password})
    return None


@router.post("/profile", status_code=status.HTTP_204_NO_CONTENT)
async def update_profile(payload: UpdateProfileIn, user: User = Depends(current_active_user), user_manager=Depends(get_user_manager)):
    name = (payload.display_name or "").strip()
    seller = (payload.seller_account_name or "").strip() or None
    country = (payload.country or "").strip().lower() or None
    update_data: dict = {
        "display_name": name or None,
        "seller_account_name": seller,
        "amazon_extra_commission": bool(payload.amazon_extra_commission),
        "country": country,
    }
    if payload.username:
        new_username = payload.username.strip().lower()
        if "@" in new_username:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="El username no puede contener @")
        update_data["username"] = new_username
    try:
        await user_manager._update(user, update_data)
    except Exception as exc:
        detail = str(exc)
        if "unique" in detail.lower() or "duplicate" in detail.lower():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ese nombre de usuario ya está en uso")
        raise
    return None


@router.post("/cancel-subscription", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_subscription(user: User = Depends(current_active_user), user_manager=Depends(get_user_manager)):
    await user_manager._update(user, {"plan": "gratis"})
    return None


@router.delete("/profile", status_code=status.HTTP_204_NO_CONTENT)
async def delete_profile(payload: DeleteProfileIn, user: User = Depends(current_active_user), user_manager=Depends(get_user_manager)):
    valid, _ = user_manager.password_helper.verify_and_update(payload.current_password, user.hashed_password)
    if not valid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Contraseña actual incorrecta")

    if (payload.confirm or "").strip().upper() != "ELIMINAR":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Escribe ELIMINAR para confirmar")

    await user_manager.delete(user)
    return None
