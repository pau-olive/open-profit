from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.auth import current_active_user
from app.database import get_async_session
from app.models import NotaUsuario, User

router = APIRouter(prefix="/notas", tags=["notas"])


class NotaIn(BaseModel):
    titulo: str = "Nueva nota"
    texto: str | None = None
    canvas_data: str | None = None


class NotaOut(BaseModel):
    id: str
    titulo: str
    texto: str | None
    canvas_data: str | None
    created_at: str
    updated_at: str

    class Config:
        from_attributes = True


def _to_out(nota: NotaUsuario) -> NotaOut:
    return NotaOut(
        id=nota.id,
        titulo=nota.titulo,
        texto=nota.texto,
        canvas_data=nota.canvas_data,
        created_at=nota.created_at.isoformat(),
        updated_at=nota.updated_at.isoformat(),
    )


@router.get("/", response_model=list[NotaOut])
async def listar_notas(
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    result = await db.execute(
        select(NotaUsuario)
        .where(NotaUsuario.user_id == user.id)
        .order_by(NotaUsuario.updated_at.desc())
    )
    return [_to_out(n) for n in result.scalars().all()]


@router.post("/", response_model=NotaOut, status_code=status.HTTP_201_CREATED)
async def crear_nota(
    payload: NotaIn,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    nota = NotaUsuario(
        user_id=user.id,
        titulo=payload.titulo or "Nueva nota",
        texto=payload.texto,
        canvas_data=payload.canvas_data,
    )
    db.add(nota)
    await db.commit()
    await db.refresh(nota)
    return _to_out(nota)


@router.put("/{nota_id}", response_model=NotaOut)
async def actualizar_nota(
    nota_id: str,
    payload: NotaIn,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    result = await db.execute(
        select(NotaUsuario).where(NotaUsuario.id == nota_id, NotaUsuario.user_id == user.id)
    )
    nota = result.scalar_one_or_none()
    if not nota:
        raise HTTPException(status_code=404, detail="Nota no encontrada")

    nota.titulo = payload.titulo or nota.titulo
    nota.texto = payload.texto
    nota.canvas_data = payload.canvas_data
    await db.commit()
    await db.refresh(nota)
    return _to_out(nota)


@router.delete("/{nota_id}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar_nota(
    nota_id: str,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    result = await db.execute(
        select(NotaUsuario).where(NotaUsuario.id == nota_id, NotaUsuario.user_id == user.id)
    )
    nota = result.scalar_one_or_none()
    if not nota:
        raise HTTPException(status_code=404, detail="Nota no encontrada")
    await db.delete(nota)
    await db.commit()
