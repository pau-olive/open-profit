#!/usr/bin/env python3
"""
web_scraper.py - Scraper automático que controla Chrome real vía CDP directo.

Abre (o usa) una ventana de Chrome normal y la controla sin extensiones,
sin Docker, sin relay. Solo necesitas tener Chrome arrancado con
--remote-debugging-port=9222 (run_scraper.bat lo hace automáticamente).

Uso:
  python web_scraper.py --url https://www.ejemplo.com --dry-run
  python web_scraper.py --url https://www.ejemplo.com --create-provider

Variables de entorno:
    KINGSTAR_URL_PUSH_TOKEN  Token para subir URLs
  KINGSTAR_BACKEND_URL   URL del backend (default: http://localhost:8000)
  KINGSTAR_ADMIN_USERNAME / KINGSTAR_ADMIN_PASSWORD  Credenciales (fallback)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urlparse

import manual_capture_runtime as mcr

# Fix Windows console encoding
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ─────────────────────────────────────────────────────────────
# Configuración
# ─────────────────────────────────────────────────────────────

DEFAULT_CDP_PORT = 9222
BACKEND_URL = os.getenv("KINGSTAR_BACKEND_URL", "http://localhost:8000").rstrip("/")
VALIDATOR_URL = os.getenv("PLAYWRIGHT_VALIDATOR_URL", "http://localhost:8765")

SKIP_PATH_PATTERNS = [
    "login", "signin", "signup", "register", "logout", "cart", "checkout",
    "account", "profile", "wishlist", "blog", "news", "about", "contact",
    "help", "faq", "terms", "privacy", "cookie", "sitemap", "search",
    "tracking", "order", "payment", "shipping",
    "factura", "facturas", "invoice", "devolucion", "devoluciones", "garantia",
    "servicio", "servicios", "atencion-cliente", "customer-service", "solicita",
    # Páginas de producto individual (NO son categorías)
    "/product/", "/products/", "/producto/", "/productos/",
    "/item/", "/items/", "/dp/", "/detail/", "/detalles/",
    "/marketplace/seller/",
    # Páginas de servicio/campaign/especiales (no listan productos paginados)
    "/service", "/ayuda", "/specials/", "/campaign/", "/service/",
]

# Subdominios que NO son tienda (ej: ayuda, soporte, blog)
SKIP_SUBDOMAIN_KEYWORDS = [
    "ayuda", "help", "soporte", "support", "blog", "news", "training", "specials", "service",
]

SOCIAL_HOST_KEYWORDS = [
    "tiktok", "facebook", "instagram", "youtube", "x.com", "twitter", "linkedin", "pinterest",
]

TOKEN_STOPWORDS = {
    "www", "com", "es", "en", "de", "del", "la", "el", "los", "las", "para", "con", "sin",
    "mediamarkt", "media", "markt", "category", "categoria", "categorias", "productos", "product",
    "products", "tienda", "shop", "page", "pagina",
}

# ── Subida a KingStar deshabilitada temporalmente ──────────────
# Cambiar a True cuando el scraping esté validado y listo
# También se puede habilitar con --upload-enabled en CLI
UPLOAD_ENABLED = False

# Exit code especial para abort por CAPTCHA (distinto de 1=error genérico)
EXIT_CAPTCHA_ABORT = 2

# ── Detectores de CAPTCHA ──────────────────────────────────────
CAPTCHA_SELECTORS = [
    "#cf-challenge-running", ".cf-im-under-attack", "#cf-hcaptcha-container",
    ".g-recaptcha", "#recaptcha", "iframe[src*='recaptcha']",
    "[data-hcaptcha-widget-id]", ".h-captcha", "iframe[src*='hcaptcha']",
    "#px-captcha", "[id*='px-captcha']",
    "[class*='captcha']", "[id*='captcha']",
    "form[action*='captcha']",
]

# ── Palabras clave de categorías de comida (descartadas) ───────
FOOD_KEYWORDS = [
    "alimentaci", "aliment", "comida", "food", "bebida", "drink",
    "supermercado", "frescos", "carnicer", "pescad", "panader",
    "dulces", "snack", "lacteo", "frutas", "verdura", "carne",
    "pescado", "marisco", "queso", "embutido", "vino", "licor",
    "cerveza", "agua-", "/agua/", "zumo", "refresco", "aceite",
    "conserva", "cereal", "pasta-", "/pasta/", "arroz", "salsa",
    "condimento", "especia", "gourmet", "deli", "grocery",
    "bakery", "butcher", "bodega", "charcuter", "ultramarino",
]

NAV_SELECTORS = [
    "nav a", "header a", "main a",
    "[class*='menu'] a", "[class*='Menu'] a",
    "[class*='nav'] a", "[class*='Nav'] a",
    "[class*='category'] a", "[class*='Category'] a",
    "[class*='categor'] a", "[class*='Categor'] a",
    "[class*='department'] a", "[class*='sidebar'] a", "[class*='Sidebar'] a",
    "[role='navigation'] a", "[aria-label*='menu' i] a",
    "[class*='megamenu'] a", "[class*='dropdown'] a",
    "[id*='nav'] a", "[id*='menu'] a", "[id*='Nav'] a", "[id*='Menu'] a",
]

PAGINATION_SELECTORS = [
    "link[rel='next']",
    "a[rel='next']",
    "a[aria-label*='next' i]", "a[aria-label*='siguiente' i]",
    "button[aria-label*='next' i]", "button[aria-label*='siguiente' i]",
    "[class*='next'] a", "a[class*='next']",
    "[class*='next'] button", "button[class*='next']",
    "[class*='pagination'] a:last-child",
    "[class*='pagination'] button:last-child",
    ".pagination .next a", ".pager .next a",
    ".pagination .next button", ".pager .next button",
    "a[title*='Next' i]", "a[title*='Siguiente' i]",
    "button[title*='Next' i]", "button[title*='Siguiente' i]",
]


def _domain_profile(base_domain: str) -> dict[str, str]:
    domain = (base_domain or "").lower()
    if domain.endswith("mediamarkt.es"):
        return {
            "sel_nombre": "a[href*='/product/'], h2, h3",
            "sel_precio": "[class*='price'], [data-test*='price'], [data-testid*='price']",
            "sel_imagen": "img[src], img[data-src], img[data-lazy-src]",
            "sel_contenedor": "[data-test='mms-product-card'], [data-testid='mms-product-card'], [class*='mms-product'], [class*='product-card'], article[class*='product'], li[class*='product']",
            "sel_precio_ficha": "[class*='price'], [data-test*='price'], [data-testid*='price']",
        }
    return {
        "sel_nombre": ".product-title, .product-name, h2, h3",
        "sel_precio": ".price, .precio, [class*='price']",
        "sel_imagen": "img.product-image, img[class*='product']",
        "sel_contenedor": ".product-card, .product, article[class*='product']",
        "sel_precio_ficha": ".price, .precio, [class*='price']",
    }


# ─────────────────────────────────────────────────────────────
# Backend HTTP helpers
# ─────────────────────────────────────────────────────────────

def _url_push_token() -> str:
    return os.getenv("KINGSTAR_URL_PUSH_TOKEN", "").strip()


def _now_iso() -> str:
    import datetime
    return datetime.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def _default_resume_state_path(domain: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(domain or "site")).strip("_") or "site"
    return Path(__file__).resolve().parent / f"discover_state_{safe}.json"


def _load_resume_state(path: Path) -> dict:
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_resume_state(path: Path, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _pending_urls_path(domain: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(domain or "site")).strip("_") or "site"
    return Path(__file__).resolve().parent / f"pending_upload_urls_{safe}.json"


def _load_pending_urls(domain: str) -> list[str]:
    path = _pending_urls_path(domain)
    try:
        if not path.exists():
            return []
        data = json.loads(path.read_text(encoding="utf-8") or "[]")
        if not isinstance(data, list):
            return []
        return [str(u).strip() for u in data if str(u).strip()]
    except Exception:
        return []


def _save_pending_urls(domain: str, urls: list[str]) -> None:
    path = _pending_urls_path(domain)
    uniq: list[str] = []
    seen: set[str] = set()
    for u in urls:
        s = str(u).strip()
        if not s or s in seen:
            continue
        seen.add(s)
        uniq.append(s)
    try:
        if not uniq:
            if path.exists():
                path.unlink()
            return
        path.write_text(json.dumps(uniq, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _http(method: str, path: str, *, token: str | None = None,
          body=None, query: dict | None = None) -> dict:
    url = BACKEND_URL + path
    if query:
        url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
    data = json.dumps(body).encode() if body is not None else None
    headers: dict = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        body_txt = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {body_txt}") from exc


def _relay_push(urls: list[str], description: str) -> int:
    token = _url_push_token()
    if not token:
        raise RuntimeError("No hay KINGSTAR_URL_PUSH_TOKEN configurado.")
    payload = {"action": "append_url", "urls": urls, "description": description}
    data = json.dumps(payload).encode()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-KS-Url-Token": token,
    }
    req = urllib.request.Request(
        BACKEND_URL + "/links/url-push",
        data=data, headers=headers, method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        result = json.loads(resp.read())
    return result.get("added", len(urls))


def _validate_with_playwright(urls: list[str], selectors: dict,
                               sample_size: int = 3) -> tuple[list[str], list[dict]]:
    """
    Llama al servicio Playwright (playwright_validator.py, puerto 8765) para validar URLs.
    Retorna (passed_urls, failed_urls).
    Si el validador no está disponible, devuelve todas como passed (sin validar).
    """
    if not urls:
        return [], []

    try:
        check_req = urllib.request.Request(
            VALIDATOR_URL + "/health",
            headers={"Accept": "application/json"},
        )
        with urllib.request.urlopen(check_req, timeout=3) as resp:
            health = json.loads(resp.read())
            if not health.get("ok"):
                raise RuntimeError("health not ok")
    except Exception:
        print(f"  [validation] WARN: Validador no disponible en {VALIDATOR_URL}/health",
              file=sys.stderr)
        print("  [validation]   Arranca validator/start.bat para activarlo.",
              file=sys.stderr)
        print("  [validation]   Subiendo URLs sin validar...", file=sys.stderr)
        return urls, []

    try:
        payload = json.dumps({
            "urls": urls,
            "selectors": selectors,
            "sample_size": sample_size,
        }).encode()
        req = urllib.request.Request(
            VALIDATOR_URL + "/validate",
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=300) as resp:
            result = json.loads(resp.read())
        return result.get("passed", urls), result.get("failed", [])
    except Exception as e:
        print(f"  [validation] Error llamando al validador: {e}", file=sys.stderr)
        return urls, []


def _login(username: str, password: str) -> str:
    data = urllib.parse.urlencode({"username": username, "password": password}).encode()
    req = urllib.request.Request(
        BACKEND_URL + "/auth/bearer/login",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read())
    token = payload.get("access_token", "").strip()
    if not token:
        raise RuntimeError("Login sin access_token")
    return token


def _get_providers() -> list[str]:
    try:
        result = _http("GET", "/links/proveedores")
        return result if isinstance(result, list) else result.get("proveedores", [])
    except Exception:
        return []


LOAD_MORE_SELECTOR = (
    'button:has-text("Mostrar más"), a:has-text("Mostrar más"), [role="button"]:has-text("Mostrar más"), '
    'button:has-text("Mostrar mas"), a:has-text("Mostrar mas"), [role="button"]:has-text("Mostrar mas"), '
    'button:has-text("Cargar más"), a:has-text("Cargar más"), [role="button"]:has-text("Cargar más"), '
    'button:has-text("Cargar mas"), a:has-text("Cargar mas"), [role="button"]:has-text("Cargar mas"), '
    'button:has-text("Load more"), a:has-text("Load more"), [role="button"]:has-text("Load more"), '
    'button:has-text("Ver más"), a:has-text("Ver más"), [role="button"]:has-text("Ver más"), '
    'button:has-text("Ver mas"), a:has-text("Ver mas"), [role="button"]:has-text("Ver mas")'
)


def _create_provider(domain: str, args: argparse.Namespace,
                     pag_type: str, pag_format: str, pag_inc: int,
                     click_mas: str | None = None) -> None:
    tipo = args.paginador_tipo or pag_type
    formato = args.paginador_formato or pag_format
    incremento = args.paginador_incremento or pag_inc

    query = {
        "dominio": domain,
        "tipo_paginador": tipo,
        "formato_paginador": formato,
        "incremento": str(incremento),
        "inicio_en": "2",
        "sel_precio": args.sel_precio or ".price, .precio, [class*='price']",
        "sel_precio_ficha": args.sel_precio_ficha or ".price, .precio, [class*='price']",
        "sel_nombre": args.sel_nombre or ".product-title, .product-name, h2, h3",
        "sel_imagen": args.sel_imagen or "img.product-image, img[class*='product']",
        "sel_apartados": args.sel_contenedor or ".product-card, .product, article[class*='product']",
        "click_mas": click_mas or "",
    }
    push_token = _url_push_token()
    if push_token:
        try:
            req = urllib.request.Request(
                BACKEND_URL + "/links/crear-proveedor?" + urllib.parse.urlencode(query),
                headers={"Accept": "application/json", "X-KS-Url-Token": push_token},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                result = json.loads(resp.read())
                print(f"  [provider] Proveedor creado: {result}")
                return
        except Exception:
            pass
    username = os.getenv("KINGSTAR_ADMIN_USERNAME", "")
    password = os.getenv("KINGSTAR_ADMIN_PASSWORD", "")
    if username and password:
        token = _login(username, password)
        result = _http("POST", "/links/crear-proveedor", token=token, query=query)
        print(f"  [provider] Proveedor creado: {result}")
    else:
        print("  [provider] WARN: sin credenciales para crear proveedor.", file=sys.stderr)


# ─────────────────────────────────────────────────────────────
# CDP Client (conexión directa a Chrome, sin relay)
# ─────────────────────────────────────────────────────────────

class CDPClient:
    """
    Cliente CDP que conecta directamente a Chrome via ws://localhost:{port}/devtools/page/{id}.
    No necesita extensión ni relay.
    """

    def __init__(self, cdp_port: int, cdp_host: str = "localhost"):
        self.cdp_port = cdp_port
        self.cdp_host = (cdp_host or "localhost").strip()
        self._ws = None
        self._msg_id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._listener_task: asyncio.Task | None = None
        self._page_id: str = ""

    async def connect(self) -> None:
        import websockets

        # Obtener lista de tabs vía HTTP
        try:
            with urllib.request.urlopen(
                f"http://{self.cdp_host}:{self.cdp_port}/json/list", timeout=5
            ) as resp:
                targets = json.loads(resp.read())
        except Exception as e:
            raise RuntimeError(
                f"No se puede conectar a Chrome en {self.cdp_host}:{self.cdp_port}.\n"
                f"  Asegúrate de que Chrome está abierto con depuración remota.\n"
                f"  Error: {e}"
            )

        pages = [t for t in targets if t.get("type") == "page"]

        # Cerrar pestañas residuales de sesiones anteriores para empezar limpio.
        # Mantenemos al menos una (Chrome requiere mínimo 1 tab).
        old_page_ids = [t.get("id") for t in pages if t.get("id")]

        # Usar una pestaña nueva dedicada evita engancharse a pestañas viejas
        # (por ejemplo una ficha de producto abierta previamente).
        page = None
        ws_url = ""
        try:
            with urllib.request.urlopen(
                f"http://{self.cdp_host}:{self.cdp_port}/json/new?about:blank", timeout=5
            ) as resp:
                page = json.loads(resp.read())
            ws_url = page.get("webSocketDebuggerUrl", "")
        except Exception:
            # Fallback compatible con versiones/flags donde /json/new falle.
            if not pages:
                raise RuntimeError("No hay pestañas abiertas y no se pudo crear una nueva.")
            page = pages[0]
            ws_url = page.get("webSocketDebuggerUrl", "")
            old_page_ids = []  # No cerrar nada si usamos el fallback

        if not ws_url:
            raise RuntimeError("Chrome no devolvió webSocketDebuggerUrl.")

        self._page_id = page.get("id", "")

        # Cerrar todas las pestañas viejas ahora que tenemos la nueva.
        for old_id in old_page_ids:
            try:
                urllib.request.urlopen(
                    f"http://{self.cdp_host}:{self.cdp_port}/json/close/{old_id}", timeout=3
                )
            except Exception:
                pass
        if old_page_ids:
            print(f"  [cdp] Cerradas {len(old_page_ids)} pestaña(s) residual(es)")

        print(f"  [cdp] Conectando a Chrome: {page.get('url', '?')[:60]}")
        self._ws = await websockets.connect(
            ws_url,
            ping_interval=20,
            ping_timeout=10,
            open_timeout=10,
        )
        self._listener_task = asyncio.create_task(self._listen())
        try:
            await self.send("Page.bringToFront", timeout=3)
        except Exception:
            pass
        print("  [cdp] Conectado a Chrome")

    async def _listen(self) -> None:
        try:
            async for raw in self._ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                msg_id = msg.get("id")
                if msg_id is not None and msg_id in self._pending:
                    fut = self._pending.pop(msg_id)
                    if not fut.done():
                        fut.set_result(msg)
        except Exception:
            pass

    async def close(self) -> None:
        # Cerrar la pestaña que creamos para no acumular tabs fantasma.
        if getattr(self, '_page_id', '') and self.cdp_port:
            try:
                urllib.request.urlopen(
                    f"http://{self.cdp_host}:{self.cdp_port}/json/close/{self._page_id}", timeout=3
                )
            except Exception:
                pass
        if self._listener_task:
            self._listener_task.cancel()
        if self._ws:
            await self._ws.close()

    async def send(self, method: str, params: dict | None = None,
                   timeout: float = 15.0) -> dict:
        self._msg_id += 1
        msg_id = self._msg_id
        msg: dict = {"id": msg_id, "method": method, "params": params or {}}

        loop = asyncio.get_event_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[msg_id] = fut

        await self._ws.send(json.dumps(msg))
        try:
            result = await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            self._pending.pop(msg_id, None)
            raise RuntimeError(f"CDP timeout: {method}")

        if "error" in result:
            raise RuntimeError(f"CDP error en {method}: {result['error']}")
        return result.get("result", {})

    async def navigate(self, url: str) -> None:
        await self.send("Page.navigate", {"url": url}, timeout=30)
        await self._wait_for_load()

    async def _wait_for_load(self, max_wait: float = 10.0) -> None:
        deadline = time.time() + max_wait
        while time.time() < deadline:
            try:
                result = await self.send(
                    "Runtime.evaluate",
                    {"expression": "document.readyState", "returnByValue": True},
                    timeout=5,
                )
                state = result.get("result", {}).get("value", "")
                if state in ("complete", "interactive"):
                    await asyncio.sleep(1.5)
                    return
            except Exception:
                pass
            await asyncio.sleep(0.5)

    async def eval_js(self, expression: str, timeout: float = 10.0):
        result = await self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
            timeout=timeout,
        )
        return result.get("result", {}).get("value")

    async def get_current_url(self) -> str:
        val = await self.eval_js("window.location.href")
        return val or ""


# ─────────────────────────────────────────────────────────────
# Lógica de scraping (idéntica al scraper Docker)
# ─────────────────────────────────────────────────────────────

def _meaningful_tokens(value: str) -> set[str]:
    chunks = re.findall(r"[a-z0-9áéíóúñ]+", (value or "").lower())
    tokens: set[str] = set()
    for chunk in chunks:
        if chunk.isdigit() or len(chunk) < 4 or chunk in TOKEN_STOPWORDS:
            continue
        tokens.add(chunk)
    return tokens


def _path_family(path: str) -> str:
    parts = [p for p in (path or "").split("/") if p]
    if parts and parts[0] in {"es", "en", "pt", "fr", "it", "de"}:
        parts = parts[1:]
    if not parts:
        return ""
    if parts[0].lower() in {"category", "categoria", "categorias", "cat", "c", "section", "seccion", "secciones", "departamento"}:
        return parts[0].lower()
    return "/".join(parts[:2]).lower()


def _is_title_coherent_with_target(title: str, target_url: str) -> bool:
    target_tokens = _meaningful_tokens(urlparse(target_url).path)
    title_tokens = _meaningful_tokens(title)
    if not target_tokens or not title_tokens:
        return True
    return bool(target_tokens & title_tokens)


def _is_redirect_coherent(current_url: str, expected_url: str) -> bool:
    current = (current_url or "").rstrip("/")
    expected = (expected_url or "").rstrip("/")
    if not current or not expected:
        return False
    if current == expected:
        return True

    c_parsed = urlparse(current)
    e_parsed = urlparse(expected)
    c_path = (c_parsed.path or "").lower()
    e_path = (e_parsed.path or "").lower()

    c_family = _path_family(c_path)
    e_family = _path_family(e_path)
    if c_family and e_family and c_family != e_family:
        return False

    c_tokens = _meaningful_tokens(c_path)
    e_tokens = _meaningful_tokens(e_path)
    if e_tokens and not (c_tokens & e_tokens):
        return False

    return True


async def _get_page_title(cdp: CDPClient) -> str:
    try:
        title = await cdp.eval_js("document.title || ''", timeout=4)
        return str(title or "")
    except Exception:
        return ""


def _is_valid_category_url(href: str, base_domain: str, reference_url: str | None = None) -> bool:
    if not href or not href.startswith("http"):
        return False
    parsed = urlparse(href)
    if base_domain not in parsed.netloc:
        return False
    netloc = parsed.netloc.lower()
    if any(keyword in netloc for keyword in SOCIAL_HOST_KEYWORDS):
        return False
    # Excluir subdominios de ayuda/soporte (ej: ayuda.mediamarkt.es)
    subdomain = netloc.split(".")[0].lower()
    if any(k in subdomain for k in SKIP_SUBDOMAIN_KEYWORDS):
        return False
    path = parsed.path.lower()
    # Excluir patrones de página de producto individual y páginas no-categoría
    for skip in SKIP_PATH_PATTERNS:
        if skip.startswith("/"):
            # Patrón de ruta completa (ej: "/product/")
            if skip in path:
                return False
        else:
            # Palabra clave (ej: "login")
            if skip in path:
                return False
    path_parts = [p for p in path.split("/") if p]
    # Excluir URLs que acaban en ID numérico largo (suelen ser productos)
    if path_parts and path_parts[-1].isdigit() and len(path_parts[-1]) > 6:
        return False
    # Excluir URLs de producto por sufijo típico: _nombre-largo-1234567.html
    last = path_parts[-1] if path_parts else ""
    if last.endswith(".html") and last.startswith("_"):
        return False
    if reference_url:
        ref = urlparse(reference_url)
        ref_path = (ref.path or "").lower()
        if "/category/" in ref_path and "/category/" not in path:
            return False
        ref_family = _path_family(ref_path)
        current_family = _path_family(path)
        if ref_family and current_family and ref_family != current_family:
            return False
    return True


def _coherence_score(href: str, text: str, start_url: str, current_url: str | None = None) -> int:
    parsed = urlparse(href)
    href_path = (parsed.path or "").lower()
    start_path = (urlparse(start_url).path or "").lower()
    current_path = (urlparse(current_url).path or "").lower() if current_url else ""
    score = 0

    if _path_family(href_path) and _path_family(href_path) == _path_family(start_path):
        score += 4
    if current_path and _path_family(href_path) == _path_family(current_path):
        score += 3
    if "/category/" in href_path:
        score += 2

    start_tokens = _meaningful_tokens(start_path)
    current_tokens = _meaningful_tokens(current_path)
    href_tokens = _meaningful_tokens(href_path)
    text_tokens = _meaningful_tokens(text)
    if href_tokens & start_tokens:
        score += 4
    if href_tokens & current_tokens:
        score += 3
    if text_tokens & start_tokens:
        score += 2
    if text_tokens & current_tokens:
        score += 2

    if not href_tokens and "/category/" not in href_path:
        score -= 3
    return score


async def _stabilize_navigation(
    cdp: CDPClient,
    *,
    expected_url: str,
    fallback_url: str,
    base_domain: str,
    label: str,
    auto_accept_cookies: bool = True,
) -> tuple[str, dict[str, object]]:
    current_url = await cdp.get_current_url()
    title = await _get_page_title(cdp)
    page_info = await classify_listing_page(cdp)
    score = int(page_info.get("score", 0) or 0)
    classification = str(page_info.get("classification") or "unknown")
    is_valid_category = _is_valid_category_url(current_url, base_domain, reference_url=expected_url)
    redirect_ok = _is_redirect_coherent(current_url, expected_url)

    # Si la URL es de categoría válida y no está clasificada como servicio,
    # no forzar rebote aunque el score sea bajo (muchas categorías cargan perezosas).
    if is_valid_category and redirect_ok and classification != "service":
        return current_url, page_info

    if is_valid_category and redirect_ok and (
        classification == "listing" or score >= 4 or _is_title_coherent_with_target(title, expected_url)
    ):
        return current_url, page_info

    print(
        f"    [recover] Página incoherente para {label}: {current_url} | title={title[:80]!r} | score={score}",
        file=sys.stderr,
    )
    try:
        await cdp.navigate(expected_url)
        if auto_accept_cookies:
            await maybe_accept_cookies(cdp)
        await asyncio.sleep(1.0)
        current_url = await cdp.get_current_url()
        title = await _get_page_title(cdp)
        page_info = await classify_listing_page(cdp)
        score = int(page_info.get("score", 0) or 0)
        classification = str(page_info.get("classification") or "unknown")
        is_valid_category = _is_valid_category_url(current_url, base_domain, reference_url=expected_url)
        redirect_ok = _is_redirect_coherent(current_url, expected_url)
        if is_valid_category and redirect_ok and classification != "service":
            print(f"    [recover] Reentrada correcta en {label}: {current_url}")
            return current_url, page_info
        if is_valid_category and redirect_ok and (
            classification == "listing" or score >= 4 or _is_title_coherent_with_target(title, expected_url)
        ):
            print(f"    [recover] Reentrada correcta en {label}: {current_url}")
            return current_url, page_info
    except Exception as e:
        print(f"    WARN: Reentrada fallida en {label}: {e}", file=sys.stderr)

    # Último intento: navegar directamente al expected_url una vez más
    try:
        await cdp.navigate(expected_url)
        await asyncio.sleep(1.5)
        current_url = await cdp.get_current_url()
        page_info = await classify_listing_page(cdp)
        is_valid = _is_valid_category_url(current_url, base_domain, reference_url=expected_url)
        if is_valid:
            print(f"    [recover] Tercer intento exitoso en {label}: {current_url}")
            return current_url, page_info
    except Exception:
        pass

    await _return_to_previous(cdp, fallback_url, fallback_url)
    current_url = await cdp.get_current_url()
    page_info = await classify_listing_page(cdp)
    return current_url, page_info


async def extract_category_links(cdp: CDPClient, base_domain: str, *, start_url: str, current_url: str | None = None) -> list[dict]:
    selector_js = ", ".join(NAV_SELECTORS)
    js_nav = f"""
(function() {{
    var links = Array.from(document.querySelectorAll({json.dumps(selector_js)}));
    return links.map(function(a) {{
        return {{href: a.href || '', text: (a.textContent || '').trim().substring(0, 80)}};
    }}).filter(function(l) {{ return l.href && l.href.startsWith('http'); }});
}})()
"""
    js_all = """
(function() {
    var links = Array.from(document.querySelectorAll('a[href]'));
    return links.map(function(a) {
        return {href: a.href || '', text: (a.textContent || '').trim().substring(0, 80)};
    }).filter(function(l) { return l.href && l.href.startsWith('http'); });
})()
"""
    def _dedupe(raw_list: list) -> list[dict]:
        seen: set = set()
        result = []
        for item in raw_list:
            href = item.get("href", "").split("#")[0].split("?")[0]
            if href in seen:
                continue
            if not _is_valid_category_url(href, base_domain, reference_url=current_url or start_url):
                continue
            coherence = _coherence_score(href, str(item.get("text", "")), start_url, current_url=current_url)
            if coherence < 2:
                continue
            seen.add(href)
            result.append({"url": href, "text": item.get("text", ""), "coherence": coherence})
        result.sort(key=lambda row: (-int(row.get("coherence", 0)), len(str(row.get("url", "")))))
        return [{"url": row["url"], "text": row.get("text", "")} for row in result]
    try:
        raw = await cdp.eval_js(js_nav, timeout=10)
    except Exception as e:
        print(f"  [extract] Error extrayendo links nav: {e}", file=sys.stderr)
        raw = []
    result = _dedupe(raw if isinstance(raw, list) else [])

    # Fallback: si nav no encuentra nada, escanear TODOS los links de la página
    if not result:
        print("  [extract] Nav selectors vacíos → fallback a todos los links de la página",
              file=sys.stderr)
        try:
            raw_all = await cdp.eval_js(js_all, timeout=10)
            result = _dedupe(raw_all if isinstance(raw_all, list) else [])
        except Exception as e:
            print(f"  [extract] Error en fallback: {e}", file=sys.stderr)

    return result


async def detect_pagination(
    cdp: CDPClient,
    *,
    base_domain: str | None = None,
    reference_url: str | None = None,
    next_page_selector: str = "",
) -> str | None:
    # Si el usuario marcó un selector de siguiente página, comprobarlo primero
    if next_page_selector:
        js_user = f"""
(function() {{
    try {{
        var el = document.querySelector({json.dumps(next_page_selector)});
        if (!el) return null;
        if (el.href) return el.href;
        var a = el.closest('a[href]') || el.querySelector('a[href]');
        if (a) return a.href;
        var url = new URL(window.location.href);
        var page = parseInt(url.searchParams.get('page') || '1', 10);
        url.searchParams.set('page', String(page + 1));
        return url.toString();
    }} catch(e) {{ return null; }}
}})()
"""
        try:
            user_href = await cdp.eval_js(js_user, timeout=5)
            if user_href and base_domain and _is_valid_category_url(str(user_href), base_domain, reference_url=reference_url):
                return str(user_href)
            elif user_href and not base_domain:
                return str(user_href)
        except Exception:
            pass

    selector_js = ", ".join(PAGINATION_SELECTORS)
    js = f"""
(function() {{
    var el = document.querySelector({json.dumps(selector_js)});
    if (!el) return null;
    // <a> tags have .href
    if (el.href) return el.href;
    // <button> or elements without href: find next-page link from pagination context
    var container = el.closest('[class*="pagination" i], [class*="pager" i], nav');
    if (container) {{
        var links = Array.from(container.querySelectorAll('a[href]'));
        var curPage = new URL(window.location.href);
        var curNum = parseInt(curPage.searchParams.get('page') || '1', 10);
        for (var i = 0; i < links.length; i++) {{
            try {{
                var u = new URL(links[i].href);
                var p = parseInt(u.searchParams.get('page') || '0', 10);
                if (p === curNum + 1) return links[i].href;
            }} catch(e) {{}}
        }}
        // Also check path-based /page/N
        for (var j = 0; j < links.length; j++) {{
            try {{
                var m = links[j].href.match(/\\/page\\/([0-9]+)/);
                if (m && parseInt(m[1]) === curNum + 1) return links[j].href;
            }} catch(e) {{}}
        }}
    }}
    // Last resort: build ?page=N+1 from current URL
    var url = new URL(window.location.href);
    var page = parseInt(url.searchParams.get('page') || '1', 10);
    url.searchParams.set('page', String(page + 1));
    return url.toString();
}})()
"""
    try:
        href = await cdp.eval_js(js, timeout=5)
        if href:
            if base_domain and not _is_valid_category_url(str(href), base_domain, reference_url=reference_url):
                href = None
            else:
                return href
    except Exception:
        pass

    load_more_js = """
(function() {
    var mmBtn = document.querySelector('button[data-test="mms-search-srp-loadmore"]');
    if (mmBtn) {
        return window.location.href;
    }

    var texts = ['mostrar mas', 'mostrar más', 'cargar mas', 'cargar más', 'load more'];
    var nodes = Array.from(document.querySelectorAll('button, [role="button"], input[type="button"], input[type="submit"]'));
    var match = nodes.find(function(node) {
        var text = (node.innerText || node.textContent || node.value || '').trim().toLowerCase();
        if (!text) return false;
        if (!texts.some(function(part) { return text.indexOf(part) !== -1; })) return false;

        return true;
    });
    if (!match) return null;

    var url = new URL(window.location.href);
    var page = parseInt(url.searchParams.get('page') || '1', 10);
    if (!isFinite(page) || page < 1) page = 1;
    url.searchParams.set('page', String(page + 1));
    return url.toString();
})()
"""
    try:
        href = await cdp.eval_js(load_more_js, timeout=5)
        if not href:
            return None
        if base_domain and not _is_valid_category_url(str(href), base_domain, reference_url=reference_url):
            return None
        return href
    except Exception:
        return None


async def maybe_accept_cookies(cdp: CDPClient) -> None:
    js = """
(function() {
    var preferred = [
        'rechazar cookies', 'rechazar todo', 'rechazar todas', 'denegar todo', 'denegar',
        'solo necesarias', 'solo las necesarias', 'guardar preferencias',
        'aceptar cookies', 'aceptar todo', 'aceptar todas', 'permitir todas', 'allow all', 'accept all',
        'consentir', 'entendido', 'de acuerdo', 'ok'
    ];
    var selectors = 'button, a, [role="button"], input[type="button"], input[type="submit"], [aria-label]';
    var nodes = Array.from(document.querySelectorAll(selectors));
    for (var i = 0; i < preferred.length; i++) {
        var needle = preferred[i];
        var node = nodes.find(function(el) {
            var text = (el.innerText || el.textContent || el.value || el.getAttribute('aria-label') || '').trim().toLowerCase();
            return text === needle || text.indexOf(needle) !== -1;
        });
        if (node) {
            try { node.scrollIntoView({behavior: 'instant', block: 'center'}); } catch (e) {}
            node.click();
            return needle;
        }
    }

    var overlays = Array.from(document.querySelectorAll('[id*="cookie" i], [class*="cookie" i], [id*="consent" i], [class*="consent" i], #onetrust-banner-sdk, .ot-sdk-container'));
    for (var j = 0; j < overlays.length; j++) {
        var overlay = overlays[j];
        try {
            var action = overlay.querySelector('button, a, [role="button"], input[type="button"], input[type="submit"]');
            if (action) {
                action.click();
                return 'overlay-cookie-action';
            }
        } catch (e) {}
    }
    return null;
})()
"""
    try:
        clicked = await cdp.eval_js(js, timeout=6)
        if clicked:
            await asyncio.sleep(1.5)
    except Exception:
        pass


async def maybe_expand_load_more(
    cdp: CDPClient,
    max_clicks: int = 8,
    *,
    base_domain: str | None = None,
    reference_url: str | None = None,
) -> int:
    js_auto = """
(function() {
    var mmBtn = document.querySelector('button[data-test="mms-search-srp-loadmore"]');
    if (mmBtn) {
        try {
            mmBtn.scrollIntoView({behavior: 'instant', block: 'center'});
            mmBtn.click();
            return true;
        } catch (e) {
            return false;
        }
    }

    var texts = ['mostrar mas', 'mostrar más', 'cargar mas', 'cargar más', 'load more'];
    var nodes = Array.from(document.querySelectorAll('button, [role="button"], input[type="button"], input[type="submit"]'));
    var match = nodes.find(function(node) {
        var text = (node.innerText || node.textContent || node.value || '').trim().toLowerCase();
        if (!text) return false;
        return texts.some(function(part) { return text.indexOf(part) !== -1; });
    });
    if (!match) return false;
    try {
        match.scrollIntoView({behavior: 'instant', block: 'center'});
    } catch (e) {}
    try {
        match.click();
        return true;
    } catch (e) {
        return false;
    }
})()
"""
    configured_selector = ""
    if base_domain:
        configured_selector = await _read_manual_load_more_selector(cdp, base_domain)

    js_configured = None
    if configured_selector:
        js_configured = f"""
(function() {{
    try {{
        var sel = {json.dumps(configured_selector)};
        if (!sel) return 'none';
        var node = document.querySelector(sel);
        if (!node) return 'none';

        var tag = String(node.tagName || '').toLowerCase();
        var role = String(node.getAttribute && node.getAttribute('role') || '').toLowerCase();
        var text = (node.innerText || node.textContent || node.value || node.getAttribute('aria-label') || '').trim().toLowerCase();
        var href = '';
        try {{ href = String(node.href || node.getAttribute('href') || ''); }} catch (e) {{ href = ''; }}
        var hrefLow = href.toLowerCase();

        // Nunca permitir clicks de selector manual sobre URLs de producto.
        if (hrefLow.indexOf('/product/') !== -1 || hrefLow.indexOf('/producto/') !== -1) return 'blocked_product';
        if (/\/_[^/?#]*-\d+\.html(?:[?#].*)?$/.test(hrefLow)) return 'blocked_product';

        var looksLikeLoadMore = false;
        if (text) {{
            looksLikeLoadMore = (
                text.indexOf('mostrar mas') !== -1 || text.indexOf('mostrar más') !== -1 ||
                text.indexOf('cargar mas') !== -1 || text.indexOf('cargar más') !== -1 ||
                text.indexOf('load more') !== -1 || text.indexOf('ver mas') !== -1 ||
                text.indexOf('ver más') !== -1 || text.indexOf('siguiente') !== -1 ||
                text.indexOf('next') !== -1
            );
        }}
        var isLikelyButton = (tag === 'button' || role === 'button' || tag === 'input');
        var isKnownMm = false;
        try {{
            isKnownMm = String(node.getAttribute('data-test') || '').toLowerCase() === 'mms-search-srp-loadmore';
        }} catch (e) {{ isKnownMm = false; }}

        if (!looksLikeLoadMore && !isLikelyButton && !isKnownMm) return 'blocked_not_load_more';

        node.scrollIntoView({{behavior: 'instant', block: 'center'}});
        node.click();
        return 'clicked';
    }} catch (e) {{
        return 'error';
    }}
}})()
"""

    clicks = 0
    stable_rounds = 0
    last_count = -1

    while clicks < max_clicks and stable_rounds < 2:
        try:
            _, current_count = await detect_has_products(cdp, min_products=0)
        except Exception:
            current_count = last_count

        if base_domain:
            await maybe_wait_if_paused(cdp, base_domain, label="cargar más")

        clicked = False
        if js_configured:
            try:
                configured_result = str(await cdp.eval_js(js_configured, timeout=5) or "")
                if configured_result == "clicked":
                    clicked = True
                elif configured_result.startswith("blocked_"):
                    print(f"    [load-more] Selector manual ignorado ({configured_result})")
            except Exception:
                clicked = False

        if not clicked:
            try:
                clicked = bool(await cdp.eval_js(js_auto, timeout=5))
            except Exception:
                clicked = False

        if not clicked:
            break

        clicks += 1
        await asyncio.sleep(1.5)

        if base_domain and reference_url:
            try:
                post_click_url = await cdp.get_current_url()
            except Exception:
                post_click_url = ""
            if post_click_url and not _is_valid_category_url(post_click_url, base_domain, reference_url=reference_url):
                print(f"    [load-more] Navegación no válida tras click: {post_click_url}")
                try:
                    await cdp.navigate(reference_url)
                    await maybe_accept_cookies(cdp)
                    await asyncio.sleep(0.8)
                except Exception:
                    pass

        try:
            _, after_count = await detect_has_products(cdp, min_products=0)
        except Exception:
            after_count = current_count

        if after_count <= current_count and after_count == last_count:
            stable_rounds += 1
        else:
            stable_rounds = 0
        last_count = after_count

    return clicks


def _manual_pause_storage_key(base_domain: str) -> str:
    return mcr.manual_pause_storage_key(base_domain)


def _manual_load_more_selector_key(base_domain: str) -> str:
    return mcr.manual_load_more_selector_key(base_domain)


async def _read_manual_load_more_selector(cdp: CDPClient, base_domain: str) -> str:
    return await mcr.read_manual_load_more_selector(cdp, base_domain)


async def _is_manual_paused(cdp: CDPClient, base_domain: str) -> bool:
    return await mcr.is_manual_paused(cdp, base_domain)


async def maybe_wait_if_paused(cdp: CDPClient, base_domain: str, label: str = "ciclo") -> None:
    await mcr.maybe_wait_if_paused(cdp, base_domain, label=label)


def _manual_capture_storage_key(base_domain: str, session_id: str | None = None) -> str:
    return mcr.manual_capture_storage_key(base_domain, session_id=session_id)


def _manual_play_storage_key(base_domain: str, session_id: str | None = None) -> str:
    return mcr.manual_play_storage_key(base_domain, session_id=session_id)


def _manual_indicators_storage_key(base_domain: str, session_id: str | None = None) -> str:
    return mcr.manual_indicators_storage_key(base_domain, session_id=session_id)


async def install_manual_capture_overlay(
    cdp: CDPClient,
    base_domain: str,
    session_id: str | None = None,
    initial_selectors: dict[str, str] | None = None,
) -> None:
    capture_key = _manual_capture_storage_key(base_domain, session_id=session_id)
    play_key = _manual_play_storage_key(base_domain, session_id=session_id)
    indicators_key = _manual_indicators_storage_key(base_domain, session_id=session_id)
    pause_key = _manual_pause_storage_key(base_domain)
    load_more_key = _manual_load_more_selector_key(base_domain)
    defaults = {
        "sel_nombre": str((initial_selectors or {}).get("sel_nombre") or "").strip(),
        "sel_precio": str((initial_selectors or {}).get("sel_precio") or "").strip(),
        "sel_imagen": str((initial_selectors or {}).get("sel_imagen") or "").strip(),
        "sel_precio_ficha": str((initial_selectors or {}).get("sel_precio_ficha") or "").strip(),
        "next_page_selector": str((initial_selectors or {}).get("next_page_selector") or "").strip(),
    }
    js = f"""
(function() {{
    try {{
        var panelId = '__ks_manual_capture_panel__';
        var existingPanel = document.getElementById(panelId);
        // Si el panel ya existe, no lo recreamos para evitar parpadeos/apertura-cierre.
        if (existingPanel) {{
            return true;
        }}

        var captureKey = {json.dumps(capture_key)};
        var playKey = {json.dumps(play_key)};
        var indicatorsKey = {json.dumps(indicators_key)};
        var pauseKey = {json.dumps(pause_key)};
        var loadMoreKey = {json.dumps(load_more_key)};
        var defaultIndicators = {json.dumps(defaults)};
        var hostNeedle = {json.dumps((base_domain or '').lower())};
        var strictProductGuard = hostNeedle.indexOf('mediamarkt') !== -1;

        function loadList() {{
            try {{
                var raw = sessionStorage.getItem(captureKey) || '[]';
                var arr = JSON.parse(raw);
                if (!Array.isArray(arr)) return [];
                return arr.filter(function(v) {{ return typeof v === 'string' && v; }});
            }} catch (e) {{
                return [];
            }}
        }}

        function saveList(arr) {{
            var uniq = [];
            var seen = new Set();
            for (var i = 0; i < arr.length; i++) {{
                var u = String(arr[i] || '').trim();
                if (!u || seen.has(u)) continue;
                seen.add(u);
                uniq.push(u);
            }}
            sessionStorage.setItem(captureKey, JSON.stringify(uniq));
            return uniq;
        }}

        function loadIndicators() {{
            try {{
                var raw = sessionStorage.getItem(indicatorsKey) || '';
                if (!raw) {{
                    return {{
                        sel_nombre: String(defaultIndicators.sel_nombre || '').trim(),
                        sel_precio: String(defaultIndicators.sel_precio || '').trim(),
                        sel_imagen: String(defaultIndicators.sel_imagen || '').trim(),
                        sel_precio_ficha: String(defaultIndicators.sel_precio_ficha || '').trim(),
                        next_page_selector: String(defaultIndicators.next_page_selector || '').trim() || String(getLoadMoreSelector() || '').trim()
                    }};
                }}
                var parsed = JSON.parse(raw);
                if (!parsed || typeof parsed !== 'object') throw new Error('bad indicators');
                return {{
                    sel_nombre: String(parsed.sel_nombre || '').trim(),
                    sel_precio: String(parsed.sel_precio || '').trim(),
                    sel_imagen: String(parsed.sel_imagen || '').trim(),
                    sel_precio_ficha: String(parsed.sel_precio_ficha || '').trim(),
                    next_page_selector: String(parsed.next_page_selector || '').trim() || String(getLoadMoreSelector() || '').trim()
                }};
            }} catch (e) {{
                return {{
                    sel_nombre: String(defaultIndicators.sel_nombre || '').trim(),
                    sel_precio: String(defaultIndicators.sel_precio || '').trim(),
                    sel_imagen: String(defaultIndicators.sel_imagen || '').trim(),
                    sel_precio_ficha: String(defaultIndicators.sel_precio_ficha || '').trim(),
                    next_page_selector: String(defaultIndicators.next_page_selector || '').trim() || String(getLoadMoreSelector() || '').trim()
                }};
            }}
        }}

        function saveIndicators(data) {{
            var payload = {{
                sel_nombre: String((data && data.sel_nombre) || '').trim(),
                sel_precio: String((data && data.sel_precio) || '').trim(),
                sel_imagen: String((data && data.sel_imagen) || '').trim(),
                sel_precio_ficha: String((data && data.sel_precio_ficha) || '').trim(),
                next_page_selector: String((data && data.next_page_selector) || '').trim()
            }};
            if (payload.next_page_selector) setLoadMoreSelector(payload.next_page_selector);
            sessionStorage.setItem(indicatorsKey, JSON.stringify(payload));
            return payload;
        }}

        function hasCompleteIndicators(data) {{
            if (!data) return false;
            return !!(
                String(data.sel_nombre || '').trim() &&
                String(data.sel_precio || '').trim() &&
                String(data.sel_imagen || '').trim() &&
                String(data.sel_precio_ficha || '').trim() &&
                String(data.next_page_selector || '').trim()
            );
        }}

        function askIndicators() {{
            return hasCompleteIndicators(loadIndicators());
        }}

        function getPause() {{
            try {{
                var raw = String(sessionStorage.getItem(pauseKey) || '').toLowerCase();
                return raw === '1' || raw === 'true' || raw === 'yes' || raw === 'on';
            }} catch (e) {{
                return false;
            }}
        }}

        function setPause(v) {{
            try {{
                sessionStorage.setItem(pauseKey, v ? '1' : '0');
            }} catch (e) {{}}
        }}

        function getLoadMoreSelector() {{
            try {{
                return String(sessionStorage.getItem(loadMoreKey) || '').trim();
            }} catch (e) {{
                return '';
            }}
        }}

        function setLoadMoreSelector(selector) {{
            try {{
                var s = String(selector || '').trim();
                if (s) sessionStorage.setItem(loadMoreKey, s);
            }} catch (e) {{}}
        }}

        function normalizeUrl(href) {{
            try {{
                var u = new URL(href, window.location.href);
                u.protocol = u.protocol.toLowerCase();
                u.hostname = u.hostname.toLowerCase().replace(/^www\./, '');
                if ((u.protocol === 'http:' && u.port === '80') || (u.protocol === 'https:' && u.port === '443')) {{
                    u.port = '';
                }}
                u.hash = '';
                u.search = '';
                var path = decodeURIComponent(u.pathname || '/').replace(/\/+/g, '/');
                if (!path.startsWith('/')) path = '/' + path;
                if (path.length > 1 && path.endsWith('/')) path = path.slice(0, -1);
                u.pathname = path;
                return u.toString().replace(/\/$/, '');
            }} catch (e) {{
                return '';
            }}
        }}

        function collectFromCurrentPage() {{
            var current = loadList();
            var existing = new Set(current);
            var added = 0;
            var duplicated = 0;
            var ignored = 0;
            var selectedCount = 0;

            function looksLikeCategoryUrl(url) {{
                var low = String(url || '').toLowerCase();
                if (!low) return false;
                if (low.indexOf('/product/') !== -1 || low.indexOf('/producto/') !== -1) return false;
                if (low.indexOf('/es/product/') !== -1 || low.indexOf('/es/produkt/') !== -1) return false;
                // fichas tipo mediamarkt: /_nombre-1234567.html
                if (/\/_[^/?#]*-\d+\.html(?:[?#].*)?$/.test(low)) return false;

                // En MediaMarkt mantenemos filtro estricto para evitar deriva a fichas.
                if (strictProductGuard) {{
                    if (low.indexOf('/category/') !== -1 || low.indexOf('/categoria/') !== -1 || low.indexOf('/categorias/') !== -1) return true;
                    if (low.indexOf('/departamento/') !== -1 || low.indexOf('/seccion/') !== -1 || low.indexOf('/secciones/') !== -1) return true;
                    return false;
                }}

                // En otras webs permitimos URLs de listado más variadas.
                var deny = [
                    '/cart', '/checkout', '/login', '/signin', '/register', '/account', '/profile',
                    '/help', '/ayuda', '/support', '/contact', '/terms', '/privacy', '/cookies'
                ];
                for (var i = 0; i < deny.length; i++) {{
                    if (low.indexOf(deny[i]) !== -1) return false;
                }}
                return true;
            }}

            function extractSelectedRawUrls() {{
                var out = [];
                var sel = window.getSelection ? window.getSelection() : null;
                if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return out;

                function pushHref(val) {{
                    var s = String(val || '').trim();
                    if (s) out.push(s);
                }}

                function nearestAnchorFromNode(node) {{
                    try {{
                        var el = null;
                        if (!node) return null;
                        if (node.nodeType === 1) el = node;
                        else if (node.parentElement) el = node.parentElement;
                        if (!el || !el.closest) return null;
                        return el.closest('a[href]');
                    }} catch (e) {{
                        return null;
                    }}
                }}

                // 1) URLs de enlaces seleccionados
                for (var i = 0; i < sel.rangeCount; i++) {{
                    try {{
                        var range = sel.getRangeAt(i);
                        var found = [];

                        // a) anclas que intersectan el rango real en el DOM (selección con ratón)
                        var rootNode = range.commonAncestorContainer;
                        var scope = (rootNode && rootNode.nodeType === 1) ? rootNode : (rootNode ? rootNode.parentElement : null);
                        if (scope && scope.querySelectorAll) {{
                            var candidates = scope.querySelectorAll('a[href]');
                            for (var j = 0; j < candidates.length; j++) {{
                                try {{
                                    if (range.intersectsNode(candidates[j])) found.push(candidates[j]);
                                }} catch (e) {{}}
                            }}
                        }}

                        // b) fallback: clonado de fragmento
                        if (!found.length) {{
                            var frag = range.cloneContents();
                            var anchors = frag.querySelectorAll ? frag.querySelectorAll('a[href]') : [];
                            for (var k = 0; k < anchors.length; k++) {{
                                pushHref(anchors[k].getAttribute('href') || anchors[k].href || '');
                            }}
                        }} else {{
                            for (var m = 0; m < found.length; m++) {{
                                pushHref(found[m].getAttribute('href') || found[m].href || '');
                            }}
                        }}

                        // c) ancla más cercana a inicio/fin de selección
                        var a1 = nearestAnchorFromNode(range.startContainer);
                        if (a1) pushHref(a1.getAttribute('href') || a1.href || '');
                        var a2 = nearestAnchorFromNode(range.endContainer);
                        if (a2) pushHref(a2.getAttribute('href') || a2.href || '');
                    }} catch (e) {{}}
                }}

                // 2) URLs escritas en el texto seleccionado
                var txt = String(sel.toString() || '');
                if (txt) {{
                    var matches = txt.match(/https?:\/\/[^\s"'<>]+/gi) || [];
                    for (var k = 0; k < matches.length; k++) out.push(matches[k]);
                }}

                return out;
            }}

            var rawCandidates = extractSelectedRawUrls();
            selectedCount = rawCandidates.length;
            if (!rawCandidates.length) {{
                ignored += 1;
            }}

            for (var c = 0; c < rawCandidates.length; c++) {{
                var norm = normalizeUrl(rawCandidates[c]);
                if (!norm) {{
                    ignored += 1;
                    continue;
                }}
                var lowerNorm = norm.toLowerCase();
                if (hostNeedle && lowerNorm.indexOf(hostNeedle) === -1) {{
                    ignored += 1;
                    continue;
                }}
                if (!looksLikeCategoryUrl(lowerNorm)) {{
                    ignored += 1;
                    continue;
                }}
                if (existing.has(norm)) {{
                    duplicated += 1;
                    continue;
                }}
                existing.add(norm);
                current.push(norm);
                added += 1;
            }}

            var saved = saveList(current);
            return {{ total: saved.length, added: added, duplicated: duplicated, ignored: ignored, selected: selectedCount }};
        }}

        function updateCount() {{
            var list = loadList();
            var badge = document.getElementById('__ks_manual_capture_count__');
            if (badge) badge.textContent = String(list.length);
        }}

        var panel = document.createElement('div');
        panel.id = panelId;
        panel.style.position = 'fixed';
        panel.style.top = '14px';
        panel.style.right = '14px';
        panel.style.zIndex = '2147483647';
        panel.style.background = 'rgba(18,18,18,0.96)';
        panel.style.color = '#fff';
        panel.style.padding = '10px';
        panel.style.borderRadius = '10px';
        panel.style.fontFamily = 'Segoe UI, Arial, sans-serif';
        panel.style.fontSize = '12px';
        panel.style.boxShadow = '0 8px 24px rgba(0,0,0,0.35)';
        panel.style.width = '242px';

        panel.innerHTML = '' +
            '<div style="font-weight:700;margin-bottom:6px;">KingStar captura manual</div>' +
            '<div id="__ks_manual_indicators_status__" style="margin-bottom:8px;opacity:.9;line-height:1.35;">Indicadores: pendientes</div>' +
            '<div style="margin-bottom:8px;">URLs guardadas: <strong id="__ks_manual_capture_count__">0</strong></div>' +
            '<div style="display:flex;gap:6px;flex-wrap:wrap;">' +
                '<button id="__ks_manual_indicators_btn__" style="cursor:pointer;padding:6px 8px;border:0;border-radius:7px;background:#155e75;color:#fff;">Marcar selectores</button>' +
                '<button id="__ks_manual_capture_btn__" style="cursor:pointer;padding:6px 8px;border:0;border-radius:7px;background:#1f7aeb;color:#fff;">Capturar selección</button>' +
                '<button id="__ks_manual_clear_btn__" style="cursor:pointer;padding:6px 8px;border:0;border-radius:7px;background:#7f1d1d;color:#fff;">Limpiar</button>' +
                '<button id="__ks_manual_play_btn__" style="cursor:pointer;padding:6px 8px;border:0;border-radius:7px;background:#0d8a3d;color:#fff;">Play</button>' +
                '<button id="__ks_manual_pause_btn__" style="cursor:pointer;padding:6px 8px;border:0;border-radius:7px;background:#8a5a0d;color:#fff;">Pause: OFF</button>' +
                '<button id="__ks_manual_pick_load_more_btn__" style="cursor:pointer;padding:6px 8px;border:0;border-radius:7px;background:#3f3f46;color:#fff;">Marcar cargar más</button>' +
                '<button id="__ks_manual_stop_btn__" style="cursor:pointer;padding:6px 8px;border:0;border-radius:7px;background:#b91c1c;color:#fff;">Stop</button>' +
            '</div>' +
            '<div id="__ks_manual_load_more_label__" style="margin-top:6px;opacity:.78;line-height:1.35;word-break:break-all;">Load more: auto</div>' +
            '<div style="margin-top:6px;opacity:.78;line-height:1.35;">' +
                'Atajos: <strong>Alt+9</strong> Modo marcado · <strong>Alt+1</strong> Capturar · <strong>Alt+2</strong> Limpiar · <strong>Alt+3</strong> Play · <strong>Alt+4</strong> Pause · <strong>Alt+5</strong> Marcar siguiente · <strong>Alt+0</strong> Stop' +
            '</div>' +
            '<div id="__ks_manual_capture_msg__" style="margin-top:8px;opacity:.86;line-height:1.35;">Selecciona enlaces o texto con URLs y pulsa Capturar.</div>';
        // --- STOP BUTTON ---
        var stopBtn = document.getElementById('__ks_manual_stop_btn__');
        var stopKey = 'ks_manual_stop_' + hostNeedle;
        if (stopBtn) {{
            stopBtn.onclick = function() {{
                sessionStorage.setItem(stopKey, '1');
                setMsg('Proceso detenido por el usuario. Puedes cerrar la pestaña o recargar para reiniciar.');
            }};
        }}

        // Atajo Alt+0 para Stop
        function onStopShortcut(ev) {{
            if (isTypingContext(ev.target)) return;
            var key = String(ev.key || '').toLowerCase();
            if (ev.altKey && !ev.ctrlKey && !ev.metaKey && key === '0' && stopBtn) {{
                ev.preventDefault();
                stopBtn.click();
            }}
        }}
        if (!window.__ksManualStopShortcutBound) {{
            window.addEventListener('keydown', onStopShortcut, true);
            window.__ksManualStopShortcutBound = true;
        }}

        document.body.appendChild(panel);

        var fieldDefs = [
            {{ key: 'sel_nombre', label: 'Nombre', color: '#22c55e' }},
            {{ key: 'sel_precio', label: 'Precio listado', color: '#f59e0b' }},
            {{ key: 'sel_imagen', label: 'Imagen', color: '#3b82f6' }},
            {{ key: 'sel_precio_ficha', label: 'Precio ficha', color: '#ef4444' }},
            {{ key: 'next_page_selector', label: 'Siguiente página', color: '#a855f7' }}
        ];
        var activePickField = '';
        var anchorElements = {{}};   // campo → DOM element de referencia para ↑↓

        function showNavButtons(key) {{
            var up = panel.querySelector('[data-ks-up="' + key + '"]');
            var dn = panel.querySelector('[data-ks-down="' + key + '"]');
            if (up) up.style.display = '';
            if (dn) dn.style.display = '';
        }}
        function hideNavButtons(key) {{
            var up = panel.querySelector('[data-ks-up="' + key + '"]');
            var dn = panel.querySelector('[data-ks-down="' + key + '"]');
            if (up) up.style.display = 'none';
            if (dn) dn.style.display = 'none';
        }}

        function markerClassForKey(key) {{
            return '__ks_mark_' + String(key || '').replace(/[^a-z0-9_]/gi, '_');
        }}

        function ensureMarkerStyles() {{
            if (document.getElementById('__ks_manual_marker_styles__')) return;
            var style = document.createElement('style');
            style.id = '__ks_manual_marker_styles__';
            var css = '';
            for (var i = 0; i < fieldDefs.length; i++) {{
                var fd = fieldDefs[i];
                css += '.' + markerClassForKey(fd.key) + '{{outline:2px solid ' + fd.color + ' !important; outline-offset:1px !important; box-shadow:0 0 0 1px rgba(0,0,0,.3) !important;}}';
            }}
            css += 'body.ks-marking-active {{ cursor: crosshair !important; }}';
            css += 'body.ks-marking-active *:not(#__ks_manual_capture_panel__):not(#__ks_manual_capture_panel__ *) {{ cursor: crosshair !important; }}';
            style.textContent = css;
            document.head.appendChild(style);
        }}

        function clearMarkerForField(fieldKey) {{
            var nodes = document.querySelectorAll('[data-ks-field="' + fieldKey + '"]');
            for (var i = 0; i < nodes.length; i++) {{
                nodes[i].removeAttribute('data-ks-field');
                nodes[i].classList.remove(markerClassForKey(fieldKey));
            }}
        }}

        function markElementForField(fieldKey, el) {{
            if (!el || el.nodeType !== 1) return;
            clearMarkerForField(fieldKey);
            el.setAttribute('data-ks-field', fieldKey);
            el.classList.add(markerClassForKey(fieldKey));
        }}

        function markAllMatchingElements(fieldKey, selector) {{
            if (!selector) return 0;
            clearMarkerForField(fieldKey);
            try {{
                var nodes = document.querySelectorAll(selector);
                var cls = markerClassForKey(fieldKey);
                for (var i = 0; i < nodes.length; i++) {{
                    nodes[i].setAttribute('data-ks-field', fieldKey);
                    nodes[i].classList.add(cls);
                }}
                return nodes.length;
            }} catch(e) {{ return 0; }}
        }}

        function getIndicatorsWithLoadMore() {{
            var data = loadIndicators();
            if (!data.next_page_selector) data.next_page_selector = getLoadMoreSelector();
            return data;
        }}

        function setIndicatorField(fieldKey, value) {{
            var data = getIndicatorsWithLoadMore();
            data[fieldKey] = String(value || '').trim();
            saveIndicators(data);
            syncInputsFromIndicators();
            updateIndicatorsStatus();
            updateLoadMoreLabel();
        }}

        function syncInputsFromIndicators() {{
            var data = getIndicatorsWithLoadMore();
            for (var i = 0; i < fieldDefs.length; i++) {{
                var f = fieldDefs[i];
                var input = panel.querySelector('[data-ks-input="' + f.key + '"]');
                if (input && input !== document.activeElement) {{
                    input.value = String(data[f.key] || '');
                }}
            }}
        }}

        function highlightFromSelector(fieldKey, selector) {{
            var s = String(selector || '').trim();
            if (!s) return false;
            try {{
                var count = markAllMatchingElements(fieldKey, s);
                return count > 0;
            }} catch (e) {{
                return false;
            }}
        }}

        function renderSelectorRows() {{
            var msgNode = document.getElementById('__ks_manual_capture_msg__');
            if (!msgNode) return;
            var box = document.createElement('div');
            box.id = '__ks_manual_selector_rows__';
            box.style.marginTop = '8px';
            box.style.borderTop = '1px solid rgba(255,255,255,.15)';
            box.style.paddingTop = '8px';
            box.innerHTML = '<div style="font-weight:600;margin-bottom:6px;">Selectores (clic para marcar y editar)</div>';
            for (var i = 0; i < fieldDefs.length; i++) {{
                var fd = fieldDefs[i];
                var row = document.createElement('div');
                row.style.marginBottom = '6px';
                row.innerHTML = '' +
                    '<div style="display:flex;align-items:center;gap:6px;margin-bottom:4px;">' +
                        '<span style="width:10px;height:10px;border-radius:99px;background:' + fd.color + ';display:inline-block;"></span>' +
                        '<span style="flex:1;opacity:.95;">' + fd.label + '</span>' +
                        '<button data-ks-mark="' + fd.key + '" style="cursor:pointer;padding:3px 7px;border:0;border-radius:6px;background:#1f2937;color:#fff;">Marcar</button>' +
                        '<button data-ks-up="' + fd.key + '" title="Selector más amplio (padre)" style="display:none;cursor:pointer;padding:3px 6px;border:0;border-radius:6px;background:#1f2937;color:#fff;font-size:13px;">↑</button>' +
                        '<button data-ks-down="' + fd.key + '" title="Selector más específico (hijo)" style="display:none;cursor:pointer;padding:3px 6px;border:0;border-radius:6px;background:#1f2937;color:#fff;font-size:13px;">↓</button>' +
                    '</div>' +
                    '<input data-ks-input="' + fd.key + '" type="text" placeholder="Selector CSS..." style="width:100%;padding:4px 6px;border-radius:6px;border:1px solid #555;background:#111827;color:#fff;" />';
                box.appendChild(row);
            }}
            panel.insertBefore(box, msgNode);

            var data = getIndicatorsWithLoadMore();
            for (var j = 0; j < fieldDefs.length; j++) {{
                var f = fieldDefs[j];
                var input = panel.querySelector('[data-ks-input="' + f.key + '"]');
                var markBtn = panel.querySelector('[data-ks-mark="' + f.key + '"]');
                if (input) {{
                    input.value = String(data[f.key] || '');
                    input.addEventListener('change', function(ev) {{
                        var key = ev.target.getAttribute('data-ks-input');
                        var val = String(ev.target.value || '').trim();
                        setIndicatorField(key, val);
                        var firstMatch = val ? document.querySelector(val) : null;
                        if (firstMatch) {{
                            anchorElements[key] = firstMatch;
                            showNavButtons(key);
                        }} else {{
                            hideNavButtons(key);
                        }}
                        if (val && firstMatch) {{
                            setMsg('Selector aplicado: ' + key);
                        }} else if (val) {{
                            setMsg('Guardado ' + key + ', pero no se encontró elemento visible ahora.');
                        }}
                    }});
                }}
                if (markBtn) {{
                    markBtn.addEventListener('click', function(ev) {{
                        var key = ev.target.getAttribute('data-ks-mark');
                        activePickField = key;
                        document.body.classList.add('ks-marking-active');
                        setMsg('Página congelada. Clic en la web para marcar ' + key + '. ESC para cancelar.');
                    }});
                }}
                if (data[f.key]) {{
                    var firstMatch = document.querySelector(data[f.key]);
                    if (firstMatch) {{
                        anchorElements[f.key] = firstMatch;
                        showNavButtons(f.key);
                    }}
                    highlightFromSelector(f.key, data[f.key]);
                }}
                var upBtn = panel.querySelector('[data-ks-up="' + f.key + '"]');
                var dnBtn = panel.querySelector('[data-ks-down="' + f.key + '"]');
                if (upBtn) {{
                    upBtn.addEventListener('click', (function(k) {{ return function(ev) {{
                        ev.stopPropagation();
                        var anchor = anchorElements[k];
                        var parent = anchor ? anchor.parentElement : null;
                        if (!parent || parent === document.body || parent === document.documentElement) {{
                            setMsg('Ya está en el nivel más alto.'); return;
                        }}
                        var newSel = buildCssSelector(parent);
                        if (!newSel) {{ setMsg('No se pudo generar selector para el padre.'); return; }}
                        anchorElements[k] = parent;
                        setIndicatorField(k, newSel);
                        var inp = panel.querySelector('[data-ks-input="' + k + '"]');
                        if (inp) inp.value = newSel;
                        var cnt = markAllMatchingElements(k, newSel);
                        setMsg('↑ Selector más amplio (' + cnt + ' elementos): ' + newSel);
                    }}; }})(f.key));
                }}
                if (dnBtn) {{
                    dnBtn.addEventListener('click', (function(k) {{ return function(ev) {{
                        ev.stopPropagation();
                        var anchor = anchorElements[k];
                        var child = anchor ? anchor.firstElementChild : null;
                        if (!child) {{ setMsg('El elemento no tiene hijos.'); return; }}
                        var newSel = buildCssSelector(child);
                        if (!newSel) {{ setMsg('No se pudo generar selector para el hijo.'); return; }}
                        anchorElements[k] = child;
                        setIndicatorField(k, newSel);
                        var inp = panel.querySelector('[data-ks-input="' + k + '"]');
                        if (inp) inp.value = newSel;
                        var cnt = markAllMatchingElements(k, newSel);
                        setMsg('↓ Selector más específico (' + cnt + ' elementos): ' + newSel);
                    }}; }})(f.key));
                }}
            }}
        }}

        ensureMarkerStyles();
        renderSelectorRows();

        function setMsg(txt) {{
            var node = document.getElementById('__ks_manual_capture_msg__');
            if (node) node.textContent = txt;
        }}

        var captureBtn = document.getElementById('__ks_manual_capture_btn__');
        var indicatorsBtn = document.getElementById('__ks_manual_indicators_btn__');
        var clearBtn = document.getElementById('__ks_manual_clear_btn__');
        var playBtn = document.getElementById('__ks_manual_play_btn__');
        var pauseBtn = document.getElementById('__ks_manual_pause_btn__');
        var pickLoadMoreBtn = document.getElementById('__ks_manual_pick_load_more_btn__');

        function updateIndicatorsStatus() {{
            var node = document.getElementById('__ks_manual_indicators_status__');
            if (!node) return;
            var data = getIndicatorsWithLoadMore();
            if (hasCompleteIndicators(data)) {{
                node.textContent = 'Indicadores: OK (nombre, precio, imagen, precio ficha, siguiente)';
                node.style.color = '#86efac';
            }} else {{
                var missing = [];
                if (!data.sel_nombre) missing.push('nombre');
                if (!data.sel_precio) missing.push('precio');
                if (!data.sel_imagen) missing.push('imagen');
                if (!data.sel_precio_ficha) missing.push('precio ficha');
                if (!data.next_page_selector) missing.push('siguiente');
                node.textContent = 'Indicadores pendientes: ' + missing.join(', ');
                node.style.color = '#fca5a5';
            }}
        }}

        function updatePauseButton() {{
            if (!pauseBtn) return;
            var paused = getPause();
            pauseBtn.textContent = paused ? 'Pause: ON' : 'Pause: OFF';
            pauseBtn.style.background = paused ? '#b45309' : '#8a5a0d';
        }}

        function updateLoadMoreLabel() {{
            var node = document.getElementById('__ks_manual_load_more_label__');
            if (!node) return;
            var s = getLoadMoreSelector();
            node.textContent = s ? ('Load more: ' + s) : 'Load more: auto';
        }}

        function cssEscapeLite(text) {{
            return String(text || '').replace(/([ #;?%&,.+*~':\"!^$\[\]()=>|\/\\@])/g, '\\$1');
        }}

        function buildCssSelector(el) {{
            if (!el || el.nodeType !== 1) return '';
            /* --- Estrategia: construir un selector GENÉRICO que coincida
               con TODOS los elementos similares (p.ej. todos los títulos
               de producto) en vez de un selector único que solo coincide
               con el elemento clicado.
               1. Probar tag + clases solo del elemento → si da 2+ matches, OK.
               2. Probar con una clase «semántica» (que no parezca hash).
               3. Subir al padre inmediato y prefijar con su tag.clase.
               4. Fallback: subir max 4 niveles sin nth-of-type.
            */
            var tag = (el.tagName || 'div').toLowerCase();
            var allClasses = String(el.className || '').trim().split(/\s+/).filter(Boolean);

            /* Detectar clases semánticas vs clases hash/random */
            function isSemanticClass(c) {{
                if (!c || c.length < 2) return false;
                /* Clases tipo hash: contienen guion+5+ alfanum mixtos, p.ej. "slide-V4Nn2j" */
                if (/[-_][A-Za-z0-9]{{5,}}$/.test(c) && /[A-Z]/.test(c) && /[a-z]/.test(c) && /\d/.test(c)) return false;
                /* Clases que son solo hexadecimal largo */
                if (/^[a-f0-9]{{8,}}$/i.test(c)) return false;
                return true;
            }}

            var semanticClasses = allClasses.filter(isSemanticClass);
            var bestClasses = semanticClasses.length ? semanticClasses : allClasses;

            /* Intento 1: solo tag + clases del propio elemento */
            function trySelector(sel) {{
                try {{ return document.querySelectorAll(sel).length; }} catch(e) {{ return 0; }}
            }}

            if (bestClasses.length) {{
                /* Probar cada clase individual primero (más genérica) */
                for (var ci = 0; ci < bestClasses.length; ci++) {{
                    var cand = tag + '.' + cssEscapeLite(bestClasses[ci]);
                    var cnt = trySelector(cand);
                    if (cnt >= 2) return cand;
                }}
                /* Probar con 2 clases */
                if (bestClasses.length >= 2) {{
                    var cand2 = tag + '.' + bestClasses.slice(0, 2).map(cssEscapeLite).join('.');
                    var cnt2 = trySelector(cand2);
                    if (cnt2 >= 2) return cand2;
                }}
            }}

            /* Intento 2: subir al padre y prefijar */
            var parent = el.parentElement;
            if (parent && parent !== document.body) {{
                var ptag = (parent.tagName || 'div').toLowerCase();
                var pClasses = String(parent.className || '').trim().split(/\s+/).filter(Boolean).filter(isSemanticClass);
                var prefix = ptag;
                if (pClasses.length) prefix = ptag + '.' + cssEscapeLite(pClasses[0]);
                if (bestClasses.length) {{
                    var cand3 = prefix + ' > ' + tag + '.' + cssEscapeLite(bestClasses[0]);
                    var cnt3 = trySelector(cand3);
                    if (cnt3 >= 2) return cand3;
                }}
                /* Solo tag dentro del padre */
                var cand4 = prefix + ' > ' + tag;
                var cnt4 = trySelector(cand4);
                if (cnt4 >= 2) return cand4;

                /* Subir un nivel más (abuelo) */
                var gp = parent.parentElement;
                if (gp && gp !== document.body) {{
                    var gtag = (gp.tagName || 'div').toLowerCase();
                    var gClasses = String(gp.className || '').trim().split(/\s+/).filter(Boolean).filter(isSemanticClass);
                    var gprefix = gtag;
                    if (gClasses.length) gprefix = gtag + '.' + cssEscapeLite(gClasses[0]);
                    if (bestClasses.length) {{
                        var cand5 = gprefix + ' ' + tag + '.' + cssEscapeLite(bestClasses[0]);
                        var cnt5 = trySelector(cand5);
                        if (cnt5 >= 2) return cand5;
                    }}
                }}
            }}

            /* Intento 3: si nada dio 2+ matches, construir genérico sin nth-of-type
               subiendo max 4 niveles */
            var parts = [];
            var node = el;
            var guard = 0;
            while (node && node.nodeType === 1 && node !== document.body && guard < 4) {{
                var nTag = (node.tagName || 'div').toLowerCase();
                var nc = String(node.className || '').trim().split(/\s+/).filter(Boolean).filter(isSemanticClass).slice(0, 2);
                var npart = nTag;
                if (nc.length) npart += '.' + nc.map(cssEscapeLite).join('.');
                parts.unshift(npart);
                node = node.parentElement;
                guard += 1;
            }}
            return parts.join(' > ');
        }}

        var _ksLastMarkTs = 0;  // timestamp del último marcado, para bloquear el click que le sigue

        function isAnyPickActive() {{
            return !!(activePickField || window.__ksPickLoadMoreActive);
        }}

        function isMarkingBlocked() {{
            // Bloquear si hay pick activo O si acabamos de marcar hace <400ms
            return isAnyPickActive() || (Date.now() - _ksLastMarkTs < 400);
        }}

        function resolvePickTarget(target) {{
            if (!target) return null;
            var node = target.nodeType === 1 ? target : target.parentElement;
            if (!node || node.nodeType !== 1) return null;
            if (node.closest && node.closest('#' + panelId)) return null;
            var preferred = node.closest ? node.closest('a, button, img, article, li, div, span, h1, h2, h3, h4, h5, h6') : null;
            return preferred || node;
        }}

        function onMarkingInteractionGuard(ev) {{
            if (!isMarkingBlocked()) return;
            var target = ev.target;
            if (!target) return;
            if (target.closest && target.closest('#' + panelId)) return;
            try {{
                ev.preventDefault();
                ev.stopPropagation();
                if (typeof ev.stopImmediatePropagation === 'function') ev.stopImmediatePropagation();
            }} catch (e) {{}}
        }}

        function onPickLoadMoreClick(ev) {{
            if (!isAnyPickActive()) return;
            var target = ev.target;
            if (!target || target.closest && target.closest('#' + panelId)) return;
            try {{ ev.preventDefault(); ev.stopPropagation(); if (typeof ev.stopImmediatePropagation === 'function') ev.stopImmediatePropagation(); }} catch (e) {{}}
            var fieldToSet = activePickField || (window.__ksPickLoadMoreActive ? 'next_page_selector' : '');
            var pickTarget = resolvePickTarget(target);
            var selector = buildCssSelector(pickTarget || target);
            if (!selector) {{
                setMsg('No se pudo generar selector para cargar más.');
                return;
            }}
            setIndicatorField(fieldToSet, selector);
            anchorElements[fieldToSet] = pickTarget || target;
            showNavButtons(fieldToSet);
            var matchCount = markAllMatchingElements(fieldToSet, selector);
            _ksLastMarkTs = Date.now();  // bloquear el click que sigue al pointerdown
            window.__ksPickLoadMoreActive = false;
            activePickField = '';
            document.body.classList.remove('ks-marking-active');
            if (pickLoadMoreBtn) pickLoadMoreBtn.style.background = '#3f3f46';
            updateLoadMoreLabel();
            setMsg('Selector guardado para ' + fieldToSet + ' (' + matchCount + ' elementos marcados).');
        }}

        function isBlockedProductUrl(url) {{
            if (!strictProductGuard) return false;
            var low = String(url || '').toLowerCase();
            if (!low) return false;
            if (low.indexOf('/product/') !== -1 || low.indexOf('/producto/') !== -1) return true;
            if (low.indexOf('/es/product/') !== -1 || low.indexOf('/es/produkt/') !== -1) return true;
            if (/\/_[^/?#]*-\d+\.html(?:[?#].*)?$/.test(low)) return true;
            return false;
        }}

        function onGlobalNavigationGuard(ev) {{
            try {{
                if (!strictProductGuard) return;
                var target = ev.target;
                if (!target) return;
                if (target.closest && target.closest('#' + panelId)) return;
                var anchor = target.closest ? target.closest('a[href]') : null;
                if (!anchor) return;
                var href = String(anchor.href || anchor.getAttribute('href') || '').trim();
                if (!href) return;
                if (!isBlockedProductUrl(href)) return;
                ev.preventDefault();
                ev.stopPropagation();
                if (typeof ev.stopImmediatePropagation === 'function') ev.stopImmediatePropagation();
                setMsg('Bloqueado enlace de producto para mantenerse en categorías.');
            }} catch (e) {{}}
        }}

        function patchWindowOpenGuard() {{
            if (!strictProductGuard) return;
            if (window.__ksWindowOpenGuardPatched) return;
            var originalOpen = window.open;
            window.open = function(url) {{
                try {{
                    if (isBlockedProductUrl(url)) {{
                        setMsg('Bloqueado window.open hacia producto.');
                        return null;
                    }}
                }} catch (e) {{}}
                return originalOpen.apply(window, arguments);
            }};
            window.__ksWindowOpenGuardPatched = true;
        }}

        if (captureBtn) {{
            captureBtn.onclick = function() {{
                var result = collectFromCurrentPage();
                updateCount();
                setMsg('Selección: ' + result.selected + ' · Nuevas: ' + result.added + ' · Repetidas: ' + result.duplicated + ' · Ignoradas: ' + result.ignored + ' · Total único: ' + result.total + ' · Guardado local OK');
            }};
        }}

        if (clearBtn) {{
            clearBtn.onclick = function() {{
                sessionStorage.removeItem(captureKey);
                sessionStorage.removeItem(playKey);
                updateCount();
                setMsg('Lista limpia.');
            }};
        }}

        if (indicatorsBtn) {{
            indicatorsBtn.onclick = function() {{
                setMsg('Pulsa "Marcar" en cada campo y luego haz clic en el elemento de la web. También puedes editar los inputs.');
            }};
        }}

        if (playBtn) {{
            playBtn.onclick = function() {{
                var currentIndicators = getIndicatorsWithLoadMore();
                if (!hasCompleteIndicators(currentIndicators)) {{
                    updateIndicatorsStatus();
                    setMsg('No se puede continuar: faltan indicadores obligatorios.');
                    return;
                }}
                var ok = window.confirm('¿Confirmas que el marcado está completado y quieres continuar?');
                if (!ok) {{
                    setMsg('Confirmación cancelada. Revisa los selectores y pulsa Play cuando esté listo.');
                    return;
                }}
                sessionStorage.setItem(playKey, String(Date.now()));
                setMsg('Play enviado. Vuelve a la terminal.');
            }};
        }}

        if (pauseBtn) {{
            pauseBtn.onclick = function() {{
                var paused = !getPause();
                setPause(paused);
                updatePauseButton();
                setMsg(paused ? 'Pausado por usuario.' : 'Reanudado.');
            }};
        }}

        if (pickLoadMoreBtn) {{
            pickLoadMoreBtn.onclick = function() {{
                window.__ksPickLoadMoreActive = true;
                activePickField = 'next_page_selector';
                pickLoadMoreBtn.style.background = '#1d4ed8';
                setMsg('Haz clic en el botón/enlace de siguiente página.');
            }};
        }}

        if (!window.__ksPickLoadMoreBound) {{
            document.addEventListener('pointerdown', onPickLoadMoreClick, true);
            document.addEventListener('click', onPickLoadMoreClick, true);
            window.__ksPickLoadMoreBound = true;
        }}

        if (!window.__ksMarkingGuardBound) {{
            document.addEventListener('pointerdown', onMarkingInteractionGuard, true);
            document.addEventListener('mousedown', onMarkingInteractionGuard, true);
            document.addEventListener('mouseup', onMarkingInteractionGuard, true);
            document.addEventListener('click', onMarkingInteractionGuard, true);
            document.addEventListener('auxclick', onMarkingInteractionGuard, true);
            window.__ksMarkingGuardBound = true;
        }}

        if (!window.__ksKeyNavGuardBound) {{
            document.addEventListener('keydown', function(ev) {{
                if (!isAnyPickActive()) return;
                if (ev.key === 'Escape') return;
                var tgt = ev.target;
                if (tgt && tgt.closest && tgt.closest('#' + panelId)) return;
                if (ev.key === 'Enter' || ev.key === ' ') {{
                    try {{ ev.preventDefault(); ev.stopImmediatePropagation(); }} catch(e) {{}}
                }}
            }}, true);
            window.__ksKeyNavGuardBound = true;
        }}

        if (!window.__ksGlobalNavGuardBound) {{
            document.addEventListener('click', onGlobalNavigationGuard, true);
            document.addEventListener('auxclick', onGlobalNavigationGuard, true);
            window.__ksGlobalNavGuardBound = true;
        }}

        patchWindowOpenGuard();

        function isTypingContext(node) {{
            if (!node) return false;
            var tag = (node.tagName || '').toLowerCase();
            return tag === 'input' || tag === 'textarea' || tag === 'select' || node.isContentEditable;
        }}

        function onShortcut(ev) {{
            if (isTypingContext(ev.target)) return;
            var key = String(ev.key || '').toLowerCase();

            if ((key === 'escape' || key === 'esc') && (window.__ksPickLoadMoreActive || activePickField)) {{
                ev.preventDefault();
                window.__ksPickLoadMoreActive = false;
                activePickField = '';
                document.body.classList.remove('ks-marking-active');
                if (pickLoadMoreBtn) pickLoadMoreBtn.style.background = '#3f3f46';
                setMsg('Selección por clic cancelada.');
                return;
            }}

            if (!ev.altKey || ev.ctrlKey || ev.metaKey) return;
            if (key === '9' && indicatorsBtn) {{
                ev.preventDefault();
                indicatorsBtn.click();
                return;
            }}
            if (key === '1' && captureBtn) {{
                ev.preventDefault();
                captureBtn.click();
                return;
            }}
            if (key === '2' && clearBtn) {{
                ev.preventDefault();
                clearBtn.click();
                return;
            }}
            if (key === '3' && playBtn) {{
                ev.preventDefault();
                playBtn.click();
                return;
            }}
            if (key === '4' && pauseBtn) {{
                ev.preventDefault();
                pauseBtn.click();
                return;
            }}
            if (key === '5' && pickLoadMoreBtn) {{
                ev.preventDefault();
                pickLoadMoreBtn.click();
                return;
            }}
        }}

        if (!window.__ksManualShortcutBound) {{
            window.addEventListener('keydown', onShortcut, true);
            window.__ksManualShortcutBound = true;
        }}

        updateCount();
        updateIndicatorsStatus();
        setMsg('Marca cada indicador con su botón "Marcar" y clic en la web. Al final confirma con Play.');

        updatePauseButton();
        updateLoadMoreLabel();
        return true;
    }} catch (e) {{
        return false;
    }}
}})()
"""
    try:
        await cdp.eval_js(js, timeout=8)
    except Exception:
        pass


async def wait_for_manual_play(
    cdp: CDPClient,
    base_domain: str,
    timeout_seconds: int = 0,
    expected_url: str | None = None,
    session_id: str | None = None,
) -> tuple[bool, str]:
    play_key = _manual_play_storage_key(base_domain, session_id=session_id)
    started_ms = int(time.time() * 1000)
    started = time.time()
    last_recover_log = 0.0
    last_overlay_ensure = 0.0
    browser_failures = 0
    stop_key = f"ks_manual_stop_{(base_domain or '').lower()}"
    while True:
        # Reinstalar panel periódicamente evita que desaparezca por cambios de DOM
        # (p. ej. al tabular/navegar dinámicamente) antes de pulsar Play.
        now_overlay = time.time()
        if now_overlay - last_overlay_ensure >= 2.0:
            try:
                await install_manual_capture_overlay(cdp, base_domain, session_id=session_id)
            except Exception:
                pass
            last_overlay_ensure = now_overlay

        # Durante la espera manual, algunos sitios pueden desviar a fichas de producto.
        # Si pasa, forzamos volver a la categoría objetivo para no arrancar en URL incorrecta.
        if expected_url:
            try:
                current_url = await cdp.get_current_url()
                browser_failures = 0
            except Exception:
                browser_failures += 1
                if browser_failures >= 3:
                    print("[ERROR] Navegador cerrado o conexión CDP perdida durante espera manual.", file=sys.stderr)
                    return False, "browser_closed"
                current_url = ""
            if current_url and not _is_valid_category_url(current_url, base_domain, reference_url=expected_url):
                now = time.time()
                if (now - last_recover_log) >= 4.0:
                    print(f"  [manual] Detectada URL fuera de categoría durante espera: {current_url}")
                    print(f"  [manual] Reposicionando en: {expected_url}")
                    last_recover_log = now
                try:
                    await cdp.navigate(expected_url)
                    await maybe_accept_cookies(cdp)
                    await install_manual_capture_overlay(cdp, base_domain, session_id=session_id)
                except Exception:
                    pass

        # Comprobar si el usuario ha pulsado Stop
        js_stop = f"""
(function() {{
    try {{
        var v = String(sessionStorage.getItem({json.dumps(stop_key)}) || '').trim();
        return v === '1';
    }} catch (e) {{ return false; }}
}})()
"""
        try:
            if bool(await cdp.eval_js(js_stop, timeout=2)):
                return False, "stopped_by_user"
        except Exception:
            pass
        js = f"""
(function() {{
    try {{
        var raw = String(sessionStorage.getItem({json.dumps(play_key)}) || '').trim();
        var ts = parseInt(raw, 10);
        if (!isFinite(ts) || isNaN(ts)) return false;
        return ts >= {started_ms};
    }} catch (e) {{
        return false;
    }}
}})()
"""
        try:
            if bool(await cdp.eval_js(js, timeout=4)):
                return True, "play"
            browser_failures = 0
        except Exception:
            browser_failures += 1
            if browser_failures >= 3:
                print("[ERROR] Navegador cerrado o conexión CDP perdida durante espera manual.", file=sys.stderr)
                return False, "browser_closed"
        if timeout_seconds > 0 and (time.time() - started) >= timeout_seconds:
            return False, "timeout"
        await asyncio.sleep(1.0)


async def reset_manual_capture_state(cdp: CDPClient, base_domain: str, session_id: str | None = None) -> None:
    await mcr.reset_manual_capture_state(cdp, base_domain, session_id=session_id)


async def read_manual_captured_urls(cdp: CDPClient, base_domain: str, session_id: str | None = None) -> list[str]:
    return await mcr.read_manual_captured_urls(cdp, base_domain, session_id=session_id)


async def read_manual_indicator_selectors(
    cdp: CDPClient,
    base_domain: str,
    session_id: str | None = None,
) -> dict[str, str]:
    return await mcr.read_manual_indicator_selectors(cdp, base_domain, session_id=session_id)


async def classify_listing_page(cdp: CDPClient) -> dict[str, object]:
    """Clasifica la página actual como listado/servicio/ambigua usando señales acumuladas."""
    js = """
(function() {
    var cardSelectors = [
        '[data-test="mms-product-card"]', '[data-testid="mms-product-card"]', '[class*="mms-product"]',
        '[class*="product-card"]', '[class*="ProductCard"]', '[class*="product-item"]', '[class*="ProductItem"]',
        '[class*="product-tile"]', '[class*="ProductTile"]', '[class*="item-card"]', '[class*="ItemCard"]',
        '[data-product-id]', '[data-sku]', '[data-item-id]', '[data-asin]',
        'article.product', '.product-grid-item', 'li.product', '[class*="productContainer"]', '[class*="product-container"]'
    ];
    var priceSelectors = ['[class*="price"]','[class*="Price"]','[class*="precio"]','[itemprop="price"]','[data-price]','.price','span.amount'];
    var imageSelectors = ['img[src]','img[data-src]','img[data-lazy-src]'];
    var productLinkSelectors = ['a[href*="/product/"]', 'a[href*="/products/"]', 'a[href*="/producto/"]', 'a[href*="-p"]'];
    var nextSelectors = ['link[rel="next"]','a[rel="next"]','a[aria-label*="next" i]','a[aria-label*="siguiente" i]','button[aria-label*="next" i]','button[aria-label*="siguiente" i]','[class*="next"] a','[class*="next"] button','a[class*="next"]','button[class*="next"]','[class*="pagination"] a:last-child','[class*="pagination"] button:last-child'];
    var loadMoreNeedles = ['mostrar mas','mostrar más','cargar mas','cargar más','load more','ver mas','ver más'];
    var serviceNeedles = ['factura','facturas','modificar factura','garantia','garantía','devolucion','devolución','devoluciones','servicio','servicios','ayuda','soporte','pedido','recogida','usuario registrado','invitado','selecciona otro servicio'];

    var best = 0;
    var bestEls = [];
    for (var i = 0; i < cardSelectors.length; i++) {
        try {
            var els = document.querySelectorAll(cardSelectors[i]);
            if (els.length > best) { best = els.length; bestEls = Array.from(els); }
        } catch(e) {}
    }

    var cardSignals = 0;
    var hasPrice = false;
    var hasImage = false;
    for (var j = 0; j < Math.min(bestEls.length, 24); j++) {
        var el = bestEls[j];
        var localPrice = false;
        var localImage = false;
        for (var p = 0; p < priceSelectors.length; p++) {
            try {
                var pe = el.querySelector(priceSelectors[p]);
                if (pe && (pe.textContent || '').trim()) { localPrice = true; hasPrice = true; break; }
            } catch(e) {}
        }
        for (var im = 0; im < imageSelectors.length; im++) {
            try {
                var ie = el.querySelector(imageSelectors[im]);
                if (ie) { localImage = true; hasImage = true; break; }
            } catch(e) {}
        }
        if (localPrice || localImage) cardSignals += 1;
    }

    var productLinks = 0;
    for (var l = 0; l < productLinkSelectors.length; l++) {
        try {
            productLinks = Math.max(productLinks, document.querySelectorAll(productLinkSelectors[l]).length);
        } catch(e) {}
    }

    var hasNext = false;
    for (var n = 0; n < nextSelectors.length; n++) {
        try {
            if (document.querySelector(nextSelectors[n])) { hasNext = true; break; }
        } catch(e) {}
    }

    var hasLoadMore = false;
    var nodes = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    hasLoadMore = nodes.some(function(node) {
        var text = (node.innerText || node.textContent || '').trim().toLowerCase();
        if (!text) return false;
        return loadMoreNeedles.some(function(needle) { return text.indexOf(needle) !== -1; });
    });

    var bodyText = ((document.body && (document.body.innerText || document.body.textContent)) || '').trim().toLowerCase();
    bodyText = bodyText.substring(0, 12000);
    var serviceHits = serviceNeedles.filter(function(needle) { return bodyText.indexOf(needle) !== -1; });

    var score = 0;
    if (best >= 8) score += 5;
    else if (best >= 4) score += 3;
    else if (best >= 1) score += 1;
    if (cardSignals >= 4) score += 3;
    else if (cardSignals >= 1) score += 1;
    if (hasPrice) score += 2;
    if (hasImage) score += 2;
    if (productLinks >= 8) score += 4;
    else if (productLinks >= 4) score += 2;
    else if (productLinks >= 1) score += 1;
    if (hasNext) score += 1;
    if (hasLoadMore) score += 1;
    var servicePenalty = Math.min(6, serviceHits.length * 2);
    if (productLinks >= 8 || best >= 4) servicePenalty = Math.max(0, servicePenalty - 4);
    else if (productLinks >= 4 || best >= 1) servicePenalty = Math.max(0, servicePenalty - 2);
    score -= servicePenalty;

    var classification = 'unknown';
    if (score >= 6 && (best >= 1 || productLinks >= 4)) classification = 'listing';
    else if (serviceHits.length >= 2 && score <= 2 && best === 0 && productLinks < 4) classification = 'service';

    return {
        score: score,
        classification: classification,
        card_count: best,
        card_signals: cardSignals,
        has_price: hasPrice,
        has_image: hasImage,
        product_links: productLinks,
        has_next: hasNext,
        has_load_more: hasLoadMore,
        service_hits: serviceHits.slice(0, 8)
    };
})()
"""
    try:
        result = await cdp.eval_js(js, timeout=8)
        return result if isinstance(result, dict) else {}
    except Exception:
        return {}


async def detect_has_products(
    cdp: CDPClient,
    min_products: int = 12,
    *,
    sel_nombre: str = "",
    sel_precio: str = "",
) -> tuple[bool, int]:
    """Cuenta productos visibles y verifica precio+imagen. Devuelve (válido, count).

    Requiere al menos min_products (def 8) productos, Y que al menos uno tenga
    precio e imagen detectables para considerar la categoría válida.
    Si se pasan sel_nombre/sel_precio (selectors marcados manualmente), se usan
    como fuente primaria y se omite el requisito de clasificación automática.
    """
    # Ruta rápida: si el usuario marcó selectores, usarlos directamente
    if sel_nombre:
        js_user = f"""
(function() {{
    try {{
        var els = document.querySelectorAll({json.dumps(sel_nombre)});
        var count = els.length;
        var has_price = false;
        if ({json.dumps(sel_precio)}) {{
            try {{ has_price = document.querySelectorAll({json.dumps(sel_precio)}).length > 0; }} catch(e) {{}}
        }} else {{
            has_price = true;  // sin selector de precio definido, asumir OK
        }}
        return {{count: count, has_price: has_price, has_image: true, user_override: true}};
    }} catch(e) {{ return {{count: 0, has_price: false, has_image: false, user_override: false}}; }}
}})()
"""
        try:
            result = await cdp.eval_js(js_user, timeout=6)
            if isinstance(result, dict) and result.get("user_override"):
                count = int(result.get("count", 0))
                has_price = bool(result.get("has_price", False))
                valid = count >= min_products and has_price
                return valid, count
        except Exception:
            pass

    js = """
(function() {
    var selectors = [
        '[data-test="mms-product-card"]', '[class*="mms-product"]',
        '[class*="product-card"]', '[class*="ProductCard"]',
        '[class*="product-item"]', '[class*="ProductItem"]',
        '[class*="product-tile"]', '[class*="ProductTile"]',
        '[class*="item-card"]', '[class*="ItemCard"]',
        '[data-product-id]', '[data-sku]', '[data-item-id]',
        '[data-asin]',
        'article.product',
        '.product-grid-item', 'li.product',
        '[class*="productContainer"]', '[class*="product-container"]'
    ];
    var best = 0;
    var bestEls = [];
    for (var i = 0; i < selectors.length; i++) {
        try {
            var els = document.querySelectorAll(selectors[i]);
            if (els.length > best) { best = els.length; bestEls = Array.from(els); }
        } catch(e) {}
    }
    // Verificar que al menos 1 producto tiene precio e imagen
    var priceSelectors = ['[class*="price"]','[class*="Price"]','[class*="precio"]',
        '[itemprop="price"]','[data-price]','.price','span.amount'];
    var imageSelectors = ['img[src]','img[data-src]','img[data-lazy-src]'];
    var has_price = false, has_image = false;
    for (var j = 0; j < Math.min(bestEls.length, 10); j++) {
        var el = bestEls[j];
        for (var p = 0; p < priceSelectors.length; p++) {
            try {
                var pe = el.querySelector(priceSelectors[p]);
                if (pe && (pe.textContent || '').trim().length > 0) { has_price = true; break; }
            } catch(e) {}
        }
        for (var im = 0; im < imageSelectors.length; im++) {
            try {
                var ie = el.querySelector(imageSelectors[im]);
                if (ie) { has_image = true; break; }
            } catch(e) {}
        }
        if (has_price && has_image) break;
    }
    return {count: best, has_price: has_price, has_image: has_image};
})()
"""
    try:
        result = await cdp.eval_js(js, timeout=6)
        if not isinstance(result, dict):
            return False, 0
        count = int(result.get("count", 0))
        has_price = bool(result.get("has_price", False))
        has_image = bool(result.get("has_image", False))
        page_info = await classify_listing_page(cdp)
        product_links = int(page_info.get("product_links", 0) or 0)
        score = int(page_info.get("score", 0) or 0)
        classification = str(page_info.get("classification") or "unknown")
        valid = (
            classification == "listing"
            and score >= 6
            and (count >= min_products or product_links >= min_products)
            and (has_price or bool(page_info.get("has_price", False)))
            and (has_image or bool(page_info.get("has_image", False)))
        )
        return valid, count
    except Exception:
        return False, 0


async def detect_captcha(cdp: CDPClient) -> bool:
    """Devuelve True si la página actual muestra un CAPTCHA o challenge."""
    sels_json = json.dumps(CAPTCHA_SELECTORS)
    js = f"""(function() {{
        var sels = {sels_json};
        return sels.some(function(s) {{
            try {{ return !!document.querySelector(s); }} catch(e) {{ return false; }}
        }});
    }})()"""
    try:
        return bool(await cdp.eval_js(js, timeout=3))
    except Exception:
        return False


async def _return_to_previous(cdp: CDPClient, previous_url: str, label: str) -> None:
    """Navega a about:blank para limpiar el estado del navegador entre categorías.

    Muchos sitios (MediaMarkt, etc.) redirigen la homepage a productos visitados
    recientemente mediante cookies/JS.  Ir a about:blank evita esa contaminación
    y garantiza que la siguiente navegación parte desde cero.
    """
    try:
        await cdp.navigate("about:blank")
        await asyncio.sleep(0.3)
    except Exception as e:
        print(f"    WARN: No se pudo limpiar navegador: {e}", file=sys.stderr)


def _is_food_category(url: str, text: str) -> bool:
    """Devuelve True si la URL o texto de categoría parece ser de comida/alimentación."""
    combined = (url + " " + (text or "")).lower()
    return any(kw in combined for kw in FOOD_KEYWORDS)


async def detect_max_page(cdp: CDPClient) -> int:
    """Lee el mayor número de página de los controles de paginación del DOM."""
    js = """
(function() {
    var sels = [
        '[class*="pagination"] a', '[class*="Pagination"] a',
        '[class*="pagination"] button', '[class*="Pagination"] button',
        '[class*="pagination"] span', '[class*="Pagination"] span',
        '[class*="pagination"] li', '[class*="Pagination"] li',
        '[class*="pager"] a', '[class*="pages"] a', '[class*="Pages"] a',
        '.pages a', 'ol.pages li a', 'ul.pagination li a',
        '[aria-label*="page" i]', '[title*="page" i]',
        'nav a[href*="page="]', 'a[href*="page="]',
        'nav[aria-label*="paginat" i] a', 'nav[aria-label*="paginat" i] button',
        'nav[aria-label*="paginat" i] span',
        '[data-page]', 'a[data-page]', 'button[data-page]'
    ];
    var allEls = [];
    for (var i = 0; i < sels.length; i++) {
        try {
            var found = document.querySelectorAll(sels[i]);
            for (var j = 0; j < found.length; j++) allEls.push(found[j]);
        } catch(e) {}
    }
    var nums = [];
    for (var k = 0; k < allEls.length; k++) {
        var el = allEls[k];
        var txt = (el.textContent || '').trim();
        var n = parseInt(txt);
        if (!isNaN(n) && n > 0 && n < 10000) { nums.push(n); continue; }
        var label = el.getAttribute('aria-label') || '';
        n = parseInt(label.replace(/[^0-9]/g, ''));
        if (!isNaN(n) && n > 0 && n < 10000) { nums.push(n); continue; }
        var dp = el.getAttribute('data-page');
        if (dp) { n = parseInt(dp); if (!isNaN(n) && n > 0 && n < 10000) { nums.push(n); continue; } }
        var href = el.getAttribute('href') || '';
        var m = href.match(/[?&]page=([0-9]+)/);
        if (m) { n = parseInt(m[1]); if (!isNaN(n) && n > 0 && n < 10000) { nums.push(n); continue; } }
        m = href.match(/\\/page\\/([0-9]+)/);
        if (m) { n = parseInt(m[1]); if (!isNaN(n) && n > 0 && n < 10000) { nums.push(n); } }
    }
    return nums.length > 0 ? Math.max.apply(null, nums) : 1;
})()
"""
    try:
        val = await cdp.eval_js(js, timeout=5)
        return max(1, int(val)) if val else 1
    except Exception:
        return 1


def _detect_pagination_pattern(base_url: str, next_url: str) -> tuple[str, str, int]:
    parsed_base = urlparse(base_url)
    parsed_next = urlparse(next_url)

    base_parts = [p for p in parsed_base.path.split("/") if p]
    next_parts = [p for p in parsed_next.path.split("/") if p]

    if len(next_parts) > len(base_parts):
        extra = next_parts[len(base_parts):]
        if extra and extra[0] == "page" and len(extra) > 1:
            try:
                int(extra[1])
                return "path_num", "/page/{NUM}/", 1
            except ValueError:
                pass
        if extra and extra[-1].isdigit():
            return "path_num", "/{NUM}/", 1

    base_params = dict(urllib.parse.parse_qsl(parsed_base.query))
    next_params = dict(urllib.parse.parse_qsl(parsed_next.query))

    for key in next_params:
        if key not in base_params:
            try:
                val = int(next_params[key])
                if val in (2, 20, 24, 25, 30, 32, 36, 40, 48, 50):
                    if val == 2:
                        return "query_param", f"?{key}={{NUM}}", 1
                    else:
                        return "offset", f"{key}={{OFFSET}}", val
            except ValueError:
                pass
        elif base_params[key] != next_params[key]:
            try:
                base_val = int(base_params[key])
                next_val = int(next_params[key])
                diff = next_val - base_val
                if diff > 0:
                    if diff == 1:
                        return "query_param", f"?{key}={{NUM}}", 1
                    else:
                        return "offset", f"{key}={{OFFSET}}", diff
            except ValueError:
                pass

    return "query_param", "?page={NUM}", 1


def _generate_paginated_urls(base_url: str, max_pages: int,
                              pag_type: str, pag_format: str, pag_inc: int) -> list[str]:
    urls = [base_url]
    parsed = urlparse(base_url)

    for page_num in range(2, max_pages + 1):
        if pag_type == "path_num":
            suffix = pag_format.replace("{NUM}", str(page_num))
            new_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}{suffix}"
            if parsed.query:
                new_url += "?" + parsed.query
        elif pag_type == "offset":
            offset = (page_num - 1) * pag_inc
            param = pag_format.replace("{OFFSET}", str(offset))
            sep = "&" if "?" in base_url else "?"
            new_url = f"{base_url}{sep}{param}"
        else:
            param = pag_format.replace("{NUM}", str(page_num)).lstrip("?")
            sep = "&" if "?" in base_url else "?"
            new_url = f"{base_url}{sep}{param}"

        if new_url not in urls:
            urls.append(new_url)

    return urls


# ─────────────────────────────────────────────────────────────
# Scraper principal
# ─────────────────────────────────────────────────────────────

async def scrape_website(args: argparse.Namespace) -> int:
    cdp_port = args.cdp_port
    cdp_host = (args.cdp_host or "localhost").strip()
    # Normalizar URL: asegurar que tenga esquema https://
    _raw_url = args.url.strip()
    if _raw_url and not _raw_url.startswith(("http://", "https://")):
        _raw_url = "https://" + _raw_url
    base_url = _raw_url.rstrip("/")
    base_domain = args.domain or urlparse(base_url).netloc.replace("www.", "")
    profile = _domain_profile(base_domain)

    if not args.sel_nombre:
        args.sel_nombre = profile["sel_nombre"]
    if not args.sel_precio:
        args.sel_precio = profile["sel_precio"]
    if not getattr(args, "sel_precio_ficha", ""):
        args.sel_precio_ficha = profile["sel_precio_ficha"]

    no_persist_state = bool(getattr(args, "no_persist_state", False))
    resume_path = Path(args.resume_state).resolve() if args.resume_state else _default_resume_state_path(base_domain)
    if no_persist_state:
        try:
            if resume_path.exists():
                resume_path.unlink()
                print(f"  [resume] No persistencia activa; estado eliminado: {resume_path}")
        except Exception:
            pass
        # Eliminar también URLs pendientes de sesiones anteriores.
        try:
            pending_path = _pending_urls_path(base_domain)
            if pending_path.exists():
                pending_path.unlink()
                print(f"  [resume] Fichero pending eliminado: {pending_path}")
        except Exception:
            pass
        resume_state = {}
    else:
        if bool(getattr(args, "reset_resume_state", False)):
            try:
                if resume_path.exists():
                    resume_path.unlink()
                    print(f"  [resume] Estado previo eliminado al iniciar: {resume_path}")
            except Exception as e:
                print(f"  [resume] WARN no se pudo limpiar estado previo: {e}", file=sys.stderr)
        resume_state = _load_resume_state(resume_path)
    processed_categories = set(str(u).strip() for u in (resume_state.get("processed_categories") or []) if str(u).strip())
    if not args.sel_imagen:
        args.sel_imagen = profile["sel_imagen"]
    if not args.sel_contenedor:
        args.sel_contenedor = profile["sel_contenedor"]

    print(f"\n{'='*60}")
    print(f"  KingStar Web Scraper (Chrome CDP directo)")
    print(f"  Web:     {base_url}")
    print(f"  Dominio: {base_domain}")
    print(f"  Profundidad: {args.depth}  |  Máx páginas/cat: {args.max_pages}")
    print(f"  Chrome CDP: {cdp_host}:{cdp_port}")
    print(f"{'='*60}\n")

    # ── Conectar a Chrome ─────────────────────────────────────
    cdp = CDPClient(cdp_port, cdp_host=cdp_host)
    try:
        await cdp.connect()
    except Exception as e:
        print(f"\n[ERROR] {e}", file=sys.stderr)
        return 1

    # ── Navegar a la URL base ─────────────────────────────────
    print(f"\n[1/5] Navegando a {base_url} ...")
    try:
        await cdp.navigate(base_url)
        if not args.manual_capture:
            await maybe_accept_cookies(cdp)
    except Exception as e:
        print(f"[ERROR] Error navegando: {e}", file=sys.stderr)
        await cdp.close()
        return 1

    current_url = await cdp.get_current_url()
    print(f"  Página cargada: {current_url}")

    # Blindaje inicial: si la web redirige de entrada a una ficha/no-categoría,
    # regresar a la URL base antes de extraer categorías o esperar Play.
    stabilized_url, _ = await _stabilize_navigation(
        cdp,
        expected_url=base_url,
        fallback_url=base_url,
        base_domain=base_domain,
        label="base",
        auto_accept_cookies=not bool(args.manual_capture),
    )
    if stabilized_url != current_url:
        print(f"  [guard] URL base estabilizada: {stabilized_url}")

    # ── Definir estrategia de descubrimiento ──────────────────
    seed_only_env = (os.getenv("KS_DISCOVER_SEED_ONLY", "1") or "1").strip().lower() in {"1", "true", "yes", "y"}
    seed_only_mode = bool(args.seed_only or seed_only_env) and not bool(args.allow_link_discovery)

    # La captura manual tiene prioridad incluso con modo estricto:
    # permite seleccionar exactamente qué URLs procesar sin descubrimiento aleatorio.
    manual_mode = bool(args.manual_capture)

    # ── Extraer categorías principales ────────────────────────
    categories: list[dict] = []
    manual_next_page_sel: str = ""

    if manual_mode:
        manual_session_id = str(int(time.time() * 1000))
        print(f"\n[2/5] Captura manual activada")
        print("  1) En el navegador: pulsa 'Capturar URLs' en index y cada categoría")
        print("  2) Cuando termines: pulsa 'Play'")
        print("  3) El scraper probará cada URL capturada (deduplicada)")
        await reset_manual_capture_state(cdp, base_domain, session_id=manual_session_id)
        await install_manual_capture_overlay(
            cdp,
            base_domain,
            session_id=manual_session_id,
            initial_selectors={
                "sel_nombre": args.sel_nombre,
                "sel_precio": args.sel_precio,
                "sel_imagen": args.sel_imagen,
                "sel_precio_ficha": args.sel_precio_ficha,
            },
        )
        ok_play, play_reason = await wait_for_manual_play(
            cdp,
            base_domain,
            timeout_seconds=max(0, int(args.manual_wait_seconds or 0)),
            expected_url=base_url,
            session_id=manual_session_id,
        )
        if not ok_play:
            if play_reason == "browser_closed":
                print("[ERROR] Navegador cerrado durante captura manual (antes de Play).", file=sys.stderr)
            elif play_reason == "stopped_by_user":
                print("[INFO] Proceso detenido por el usuario desde el botón Stop.")
                await cdp.close()
                return 0
            else:
                print("[ERROR] Tiempo agotado esperando Play en captura manual.", file=sys.stderr)
            await cdp.close()
            return 1

        manual_selectors = await read_manual_indicator_selectors(
            cdp,
            base_domain,
            session_id=manual_session_id,
        )
        if manual_selectors.get("sel_nombre"):
            args.sel_nombre = manual_selectors["sel_nombre"]
        if manual_selectors.get("sel_precio"):
            args.sel_precio = manual_selectors["sel_precio"]
        if manual_selectors.get("sel_imagen"):
            args.sel_imagen = manual_selectors["sel_imagen"]
        if manual_selectors.get("sel_precio_ficha"):
            args.sel_precio_ficha = manual_selectors["sel_precio_ficha"]
        manual_next_page_sel: str = manual_selectors.get("next_page_selector") or ""

        print("  [manual] Indicadores seleccionados:")
        print(f"    nombre: {args.sel_nombre}")
        print(f"    precio listado: {args.sel_precio}")
        print(f"    imagen: {args.sel_imagen}")
        print(f"    precio ficha: {args.sel_precio_ficha}")
        print(f"    siguiente página: {manual_next_page_sel or '(no marcado)'}")

        captured_urls = await read_manual_captured_urls(cdp, base_domain, session_id=manual_session_id)
        filtered: list[str] = []
        for u in captured_urls:
            if _is_valid_category_url(u, base_domain, reference_url=base_url):
                filtered.append(u)

        # Regla estricta para MediaMarkt: solo categorías /category/.
        if "mediamarkt" in str(base_domain or "").lower():
            filtered = [u for u in filtered if "/category/" in str(u).lower()]

        uniq_filtered: list[str] = []
        seen_filtered: set[str] = set()
        for u in filtered:
            key = u.rstrip("/")
            if key in seen_filtered:
                continue
            seen_filtered.add(key)
            uniq_filtered.append(u)

        if args.manual_capture_file and not no_persist_state:
            try:
                out = Path(args.manual_capture_file).resolve()
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(uniq_filtered, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"  [manual] URLs capturadas guardadas en: {out}")
            except Exception as e:
                print(f"  [manual] WARN no se pudo guardar manual_capture_file: {e}", file=sys.stderr)

        categories = [{"url": u, "text": "captura-manual"} for u in uniq_filtered]
        print(f"  URLs capturadas válidas: {len(categories)}")
    elif seed_only_mode:
        print(f"\n[2/5] Modo estricto activo (solo URL semilla + paginación)")
        await install_manual_capture_overlay(cdp, base_domain)
        categories = [{"url": base_url, "text": "seed-url"}]
        print("  Se omite descubrimiento de categorías/subcategorías")
        print("  Panel activo: Pause y selector de 'cargar más/siguiente'")
    else:
        print(f"\n[2/5] Extrayendo categorías del menú ...")
        categories = await extract_category_links(cdp, base_domain, start_url=base_url, current_url=base_url)
        base_norm = base_url.rstrip("/")
        # Evita reciclar la URL semilla como categoría a explorar en bucle.
        categories = [c for c in categories if str(c.get("url") or "").rstrip("/") != base_norm]
        print(f"  {len(categories)} categorías encontradas")
        for cat in categories[:10]:
            print(f"    - [{cat['text'][:40]}] {cat['url']}")
        if len(categories) > 10:
            print(f"    ... y {len(categories)-10} más")

    if not categories:
        print("  WARN: No se encontraron categorías.", file=sys.stderr)
        await cdp.close()
        return 1

    # ── Navegar categorías y detectar paginación ──────────────
    all_sections_raw = resume_state.get("all_sections") if isinstance(resume_state.get("all_sections"), dict) else {}
    all_sections: dict[str, dict] = {
        str(k): v for k, v in all_sections_raw.items() if isinstance(k, str) and isinstance(v, dict)
    }
    if processed_categories and not all_sections:
        print("  [resume] Checkpoint sin secciones válidas; reiniciando categorías procesadas")
        processed_categories.clear()
        resume_state = {}

    pag_type_global = str(resume_state.get("pag_type_global") or "query_param")
    pag_format_global = str(resume_state.get("pag_format_global") or "?page={NUM}")
    pag_inc_global = int(resume_state.get("pag_inc_global") or 1)
    pagination_detected = bool(resume_state.get("pagination_detected") or False)
    load_more_detected = bool(resume_state.get("load_more_detected") or False)

    if processed_categories or all_sections:
        print(f"  [resume] Estado previo cargado: categorías procesadas={len(processed_categories)} secciones={len(all_sections)}")

    def _persist_checkpoint() -> None:
        if no_persist_state:
            return
        _save_resume_state(
            resume_path,
            {
                "domain": base_domain,
                "processed_categories": sorted(processed_categories),
                "all_sections": all_sections,
                "pag_type_global": pag_type_global,
                "pag_format_global": pag_format_global,
                "pag_inc_global": pag_inc_global,
                "pagination_detected": pagination_detected,
                "load_more_detected": load_more_detected,
                "updated_at": _now_iso(),
            },
        )

    print(f"\n[3/5] Navegando categorías (depth={args.depth}) ...")

    cats_to_process = categories[:args.max_categories]

    # URL estable de retorno: la URL de inicio (no la URL actual del navegador,
    # que puede ser redirigida por JavaScript de la web a páginas de producto).
    safe_return_url = base_url

    for i, cat in enumerate(cats_to_process):
        cat_url = cat["url"]
        cat_text = cat["text"] or cat_url
        previous_url = safe_return_url
        print(f"\n  [{i+1}/{len(cats_to_process)}] {cat_text[:50]} → {cat_url}")

        await maybe_wait_if_paused(cdp, base_domain, label="categorías")

        if cat_url in processed_categories:
            print("    [resume] Ya procesada anteriormente, se omite")
            continue

        # Filtrar categorías de comida por URL/texto antes de navegar
        if _is_food_category(cat_url, cat_text):
            print(f"    [skip-food] Categoría de comida descartada: {cat_text[:50]}")
            processed_categories.add(cat_url)
            _persist_checkpoint()
            continue

        try:
            await cdp.navigate(cat_url)
            if not manual_mode:
                await maybe_accept_cookies(cdp)
        except Exception as e:
            print(f"    WARN: Error navegando {cat_url}: {e}", file=sys.stderr)
            processed_categories.add(cat_url)
            _persist_checkpoint()
            continue

        actual_url, current_page_info = await _stabilize_navigation(
            cdp,
            expected_url=cat_url,
            fallback_url=previous_url,
            base_domain=base_domain,
            label="categoría",
            auto_accept_cookies=not manual_mode,
        )

        if not _is_valid_category_url(actual_url, base_domain, reference_url=cat_url):
            print(f"    [skip] Redirigida a página no-categoría: {actual_url}")
            await _return_to_previous(cdp, previous_url, "categoría anterior")
            processed_categories.add(cat_url)
            _persist_checkpoint()
            continue

        # CAPTCHA check — si se detecta, abortar TODA la web
        if await detect_captcha(cdp):
            print(f"  [CAPTCHA] Detectado en {actual_url} — ABORTANDO toda la web", file=sys.stderr)
            await cdp.close()
            return EXIT_CAPTCHA_ABORT

        if not manual_mode:
            load_more_clicks = await maybe_expand_load_more(
                cdp,
                base_domain=base_domain,
                reference_url=actual_url,
            )
            if load_more_clicks:
                load_more_detected = True
                print(f"    'Mostrar más' expandido {load_more_clicks} vez/veces")

        # Detectar "next" siempre (para saber si esta sección tiene paginación)
        next_href = await detect_pagination(cdp, base_domain=base_domain, reference_url=actual_url, next_page_selector=manual_next_page_sel)
        has_next = bool(next_href and next_href != actual_url)

        if not pagination_detected and has_next:
            pt, pf, pi = _detect_pagination_pattern(actual_url, next_href)
            pag_type_global, pag_format_global, pag_inc_global = pt, pf, pi
            pagination_detected = True
            print(f"    Paginación: tipo={pt} formato={pf} inc={pi}")

        if actual_url not in all_sections:
            has_prods, prod_count = await detect_has_products(cdp, min_products=12, sel_nombre=args.sel_nombre, sel_precio=args.sel_precio)
            if not has_prods:
                score = int(current_page_info.get("score", 0) or 0)
                classification = str(current_page_info.get("classification") or "unknown")
                if classification == "unknown" and score <= 3:
                    print(f"    [stuck] Página sin señales suficientes ({score}) → volver y seguir")
                print(f"    Solo {prod_count} producto(s) o sin precio/imagen — descartada (mín 8)")
                await _return_to_previous(cdp, previous_url, "categoría anterior")
            else:
                actual_pages = await detect_max_page(cdp) if has_next else 1
                if actual_pages == 1 and has_next:
                    actual_pages = args.max_pages
                actual_pages = min(actual_pages, args.max_pages)
                all_sections[actual_url] = {
                    "url": actual_url, "text": cat_text,
                    "pag_type": pag_type_global, "pag_format": pag_format_global,
                    "pag_inc": pag_inc_global,
                    "actual_pages": actual_pages,
                    "product_count": prod_count,
                }
                print(f"    Añadida ({actual_pages} pág, ~{prod_count} productos)")

        # Siempre buscar subcategorías independientemente de si tiene productos
        if args.depth >= 2 and not manual_mode and not seed_only_mode:
            subcats = await extract_category_links(cdp, base_domain, start_url=base_url, current_url=actual_url)
            subcats_new = [
                s for s in subcats
                if s["url"] not in all_sections
                and s["url"] not in [c["url"] for c in cats_to_process]
                and str(s.get("url") or "").rstrip("/") != str(actual_url or "").rstrip("/")
                and str(s.get("url") or "").rstrip("/") != str(cat_url or "").rstrip("/")
            ]
            if subcats_new:
                print(f"    → {len(subcats_new)} subcategorías")
            for subcat in subcats_new[:args.max_subcategories]:
                sub_url = subcat["url"]
                sub_text = subcat["text"] or sub_url
                category_url = actual_url

                # Filtrar comida en subcategorías también
                if _is_food_category(sub_url, sub_text):
                    print(f"      [skip-food] {sub_text[:40]}")
                    continue

                print(f"      [{sub_text[:40]}] {sub_url}")
                await maybe_wait_if_paused(cdp, base_domain, label="subcategorías")
                try:
                    await cdp.navigate(sub_url)
                    if not manual_mode:
                        await maybe_accept_cookies(cdp)
                    actual_sub, sub_page_info = await _stabilize_navigation(
                        cdp,
                        expected_url=sub_url,
                        fallback_url=category_url,
                        base_domain=base_domain,
                        label="subcategoría",
                        auto_accept_cookies=not manual_mode,
                    )

                    if not _is_valid_category_url(actual_sub, base_domain, reference_url=sub_url):
                        print(f"      [skip] Redirigida a no-categoría: {actual_sub}")
                        await _return_to_previous(cdp, category_url, "categoría padre")
                        continue

                    # CAPTCHA check en subcategoría
                    if await detect_captcha(cdp):
                        print(f"  [CAPTCHA] Detectado en {actual_sub} — ABORTANDO toda la web", file=sys.stderr)
                        await cdp.close()
                        return EXIT_CAPTCHA_ABORT

                    if not manual_mode:
                        sub_load_more_clicks = await maybe_expand_load_more(
                            cdp,
                            base_domain=base_domain,
                            reference_url=actual_sub,
                        )
                        if sub_load_more_clicks:
                            load_more_detected = True
                            print(f"      'Mostrar más' expandido {sub_load_more_clicks} vez/veces")

                    sub_next = await detect_pagination(cdp, base_domain=base_domain, reference_url=actual_sub)
                    sub_has_next = bool(sub_next and sub_next != actual_sub)

                    if not pagination_detected and sub_has_next:
                        pt, pf, pi = _detect_pagination_pattern(actual_sub, sub_next)
                        pag_type_global, pag_format_global, pag_inc_global = pt, pf, pi
                        pagination_detected = True
                        print(f"      Paginación: tipo={pt} formato={pf}")

                    if actual_sub not in all_sections:
                        has_sub_prods, sub_prod_count = await detect_has_products(cdp, min_products=12)
                        if not has_sub_prods:
                            score = int(sub_page_info.get("score", 0) or 0)
                            classification = str(sub_page_info.get("classification") or "unknown")
                            if classification == "unknown" and score <= 3:
                                print(f"        [stuck] Subcategoría sin señales suficientes ({score}) → volver")
                            print(f"        Solo {sub_prod_count} producto(s) o sin precio/imagen — descartada")
                            await _return_to_previous(cdp, category_url, "categoría padre")
                        else:
                            actual_sub_pages = await detect_max_page(cdp) if sub_has_next else 1
                            if actual_sub_pages == 1 and sub_has_next:
                                actual_sub_pages = args.max_pages
                            actual_sub_pages = min(actual_sub_pages, args.max_pages)
                            all_sections[actual_sub] = {
                                "url": actual_sub, "text": sub_text,
                                "pag_type": pag_type_global, "pag_format": pag_format_global,
                                "pag_inc": pag_inc_global,
                                "actual_pages": actual_sub_pages,
                                "product_count": sub_prod_count,
                            }
                            print(f"        Añadida ({actual_sub_pages} pág, ~{sub_prod_count} productos)")
                            await _return_to_previous(cdp, category_url, "categoría padre")
                except Exception as e:
                    print(f"      WARN: {e}", file=sys.stderr)
                    await _return_to_previous(cdp, category_url, "categoría padre")

            processed_categories.add(cat_url)
            _persist_checkpoint()

    await cdp.close()

    print(f"\n  Total secciones: {len(all_sections)}")

    if not all_sections:
        print("[ERROR] No se descubrió ninguna sección.", file=sys.stderr)
        return 1

    # ── Generar URLs paginadas ────────────────────────────────
    all_urls: list[str] = []
    for sec in all_sections.values():
        sec_pages = sec.get("actual_pages", args.max_pages)
        paginated = _generate_paginated_urls(
            sec["url"], sec_pages,
            sec["pag_type"], sec["pag_format"], sec["pag_inc"],
        )
        all_urls.extend(paginated)

    print(f"  URLs totales (paginación real por sección): {len(all_urls)}")

    # ── Validar URLs con Playwright ───────────────────────────
    if not args.skip_validation:
        print(f"\n[4/5] Validando {len(all_urls)} URLs con Playwright...")
        selectors_for_validation = {
            "nombre": args.sel_nombre or profile["sel_nombre"],
            "precio": args.sel_precio or profile["sel_precio"],
            "contenedor": args.sel_contenedor or "",
        }
        all_urls, failed_urls = _validate_with_playwright(
            all_urls, selectors_for_validation, sample_size=args.validation_sample
        )
        if failed_urls:
            print(f"  {len(failed_urls)} URLs fallaron la validacion:")
            for f in failed_urls:
                print(f"    x {f['url']}: {f.get('reason', '?')}")
        print(f"  OK: {len(all_urls)} URLs pasan la validacion")
        if not all_urls:
            print("[ERROR] Ninguna URL paso la validacion. Abortando.", file=sys.stderr)
            return 1
    else:
        print(f"\n[info] Validacion Playwright saltada (--skip-validation)")

    # ── Guardar resultado en JSON para revisión ───────────────
    import datetime
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = os.path.join(os.path.dirname(__file__), f"scrape_{base_domain}_{ts}.json")
    json_data = {
        "domain": base_domain,
        "scraped_at": ts,
        "total_sections": len(all_sections),
        "total_urls": len(all_urls),
        "captcha_abort": False,
        "ok": True,
        "load_more_detected": load_more_detected,
        "click_mas": LOAD_MORE_SELECTOR if load_more_detected else None,
        "paginacion": {"tipo": pag_type_global, "formato": pag_format_global},
        "sections": [
            {
                "url": s["url"],
                "text": s.get("text", ""),
                "pages": s.get("actual_pages", 1),
                "product_count": s.get("product_count", "?"),
                "urls_generadas": _generate_paginated_urls(
                    s["url"], s.get("actual_pages", 1),
                    s["pag_type"], s["pag_format"], s["pag_inc"]
                ),
            }
            for s in all_sections.values()
        ],
        "all_urls": all_urls,
    }
    if not no_persist_state:
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(json_data, f, ensure_ascii=False, indent=2)
        print(f"\n  Resultado guardado en: {json_path}")
    else:
        print("\n  [no-persist] Resultado JSON en disco deshabilitado")
        # Imprimir resumen parseble en stdout para que remote_worker.py lo lea
        print(f"KS_DISCOVER_RESULT: {json.dumps({'total_urls': len(all_urls), 'total_sections': len(all_sections), 'domain': base_domain, 'ok': True})}")

    if not no_persist_state:
        try:
            if resume_path.exists():
                resume_path.unlink()
                print(f"  [resume] Checkpoint limpiado: {resume_path}")
        except Exception:
            pass

    # ── Dry-run ───────────────────────────────────────────────
    if args.dry_run:
        print(f"\n[DRY-RUN] Se añadirían {len(all_urls)} URLs al proveedor {base_domain!r}")
        print("Primeras 20:")
        for u in all_urls[:20]:
            print(f"  + {u}")
        print("\nEjecuta sin --dry-run para insertar en KingStar.")
        return 0

    # ── Subida deshabilitada temporalmente ───────────────────
    if not UPLOAD_ENABLED:
        print(f"\n[5/5] SUBIDA DESHABILITADA (UPLOAD_ENABLED=False)")
        print(f"  URLs listas para subir: {len(all_urls)}")
        print(f"  Primeras 20:")
        for u in all_urls[:20]:
            print(f"    + {u}")
        print(f"\n  Para habilitar la subida, cambia UPLOAD_ENABLED=True en web_scraper.py")
        return 0

    # ── Registrar proveedor ───────────────────────────────────
    print(f"\n[5/5] Insertando en KingStar ...")

    if args.create_provider or args.update_provider:
        existing = _get_providers()
        if base_domain in existing and not args.update_provider:
            print(f"  [provider] Proveedor {base_domain!r} ya existe (usa --update-provider para actualizar).")
        else:
            action = "Actualizando" if base_domain in existing else "Creando"
            print(f"  [provider] {action} proveedor {base_domain!r} ...")
            _create_provider(
                base_domain,
                args,
                pag_type_global,
                pag_format_global,
                pag_inc_global,
                LOAD_MORE_SELECTOR if load_more_detected else None,
            )

    # ── Añadir URLs ───────────────────────────────────────────
    push_token = _url_push_token() or args.push_token
    if args.push_token:
        os.environ["KINGSTAR_URL_PUSH_TOKEN"] = args.push_token

    total_added = 0
    batch_size = 100
    pending_urls = [] if no_persist_state else _load_pending_urls(base_domain)
    urls_to_upload = []
    if pending_urls:
        print(f"  [urls] Reintentando {len(pending_urls)} URLs pendientes por caída previa")
        urls_to_upload.extend(pending_urls)
    urls_to_upload.extend(all_urls)
    upload_pending: list[str] = []

    if push_token:
        # Método 1: push protegido por token al backend
        description = f"WebScraper: {base_domain}"
        for i in range(0, len(urls_to_upload), batch_size):
            batch = urls_to_upload[i:i + batch_size]
            try:
                added = _relay_push(batch, description)
                total_added += added
                print(f"  [urls] Lote {i//batch_size + 1}: {added} URLs añadidas (push)")
            except Exception as e:
                print(f"  [urls] WARN lote {i//batch_size + 1}: {e}", file=sys.stderr)
                upload_pending.extend(batch)
    else:
        # Método 2: /links/crear directo (sin auth)
        print("  [urls] Sin push token → usando /links/crear directo")
        for url in urls_to_upload:
            try:
                query = {
                    "base_url": url,
                    "proveedor": base_domain,
                    "total_paginas": 1,
                }
                result = _http("POST", "/links/crear", query=query)
                if isinstance(result, dict) and result.get("exito"):
                    total_added += result.get("cantidad", 1)
                elif isinstance(result, list):
                    total_added += 1
                else:
                    total_added += 1
            except Exception as e:
                print(f"    WARN: {url}: {e}", file=sys.stderr)
                upload_pending.append(url)

    if not no_persist_state:
        _save_pending_urls(base_domain, upload_pending)
        if upload_pending:
            print(f"  [urls] Pendientes guardadas para reintento automático: {len(upload_pending)}")

    print(f"  Total añadidas: {total_added} / {len(urls_to_upload)}")

    print(f"\n{'='*60}")
    print(f"  Scraping completado")
    print(f"  Dominio:   {base_domain}")
    print(f"  Secciones: {len(all_sections)}")
    print(f"  URLs:      {len(all_urls)}")
    print(f"  Paginador: tipo={pag_type_global} formato={pag_format_global}")
    print(f"{'='*60}\n")
    return 0


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Scraper automático via Chrome CDP directo - KingStar"
    )
    parser.add_argument("--url", required=True, help="URL base a scrappear")
    parser.add_argument("--domain", help="Dominio del proveedor (auto si no se especifica)")
    parser.add_argument("--cdp-port", type=int, default=DEFAULT_CDP_PORT,
                        help=f"Puerto CDP de Chrome (default: {DEFAULT_CDP_PORT})")
    parser.add_argument("--cdp-host", default=os.getenv("KS_DISCOVER_CDP_HOST", "localhost"),
                        help="Host CDP de Chrome (default: localhost)")
    parser.add_argument("--depth", type=int, default=2,
                        help="Profundidad de subcategorías (1 o 2, default: 2)")
    parser.add_argument("--max-pages", type=int, default=5,
                        help="Máximo páginas por categoría (default: 5)")
    parser.add_argument("--max-categories", type=int, default=200,
                        help="Máximo categorías principales (default: 200)")
    parser.add_argument("--max-subcategories", type=int, default=100,
                        help="Máximo subcategorías por categoría (default: 100)")
    parser.add_argument("--create-provider", action="store_true",
                        help="Crear el proveedor en KingStar si no existe")
    parser.add_argument("--update-provider", action="store_true",
                        help="Actualizar selectores del proveedor aunque ya exista")
    parser.add_argument("--dry-run", action="store_true",
                        help="Mostrar qué haría sin ejecutar cambios")
    parser.add_argument("--backend-url", default="",
                        help="URL del backend KingStar (default: http://localhost:8000)")
    parser.add_argument("--push-token", default="",
                        help="Token para subir URLs (o env KINGSTAR_URL_PUSH_TOKEN)")
    # Selectores CSS
    parser.add_argument("--sel-nombre", default="", help="Selector CSS nombre del producto")
    parser.add_argument("--sel-precio", default="", help="Selector CSS precio")
    parser.add_argument("--sel-precio-ficha", default="", help="Selector CSS precio dentro de la ficha de producto")
    parser.add_argument("--sel-imagen", default="", help="Selector CSS imagen")
    parser.add_argument("--sel-contenedor", default="", help="Selector CSS contenedor")
    # Validación
    parser.add_argument("--skip-validation", action="store_true",
                        help="Saltar validación Playwright (sube todas las URLs sin comprobar)")
    parser.add_argument("--validation-sample", type=int, default=3,
                        help="Nº de URLs a testear en la validación (default: 3)")
    parser.add_argument("--resume-state", default="",
                        help="Ruta JSON para guardar/retomar progreso del discover")
    parser.add_argument("--reset-resume-state", action="store_true",
                        help="Ignorar y borrar estado previo de discover al iniciar")
    parser.add_argument("--no-persist-state", action="store_true",
                        help="No guardar estado/artefactos de discover en disco")
    # Paginación manual (se auto-detecta si no se especifica)
    parser.add_argument("--paginador-tipo", default="",
                        choices=["", "offset", "path_num", "query_param"])
    parser.add_argument("--paginador-formato", default="")
    parser.add_argument("--paginador-incremento", type=int, default=0)
    parser.add_argument("--upload-enabled", action="store_true",
                        help="Habilitar subida a KingStar (por defecto deshabilitada)")
    parser.add_argument("--manual-capture", action="store_true",
                        help="Modo manual: captura URLs desde botones en el navegador y luego procesa esas URLs")
    parser.add_argument("--manual-wait-seconds", type=int, default=0,
                        help="Timeout esperando Play en modo manual (0 = sin límite)")
    parser.add_argument("--manual-capture-file", default="",
                        help="Ruta JSON opcional para guardar URLs capturadas manualmente")
    parser.add_argument("--seed-only", action="store_true",
                        help="Modo estricto: procesa solo la URL semilla y su paginación (sin categorías/subcategorías)")
    parser.add_argument("--allow-link-discovery", action="store_true",
                        help="Desactiva modo estricto y permite descubrir categorías/subcategorías")

    args = parser.parse_args()

    if args.backend_url:
        global BACKEND_URL
        BACKEND_URL = args.backend_url.rstrip("/")

    if args.upload_enabled:
        global UPLOAD_ENABLED
        UPLOAD_ENABLED = True

    return asyncio.run(scrape_website(args))


if __name__ == "__main__":
    raise SystemExit(main())
