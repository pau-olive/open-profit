"""Candado de administrador para las rutas de control (8/11/2026).

Hasta ahora muchas rutas de control (lanzar/parar scrapers, crear proveedores y
URLs, cambiar la config de la IA, /scrap-externo...) no tenían ninguna
autenticación y eran accesibles desde internet: un escáner llegó a crear ~34
«proveedores» con payloads de inyección SQL en static_scraping_plans.json.

Este middleware exige, SOLO en esas rutas, una de estas credenciales:
  - JWT de un usuario activo con rol admin (cabecera Bearer o cookie ks_auth),
  - o la cabecera X-KS-Url-Token (KINGSTAR_URL_PUSH_TOKEN), que usa el
    descubridor KingStarDiscover / validator para crear proveedores y URLs.

Desactivable en caliente con KS_ADMIN_GUARD=0 (vuelta atrás inmediata).
"""

from __future__ import annotations

import os
import re
import time

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

_ALL = None  # todos los métodos
_WRITE = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# (regex de la ruta, métodos protegidos)
_RULES: list[tuple[re.Pattern[str], frozenset[str] | None]] = [
    (re.compile(r"^/scrap-(web|externo)(/|$)"), _ALL),
    (re.compile(r"^/scraper/"), _ALL),
    (re.compile(r"^/ejecutar-(amazon-)?scrapers/?$"), _ALL),
    (re.compile(r"^/(amazon-)?scrapers/"), _WRITE),
    (re.compile(r"^/monitor/forzar-captura/?$"), _ALL),
    (re.compile(r"^/ia/config/?$"), _WRITE),
    # /links/url-push ya tiene su propio token; /links/proveedores y
    # /links/detectar-proveedor son lecturas que usa la web pública.
    (re.compile(r"^/links/(?!url-push(/|$))"), _WRITE),
    (re.compile(r"^/links/ultimas?/?$"), _ALL),
    (re.compile(r"^/incidencias/"), _ALL),
    (re.compile(r"^/logs/?$"), _ALL),
]

_CACHE_TTL = 60.0
_admin_cache: dict[str, tuple[float, bool]] = {}


def _guard_enabled() -> bool:
    return str(os.getenv("KS_ADMIN_GUARD", "1")).strip().lower() not in {"0", "false", "no", "off"}


def _is_protected(method: str, path: str) -> bool:
    if method == "OPTIONS":
        return False
    for rx, methods in _RULES:
        if rx.match(path) and (methods is None or method in methods):
            return True
    return False


def _extract_token(request: Request) -> str:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (request.cookies.get("ks_auth") or "").strip()


def _url_token_ok(request: Request) -> bool:
    expected = str(os.getenv("KINGSTAR_URL_PUSH_TOKEN", "") or "").strip()
    given = str(request.headers.get("x-ks-url-token") or "").strip()
    return bool(expected) and given == expected


async def _token_is_admin(token: str) -> bool:
    now = time.monotonic()
    hit = _admin_cache.get(token)
    if hit and hit[0] > now:
        return hit[1]

    ok = False
    try:
        from fastapi_users.jwt import decode_jwt
        from sqlalchemy import select

        from app.config import settings
        from app.database import AsyncSessionLocal
        from app.models import User

        data = decode_jwt(token, settings.secret_key, ["fastapi-users:auth"])
        sub = data.get("sub")
        if sub:
            async with AsyncSessionLocal() as session:
                res = await session.execute(select(User).where(User.id == int(str(sub))).limit(1))
                user = res.scalar_one_or_none()
                if user is not None and bool(getattr(user, "is_active", False)):
                    ok = bool(
                        getattr(user, "is_superuser", False)
                        or str(getattr(user, "role", "")).lower() == "admin"
                    )
    except Exception:
        ok = False

    if len(_admin_cache) > 500:
        _admin_cache.clear()
    _admin_cache[token] = (now + _CACHE_TTL, ok)
    return ok


class AdminGuardMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not _guard_enabled() or not _is_protected(request.method.upper(), request.url.path):
            return await call_next(request)

        if _url_token_ok(request):
            return await call_next(request)

        token = _extract_token(request)
        if not token:
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        if not await _token_is_admin(token):
            return JSONResponse({"detail": "Solo administrador"}, status_code=403)
        return await call_next(request)
