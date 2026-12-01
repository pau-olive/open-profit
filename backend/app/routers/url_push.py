from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from app.links_manager import (
    eliminar_ultimas_urls,
    eliminar_url_por_valor,
    eliminar_urls_por_indices,
    guardar_urls,
)


router = APIRouter(prefix="/links", tags=["links"])


def _expected_url_token() -> str:
    return str(os.getenv("KINGSTAR_URL_PUSH_TOKEN", "") or "").strip()


async def require_url_token(
    x_ks_url_token: str | None = Header(default=None, alias="X-KS-Url-Token"),
) -> str:
    expected = _expected_url_token()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="KINGSTAR_URL_PUSH_TOKEN no configurado",
        )
    if str(x_ks_url_token or "").strip() != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de URLs inválido",
        )
    return expected


class UrlPushIn(BaseModel):
    action: str = Field(min_length=3, max_length=32)
    url: str | None = None
    urls: list[str] = Field(default_factory=list)
    description: str = Field(default="Extrae todos los productos", max_length=256)
    cantidad: int = Field(default=1, ge=1, le=10000)
    indices: list[int] = Field(default_factory=list)


@router.post("/url-push")
async def url_push(payload: UrlPushIn, _: str = Depends(require_url_token)):
    action = payload.action.strip().lower()
    result: dict[str, Any]

    if action == "append_url":
        urls = [
            item.strip()
            for item in ([payload.url] if payload.url else []) + payload.urls
            if str(item or "").strip()
        ]
        if not urls:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No hay URLs para añadir",
            )
        count = guardar_urls(urls, payload.description)
        result = {"added": count, "urls": urls}
    elif action == "remove_url":
        if not str(payload.url or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Falta url para eliminar",
            )
        result = eliminar_url_por_valor(payload.url)
    elif action == "remove_last":
        result = eliminar_ultimas_urls(payload.cantidad)
    elif action == "remove_indices":
        if not payload.indices:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Faltan índices para eliminar",
            )
        result = eliminar_urls_por_indices(payload.indices)
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Acción de URLs no soportada",
        )

    return {"ok": True, "action": action, **result}
