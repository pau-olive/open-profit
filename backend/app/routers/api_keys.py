from fastapi import APIRouter, Depends, HTTPException, Header, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import or_
from typing import List, Optional
import secrets
from datetime import datetime

from app.database import get_async_session
from app.models import User, ApiKey, ProductoAprobado, ProductoComparado, ProductoScrapeado, ComparacionAmazon, ComparacionPriceCheck
from app.auth import current_active_user, bearer_backend, get_jwt_strategy

router = APIRouter(prefix="", tags=["API Keys"])

ALLOWED_PLANS = ["essential", "pro", "enterprise", "premium"]

@router.get("/api-keys/")
async def list_api_keys(
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_async_session)
):
    if user.plan not in ALLOWED_PLANS:
        raise HTTPException(status_code=403, detail="Plan no compatible para usar API Keys.")
        
    result = await db.execute(select(ApiKey).where(ApiKey.user_id == user.id))
    keys = result.scalars().all()
    return {"api_keys": [{"id": k.id, "key": k.key, "created_at": k.created_at, "last_used": k.last_used, "uses_count": k.uses_count, "uses_limit": k.uses_limit, "is_active": k.is_active} for k in keys]}

@router.post("/api-keys/")
async def create_api_key(
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_async_session)
):
    if user.plan not in ALLOWED_PLANS:
        raise HTTPException(status_code=403, detail="Plan no compatible para usar API Keys.")
        
    raw_key = "pk_" + secrets.token_urlsafe(32)
    new_key = ApiKey(
        user_id=user.id,
        key=raw_key
    )
    db.add(new_key)
    await db.commit()
    await db.refresh(new_key)
    return {"id": new_key.id, "key": new_key.key, "created_at": new_key.created_at, "last_used": new_key.last_used, "uses_count": new_key.uses_count, "uses_limit": new_key.uses_limit, "is_active": new_key.is_active}

@router.delete("/api-keys/{key_id}")
async def delete_api_key(
    key_id: str,
    user: User = Depends(current_active_user),
    db: AsyncSession = Depends(get_async_session)
):
    if user.plan not in ALLOWED_PLANS:
        raise HTTPException(status_code=403, detail="Plan no compatible para usar API Keys.")
        
    result = await db.execute(select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user.id))
    key_to_delete = result.scalars().first()
    
    if not key_to_delete:
        raise HTTPException(status_code=404, detail="API Key no encontrada.")
        
    await db.delete(key_to_delete)
    await db.commit()
    return {"message": "API Key eliminada correctamente"}

@router.get("/api/v1/productos")
async def get_public_products(
    x_api_key: str = Header(..., description="API Key for authentication"),
    nombre: Optional[str] = Query(None, description="Filtrar por nombre de producto"),
    min_rentabilidad: Optional[float] = Query(None, description="Rentabilidad mínima FBA"),
    limit: int = Query(10, le=100),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_async_session)
):
    # Verify API Key
    result = await db.execute(select(ApiKey).where(ApiKey.key == x_api_key, ApiKey.is_active == True))
    api_key_obj = result.scalars().first()
    
    if not api_key_obj:
        raise HTTPException(status_code=401, detail="API Key inválida o inactiva.")
        
    if api_key_obj.uses_count >= api_key_obj.uses_limit:
        raise HTTPException(status_code=429, detail="Límite de usos de API Key excedido.")
        
    user_result = await db.execute(select(User).where(User.id == api_key_obj.user_id))
    user = user_result.scalars().first()
    
    if not user or user.plan not in ALLOWED_PLANS:
         raise HTTPException(status_code=403, detail="Plan del propietario de la API Key no es válido.")

    # Update usage
    api_key_obj.last_used = datetime.utcnow()
    api_key_obj.uses_count += 1
    await db.commit()
    
    # Query products
    query = select(ProductoAprobado, ProductoComparado, ProductoScrapeado).join(
        ProductoComparado, ProductoAprobado.id_comparado == ProductoComparado.id
    ).join(
        ProductoScrapeado, ProductoComparado.id_scrapeado == ProductoScrapeado.id
    )
    
    if nombre:
        query = query.where(ProductoScrapeado.nombre.ilike(f"%{nombre}%"))
    if min_rentabilidad is not None:
        query = query.where(ProductoComparado.rentabilidad_fba >= min_rentabilidad)
        
    query = query.limit(limit).offset(offset)
    
    products_result = await db.execute(query)
    
    # Format response
    response_data = []
    for aprobado, comparado, scrapeado in products_result.all():
        response_data.append({
            "id": aprobado.id,
            "nombre": scrapeado.nombre,
            "precio_tienda": aprobado.precio_tienda,
            "precio_amazon": comparado.precio_amazon,
            "rentabilidad_fba": comparado.rentabilidad_fba,
            "rentabilidad_drops": comparado.rentabilidad_drops,
            "estimacion_ventas": comparado.estimacion_ventas,
            "url_amazon": comparado.url_amazon,
            "asin": comparado.asin,
            "metodo_venta": aprobado.metodo_venta,
            "estado": aprobado.estado,
            "imagen_url": scrapeado.imagen_url
        })
        
    return {
        "items": response_data,
        "total": len(response_data),
        "limit": limit,
        "offset": offset
    }


async def _verify_api_key_pro(x_api_key: str, db: AsyncSession) -> User:
    """Verifica api key y exige plan pro/enterprise."""
    result = await db.execute(select(ApiKey).where(ApiKey.key == x_api_key, ApiKey.is_active == True))
    api_key_obj = result.scalars().first()
    if not api_key_obj:
        raise HTTPException(status_code=401, detail="API Key inválida o inactiva.")
    if api_key_obj.uses_count >= api_key_obj.uses_limit:
        raise HTTPException(status_code=429, detail="Límite de usos de API Key excedido.")
    user_result = await db.execute(select(User).where(User.id == api_key_obj.user_id))
    user = user_result.scalars().first()
    if not user or user.plan not in ("pro", "enterprise"):
        raise HTTPException(status_code=403, detail="Se requiere plan Pro o Enterprise para usar la extensión.")
    api_key_obj.last_used = datetime.utcnow()
    api_key_obj.uses_count += 1
    await db.commit()
    return user


async def _resolve_extension_user(request: Request, db: AsyncSession) -> User:
    """Acepta Bearer JWT (login web) o header x-api-key (pk_*). Cualquier plan activo."""
    auth_header = request.headers.get("authorization", "")
    x_api_key   = request.headers.get("x-api-key", "")

    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        # Decodifica el JWT del login web (fastapi-users / pyjwt). Mismo secreto y
        # audiencia que usa el AuthenticationBackend Bearer al emitirlo.
        from fastapi_users.jwt import decode_jwt
        from app.config import settings
        user = None
        try:
            payload = decode_jwt(token, settings.secret_key, ["fastapi-users:auth"])
            user_id = payload.get("sub")
            if user_id is not None:
                res = await db.execute(select(User).where(User.id == int(user_id)))
                user = res.scalars().first()
        except Exception:
            user = None
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail="Sesión inválida o expirada.")
        return user

    if x_api_key.startswith("pk_"):
        return await _verify_api_key_pro(x_api_key, db)

    raise HTTPException(status_code=401, detail="Se requiere iniciar sesión o una API Key válida.")


import re as _re

_ASIN_RE = _re.compile(r"^[A-Z0-9]{10}$")
_EAN_RE  = _re.compile(r"^\d{8,13}$")


@router.get("/api/v1/extension/buscar")
async def extension_buscar(
    request: Request,
    q: str = Query(..., description="ASIN, EAN o nombre del producto"),
    db: AsyncSession = Depends(get_async_session),
):
    """Busca un producto por ASIN, EAN o nombre. Acepta login web (Bearer) o API Key."""
    await _resolve_extension_user(request, db)

    q = q.strip()
    is_exact = bool(_ASIN_RE.match(q) or _EAN_RE.match(q))

    # Para ASIN/EAN devuelve todos los proveedores del mismo producto (sin límite).
    # Para búsqueda por nombre limita a 50 para no devolver miles de filas.
    stmt = (
        select(ComparacionAmazon, ProductoScrapeado, ComparacionPriceCheck)
        .join(ProductoScrapeado, ComparacionAmazon.producto_id == ProductoScrapeado.id)
        .outerjoin(ComparacionPriceCheck, ComparacionPriceCheck.comparacion_id == ComparacionAmazon.id)
        .where(
            or_(
                ComparacionAmazon.url.contains(q),
                ComparacionAmazon.nombre.ilike(f"%{q}%"),
                ProductoScrapeado.ean == q,
                ProductoScrapeado.nombre.ilike(f"%{q}%"),
            )
        )
        .order_by(ComparacionAmazon.fecha_creacion.desc())
    )
    if not is_exact:
        stmt = stmt.limit(50)

    rows = (await db.execute(stmt)).all()

    if not rows:
        return {"found": False, "results": []}

    results = []
    for comp, scrap, pc in rows:
        item = {
            "asin": _extract_asin(comp.url),
            "nombre": comp.nombre or scrap.nombre,
            "imagen": comp.imagen or scrap.imagen_url,
            "url_amazon": comp.url,
            "url_proveedor": scrap.url_proveedor,
            "proveedor": scrap.proveedor,
            "precio_proveedor": comp.precio_proveedor or scrap.precio_proveedor,
            "precio_amazon": comp.precio,
            "beneficio_fba": comp.beneficio_fba,
            "margen_fba": comp.margen_fba,
            "beneficio_fbm": comp.beneficio_fbm,
            "margen_fbm": comp.margen_fbm,
            "rentable": comp.rentable,
            "ventas_estimadas": comp.ventas_estimadas_override,
            "ean": scrap.ean,
        }
        if pc:
            item["bsr"] = pc.bsr
            item["bsr_categoria"] = pc.bsr_categoria
            item["num_reseñas"] = pc.num_reseñas
            item["is_best_seller"] = pc.is_best_seller
            item["precios_eu"] = {
                "de": pc.price_de, "fr": pc.price_fr, "it": pc.price_it,
                "uk": pc.price_uk, "nl": pc.price_nl, "pl": pc.price_pl,
                "se": pc.price_se, "be": pc.price_be, "tr": pc.price_tr,
            }
            item["ultima_comprobacion"] = pc.last_checked_at.isoformat() if pc.last_checked_at else None
        results.append(item)

    return {"found": True, "results": results}


def _extract_asin(url: str) -> str | None:
    if not url:
        return None
    import re
    m = re.search(r"/dp/([A-Z0-9]{10})", url)
    return m.group(1) if m else None


@router.get("/api/v1/extension/me")
async def extension_me(
    request: Request,
    db: AsyncSession = Depends(get_async_session),
):
    """Devuelve info del usuario. Acepta login web (Bearer) o API Key."""
    user = await _resolve_extension_user(request, db)
    return {
        "username": user.username,
        "display_name": user.display_name,
        "plan": user.plan,
        "email": user.email,
    }
