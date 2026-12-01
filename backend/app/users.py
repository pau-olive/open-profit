from typing import Optional
from fastapi_users import schemas
from pydantic import Field
from datetime import datetime

# Esquema al crear usuario
class UserCreate(schemas.BaseUserCreate):
    # Nota: no hay "registro" público en la UI; estas schemas las usa el admin.
    username: str = Field(min_length=3, max_length=64)
    role: Optional[str] = "usuario"  # "admin" | "usuario" (compat: "vendedor")
    plan: Optional[str] = "gratis"   # "gratis" | "premium"
    display_name: Optional[str] = None

# Esquema al leer usuario (respuesta)
class UserRead(schemas.BaseUser[int]):
    username: str
    created_at: datetime
    role: Optional[str]
    plan: Optional[str]
    display_name: Optional[str] = None
    seller_account_name: Optional[str] = None
    amazon_extra_commission: bool = False
    country: Optional[str] = None

# Esquema al actualizar
class UserUpdate(schemas.BaseUserUpdate):
    username: Optional[str] = Field(default=None, min_length=3, max_length=64)
    role: Optional[str]
    plan: Optional[str]
    display_name: Optional[str] = None
    seller_account_name: Optional[str] = None
    amazon_extra_commission: Optional[bool] = None
    country: Optional[str] = Field(default=None, max_length=10)