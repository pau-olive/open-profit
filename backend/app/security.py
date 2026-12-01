from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from urllib.parse import parse_qs
from typing import Deque, DefaultDict, Iterable

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response


def _env_bool(name: str, default: bool = False) -> bool:
    v = str(os.getenv(name, "")).strip().lower()
    if not v:
        return default
    return v in {"1", "true", "yes", "y", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except Exception:
        return default


def _env_csv(name: str) -> list[str]:
    raw = str(os.getenv(name, "")).strip()
    if not raw:
        return []
    return [p.strip() for p in raw.split(",") if p.strip()]


def get_client_ip(request: Request) -> str:
    """Best-effort client IP.

    If request comes from loopback and KS_TRUST_PROXY_HEADERS=1, trust X-Forwarded-For.
    This is meant for the common "Nginx on same host -> backend" setup.
    """

    direct_ip = getattr(getattr(request, "client", None), "host", None) or ""

    trust = _env_bool("KS_TRUST_PROXY_HEADERS", default=False)
    if not trust:
        return direct_ip

    if direct_ip not in {"127.0.0.1", "::1"}:
        # Do not trust forwarded headers when request is not from local proxy.
        return direct_ip

    xff = request.headers.get("x-forwarded-for")
    if xff:
        # first IP is the client in typical setups
        ip = xff.split(",", 1)[0].strip()
        if ip:
            return ip

    xri = request.headers.get("x-real-ip")
    if xri:
        ip = xri.strip()
        if ip:
            return ip

    return direct_ip


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app):
        super().__init__(app)
        self.enable_hsts = _env_bool("KS_ENABLE_HSTS", default=False)
        self.hsts_max_age = _env_int("KS_HSTS_MAX_AGE", 31536000)

    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)

        # Basic hardening headers (safe for static UI)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")

        # Only add HSTS if you are really serving HTTPS.
        if self.enable_hsts and request.url.scheme == "https":
            response.headers.setdefault(
                "Strict-Transport-Security",
                f"max-age={self.hsts_max_age}; includeSubDomains",
            )

        return response


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, max_bytes: int, backup_restore_max_bytes: int | None = None):
        super().__init__(app)
        self.max_bytes = max(1, int(max_bytes))
        self.backup_restore_max_bytes = max(self.max_bytes, int(backup_restore_max_bytes or self.max_bytes))

    def _limit_for_request(self, request: Request) -> int:
        if request.method.upper() == "POST" and request.url.path == "/admin/backup/restore":
            return self.backup_restore_max_bytes
        return self.max_bytes

    async def dispatch(self, request: Request, call_next):
        limit = self._limit_for_request(request)
        # If Content-Length is present and too large, reject early.
        cl = request.headers.get("content-length")
        if cl:
            try:
                if int(cl) > limit:
                    return JSONResponse(
                        {"detail": "Request too large"},
                        status_code=413,
                    )
            except Exception:
                # Ignore invalid values
                pass
        return await call_next(request)


@dataclass(frozen=True)
class RateLimitRule:
    window_seconds: int
    max_requests: int


class LoginRateLimitMiddleware(BaseHTTPMiddleware):
    """Simple in-memory rate limit for login endpoints.

    Note: in-memory limits reset on restart and don't share state across processes.
    This still blocks basic brute force and is dependency-free.
    """

    def __init__(self, app, rule: RateLimitRule, paths: Iterable[str]):
        super().__init__(app)
        self.rule = rule
        self.paths = set(paths)
        self._hits: DefaultDict[str, Deque[float]] = defaultdict(deque)

    async def _key(self, request: Request) -> str:
        ip = get_client_ip(request) or "unknown"
        ident = ""
        try:
            ident = request.query_params.get("username", "")
            if not ident:
                content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                if content_type == "application/x-www-form-urlencoded":
                    body = await request.body()
                    parsed = parse_qs(body.decode("utf-8", errors="ignore"), keep_blank_values=False)
                    ident = (parsed.get("username") or [""])[0]
        except Exception:
            ident = ""
        ident = (ident or "").strip().lower()
        return f"{ip}:{ident}" if ident else ip

    def _prune(self, dq: Deque[float], now: float) -> None:
        cutoff = now - float(self.rule.window_seconds)
        while dq and dq[0] < cutoff:
            dq.popleft()

    async def dispatch(self, request: Request, call_next):
        if request.method.upper() == "POST" and request.url.path in self.paths:
            now = time.monotonic()
            key = await self._key(request)
            dq = self._hits[key]
            self._prune(dq, now)
            if len(dq) >= int(self.rule.max_requests):
                retry_after = max(1, int(dq[0] + self.rule.window_seconds - now)) if dq else self.rule.window_seconds
                return JSONResponse(
                    {"detail": "Too many login attempts. Try again later."},
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                )
            dq.append(now)

        return await call_next(request)


def build_cors_config() -> dict:
    """Return kwargs for CORSMiddleware."""

    # Default: allow only localhost origins (safe for local dev without Nginx).
    allow_origins = _env_csv("KS_CORS_ALLOW_ORIGINS")
    allow_origin_regex = str(os.getenv("KS_CORS_ALLOW_ORIGIN_REGEX", "")).strip()

    # Always add chrome-extension scheme so the browser extension can call the API
    # regardless of which origins are configured for the web frontend.
    extension_regex = r"^chrome-extension://[a-z]{32}$"
    if allow_origin_regex:
        allow_origin_regex = f"({allow_origin_regex})|({extension_regex})"
    else:
        allow_origin_regex = extension_regex

    # If neither explicit origins nor a custom regex, also allow localhost for dev.
    origins_configured = bool(_env_csv("KS_CORS_ALLOW_ORIGINS") or os.getenv("KS_CORS_ALLOW_ORIGIN_REGEX", "").strip())
    if not origins_configured:
        allow_origin_regex = rf"^https?://(localhost|127\.0\.0\.1)(:\d+)?$|({extension_regex})"

    return {
        "allow_origins": allow_origins,
        "allow_origin_regex": allow_origin_regex or None,
        "allow_credentials": False,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
    }


def should_enable_trusted_hosts() -> bool:
    return bool(str(os.getenv("KS_ALLOWED_HOSTS", "")).strip())


def trusted_hosts_list() -> list[str]:
    hosts = _env_csv("KS_ALLOWED_HOSTS")
    return hosts
