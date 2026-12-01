from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, constr
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_active_user
from app.database import get_async_session
from app.models import Sugerencia, User

router = APIRouter(prefix="/sugerencias", tags=["sugerencias"])


class SugerenciaIn(BaseModel):
    texto: constr(min_length=1, max_length=2000)


class SugerenciaOut(BaseModel):
    id: int
    texto: str
    created_at: str

    class Config:
        from_attributes = True


@router.post("/", response_model=SugerenciaOut, status_code=status.HTTP_201_CREATED)
async def crear_sugerencia(
    payload: SugerenciaIn,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    sugerencia = Sugerencia(user_id=user.id, texto=payload.texto.strip())
    db.add(sugerencia)
    await db.commit()
    await db.refresh(sugerencia)
    return SugerenciaOut(
        id=sugerencia.id,
        texto=sugerencia.texto,
        created_at=sugerencia.created_at.isoformat(),
    )
