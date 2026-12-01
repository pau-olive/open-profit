from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, constr
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_active_user
from app.database import get_async_session
from app.models import Reclamacion, User

router = APIRouter(prefix="/reclamaciones", tags=["reclamaciones"])


class ReclamacionIn(BaseModel):
    texto: constr(min_length=1, max_length=2000)


class ReclamacionOut(BaseModel):
    id: int
    texto: str
    created_at: str

    class Config:
        from_attributes = True


@router.post("/", response_model=ReclamacionOut, status_code=status.HTTP_201_CREATED)
async def crear_reclamacion(
    payload: ReclamacionIn,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    reclamacion = Reclamacion(user_id=user.id, texto=payload.texto.strip())
    db.add(reclamacion)
    await db.commit()
    await db.refresh(reclamacion)
    return ReclamacionOut(
        id=reclamacion.id,
        texto=reclamacion.texto,
        created_at=reclamacion.created_at.isoformat(),
    )
