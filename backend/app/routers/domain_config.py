from __future__ import annotations

import json
from datetime import datetime
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_async_session
from app.models import DomainConfig, User
from app.routers.admin_users import require_admin


router = APIRouter(tags=["domain-config"])


def _normalize_domain(raw: str) -> str:
    value = str(raw or "").strip().lower()
    if not value:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Dominio obligatorio")

    if "://" in value:
        parsed = urlparse(value)
        value = parsed.netloc or parsed.path

    if "/" in value:
        value = value.split("/", 1)[0]

    value = value.replace("www.", "", 1)
    value = value.strip(". ")
    if not value:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Dominio inválido")
    return value


def _normalize_normalize_json(raw: str | None) -> str:
    text = str(raw or "").strip()
    if not text:
        return "{}"

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"normalize_json inválido: {exc.msg}",
        ) from exc

    if not isinstance(parsed, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="normalize_json debe ser un objeto JSON",
        )

    return json.dumps(parsed, ensure_ascii=False)


def _serialize(config: DomainConfig) -> dict:
    return {
        "id": config.id,
        "domain": config.domain,
        "scrape_script": config.scrape_script,
        "normalize_json": config.normalize_json,
        "scrape_script_version": int(config.scrape_script_version or 0),
        "created_at": config.created_at.isoformat() if config.created_at else None,
        "updated_at": config.updated_at.isoformat() if config.updated_at else None,
    }


class DomainConfigIn(BaseModel):
    domain: str = Field(min_length=1, max_length=255)
    scrape_script: str = Field(default="")
    normalize_json: str = Field(default="{}")
    scrape_script_version: int = Field(default=0, ge=0)


@router.get("/admin/domain-configs")
async def list_domain_configs(
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    rows = (await session.execute(select(DomainConfig).order_by(DomainConfig.domain.asc()))).scalars().all()
    return [_serialize(row) for row in rows]


@router.post("/admin/domain-configs", status_code=status.HTTP_201_CREATED)
async def create_domain_config(
    payload: DomainConfigIn,
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    domain = _normalize_domain(payload.domain)
    existing = (await session.execute(select(DomainConfig).where(DomainConfig.domain == domain))).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ya existe configuración para ese dominio")

    now = datetime.utcnow()
    config = DomainConfig(
        domain=domain,
        scrape_script=str(payload.scrape_script or ""),
        normalize_json=_normalize_normalize_json(payload.normalize_json),
        scrape_script_version=int(payload.scrape_script_version or 0),
        created_at=now,
        updated_at=now,
    )
    session.add(config)
    await session.commit()
    await session.refresh(config)
    return _serialize(config)


@router.put("/admin/domain-configs/{domain}")
async def update_domain_config(
    domain: str,
    payload: DomainConfigIn,
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    normalized_domain = _normalize_domain(domain)
    config = (await session.execute(select(DomainConfig).where(DomainConfig.domain == normalized_domain))).scalar_one_or_none()
    if config is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Configuración no encontrada")

    new_domain = _normalize_domain(payload.domain)
    if new_domain != normalized_domain:
        duplicate = (await session.execute(select(DomainConfig).where(DomainConfig.domain == new_domain))).scalar_one_or_none()
        if duplicate is not None and duplicate.id != config.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ya existe configuración para ese dominio")

    config.domain = new_domain
    config.scrape_script = str(payload.scrape_script or "")
    config.normalize_json = _normalize_normalize_json(payload.normalize_json)
    config.scrape_script_version = int(payload.scrape_script_version or 0)
    config.updated_at = datetime.utcnow()

    await session.commit()
    await session.refresh(config)
    return _serialize(config)


@router.delete("/admin/domain-configs/{domain}")
async def delete_domain_config(
    domain: str,
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    normalized_domain = _normalize_domain(domain)
    config = (await session.execute(select(DomainConfig).where(DomainConfig.domain == normalized_domain))).scalar_one_or_none()
    if config is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Configuración no encontrada")

    await session.delete(config)
    await session.commit()
    return {"ok": True, "domain": normalized_domain}


@router.get("/domain-config/{domain}")
async def get_domain_config(
    domain: str,
    session: AsyncSession = Depends(get_async_session),
):
    normalized_domain = _normalize_domain(domain)
    config = (await session.execute(select(DomainConfig).where(DomainConfig.domain == normalized_domain))).scalar_one_or_none()
    if config is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Configuración no encontrada")

    return _serialize(config)


class TestScriptIn(BaseModel):
    url: str = Field(min_length=1)
    scrape_script: str = Field(default="")
    normalize_json: str = Field(default="{}")


class ProductoBulkIn(BaseModel):
    domain: str
    productos: list[dict]   # [{nombre, precio, imagen, url, proveedor?}]


@router.post("/admin/productos/bulk", status_code=200)
async def bulk_insert_productos(
    payload: ProductoBulkIn,
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    """Inserta o actualiza productos scrapeados directamente (sin pasar por worker)."""
    import uuid
    from datetime import datetime
    from app.models import ProductoScrapeado
    from app.scrape_script import parse_precio

    insertados = actualizados = errores = 0
    domain = payload.domain.strip()
    ts = datetime.utcnow()

    for p in payload.productos:
        if not isinstance(p, dict) or not p.get("nombre") or not p.get("url"):
            continue
        try:
            nombre = str(p.get("nombre", "")).strip()
            precio_str = str(p.get("precio", "0")).strip()
            imagen = str(p.get("imagen", "")).strip()
            url = str(p.get("url", "")).strip()
            proveedor = str(p.get("proveedor", domain)).strip() or domain
            precio_val = 0.0 if "disponible" in precio_str.lower() else parse_precio(precio_str)

            ean_val = str(p.get("ean") or "").strip() or None
            asin_val = str(p.get("asin") or "").strip() or None

            existente = (await session.execute(
                select(ProductoScrapeado).where(ProductoScrapeado.url_proveedor == url)
            )).scalar_one_or_none()

            if existente:
                existente.nombre = nombre
                existente.imagen_url = imagen
                existente.precio_proveedor = precio_val
                existente.fecha_scraping = ts
                if ean_val:
                    existente.ean = ean_val
                if asin_val:
                    existente.asin = asin_val
                actualizados += 1
            else:
                session.add(ProductoScrapeado(
                    id=str(uuid.uuid4()),
                    nombre=nombre,
                    imagen_url=imagen,
                    url_proveedor=url,
                    precio_proveedor=precio_val,
                    proveedor=proveedor,
                    fecha_scraping=ts,
                    created_at=ts,
                    ean=ean_val,
                    asin=asin_val,
                ))
                insertados += 1
        except Exception:
            errores += 1

    await session.commit()
    return {"ok": True, "insertados": insertados, "actualizados": actualizados, "errores": errores}


@router.post("/admin/test-scrape-script")
async def test_scrape_script(
    payload: TestScriptIn,
    _: User = Depends(require_admin),
):
    """Prueba un script de scraping y las reglas de normalización en vivo contra una URL."""
    from app.worker_normal_playwright import _execute_python_script, _apply_normalize_json
    import json

    if not payload.scrape_script.strip():
        raise HTTPException(status_code=400, detail="El script Python está vacío")

    try:
        norm_rules = json.loads(payload.normalize_json) if payload.normalize_json.strip() else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"normalize_json inválido: {exc}")

    try:
        raw_products = await _execute_python_script(payload.scrape_script, payload.url)

        normalized_products = []
        for p in raw_products:
            normalized_products.append(_apply_normalize_json(p, norm_rules))

        return {
            "ok": True,
            "raw_count": len(raw_products),
            "normalized_count": len(normalized_products),
            "products": normalized_products[:10]  # preview first 10
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error ejecutando el script: {str(e)}")


class UrlCatalogBulkIn(BaseModel):
    urls: list[str] = Field(min_length=1)
    descripcion: str = Field(default="Descubrimiento automático", max_length=512)


@router.post("/admin/url-catalog/bulk", status_code=200)
async def bulk_insert_url_catalog(
    payload: UrlCatalogBulkIn,
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    """Inserta URLs en scraper_url_catalog (ON CONFLICT DO NOTHING). Devuelve insertadas/ya_existentes."""
    from sqlalchemy import text as _text
    insertadas = 0
    ya_existentes = 0
    for url in payload.urls:
        url = str(url or "").strip()
        if not url:
            continue
        result = await session.execute(
            _text(
                "INSERT INTO scraper_url_catalog (url, descripcion, activa) "
                "VALUES (:url, :desc, TRUE) ON CONFLICT (url) DO NOTHING"
            ),
            {"url": url, "desc": payload.descripcion},
        )
        if result.rowcount:
            insertadas += 1
        else:
            ya_existentes += 1
    await session.commit()
    return {"ok": True, "insertadas": insertadas, "ya_existentes": ya_existentes}