from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable
from urllib.parse import urlparse

from playwright.async_api import async_playwright, Browser

from app.amazon_url_utils import normalize_amazon_url

log = logging.getLogger(__name__)

# ── Browser pool global ──────────────────────────────────────────────────────
# Reutilizar una instancia de Chromium evita el coste de arranque (~3-8s) por scrape.
_pw_instance = None   # async_playwright context manager
_pw_browser: Browser | None = None
_pw_lock: asyncio.Lock | None = None


def _get_pw_lock() -> asyncio.Lock:
    global _pw_lock
    if _pw_lock is None:
        _pw_lock = asyncio.Lock()
    return _pw_lock


async def get_shared_browser() -> Browser:
    """Devuelve el browser compartido, arrancándolo si no existe todavía."""
    global _pw_instance, _pw_browser
    async with _get_pw_lock():
        if _pw_browser is not None:
            try:
                # Comprobar que sigue vivo
                if _pw_browser.is_connected():
                    return _pw_browser
            except Exception:
                pass
        # Arrancar (o re-arrancar tras crash)
        try:
            if _pw_instance is not None:
                try:
                    await _pw_instance.__aexit__(None, None, None)
                except Exception:
                    pass
        except Exception:
            pass
        _pw_instance = async_playwright()
        p = await _pw_instance.__aenter__()
        _pw_browser = await p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-infobars",
                "--window-size=1920,1080",
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
            ],
        )
        log.info("[price_checker] Browser compartido arrancado")
        return _pw_browser


async def close_shared_browser():
    """Cierra el browser compartido (llamar en shutdown)."""
    global _pw_instance, _pw_browser
    try:
        if _pw_browser is not None:
            await _pw_browser.close()
        if _pw_instance is not None:
            await _pw_instance.__aexit__(None, None, None)
    except Exception:
        pass
    _pw_browser = None
    _pw_instance = None


_DOMAIN_SEMAPHORES: dict[str, asyncio.Semaphore] = {}

# Semáforo global para limitar peticiones concurrentes a Amazon.
# Lanzar 10 en paralelo desde la misma IP dispara el anti-bot de Amazon.
# Máx 2 concurrentes evita el burst; los 404 (TR/BE) liberan el slot en <5s.
_AMAZON_GLOBAL_SEM: asyncio.Semaphore | None = None
_AMAZON_SEM_LOCK: asyncio.Lock | None = None


def _get_amazon_sem() -> asyncio.Semaphore:
    global _AMAZON_GLOBAL_SEM, _AMAZON_SEM_LOCK
    if _AMAZON_GLOBAL_SEM is None:
        # Scrapling usa Chromium con fingerprint stealth — soporta más concurrencia
        # que curl_cffi (que compartía IP sin stealth). 5 permite cubrir los 10
        # dominios en 2 rondas en vez de 5.
        _AMAZON_GLOBAL_SEM = asyncio.Semaphore(5)
    return _AMAZON_GLOBAL_SEM

# Versiones de Chrome disponibles en curl_cffi para rotar y evitar fingerprinting
_CFFI_CHROME_VERSIONS = [
    "chrome110", "chrome116", "chrome119", "chrome120",
    "chrome123", "chrome124", "chrome131", "chrome136",
]

# User-Agents reales de Chrome en distintas versiones para rotar en Playwright
_PW_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]

# Accept-Language correcto por dominio Amazon
_MARKET_LANG = {
    "amazon.es":     "es-ES,es;q=0.9,en;q=0.8",
    "amazon.de":     "de-DE,de;q=0.9,en;q=0.8",
    "amazon.fr":     "fr-FR,fr;q=0.9,en;q=0.8",
    "amazon.it":     "it-IT,it;q=0.9,en;q=0.8",
    "amazon.co.uk":  "en-GB,en;q=0.9",
    "amazon.nl":     "nl-NL,nl;q=0.9,en;q=0.8",
    "amazon.pl":     "pl-PL,pl;q=0.9,en;q=0.8",
    "amazon.se":     "sv-SE,sv;q=0.9,en;q=0.8",
    "amazon.com.be": "nl-BE,nl;q=0.9,fr-BE;q=0.8,en;q=0.7",
    "amazon.com.tr": "tr-TR,tr;q=0.9,en;q=0.8",
}

def _cffi_version_for_url(url: str) -> str:
    """Elige una versión de Chrome aleatoria (distinta en cada llamada)."""
    return random.choice(_CFFI_CHROME_VERSIONS)

def _lang_for_url(url: str) -> str:
    for domain, lang in _MARKET_LANG.items():
        if domain in url:
            return lang
    return "es-ES,es;q=0.9,en;q=0.8"

# ks_log se importa de forma diferida para evitar import circular en tests
def _ks(category: str, message: str, level: str = "INFO", **kw):
    try:
        from app.ks_logs import ks_log
        ks_log(category, message, level=level, **kw)
    except Exception:
        pass


STATIC_PLAN_PATH = os.path.join(os.path.dirname(__file__), "static_scraping_plans.json")


@dataclass
class PriceResult:
    """Resultado de un scraping de precio."""
    price: float          # 0.0 si no se pudo obtener
    available: bool       # False si detectamos "No disponible" / out-of-stock
    raw_text: str = ""    # texto bruto encontrado (debug)
    seller: str = ""      # Vendedor del Buy Box (vacío si no se pudo obtener)
    bsr: int | None = None
    bsr_categoria: str | None = None
    badge_compras: int | None = None
    num_reseñas: int | None = None
    is_best_seller: bool = False  # True si tiene badge "#1 más vendido" aunque no haya BSR numérico
    nombre: str = ""      # Nombre del producto en Amazon
    imagen: str = ""      # URL de la imagen principal del producto
    peso_g:   int | None = None   # Peso del producto en gramos (de la ficha técnica de Amazon)
    largo_cm: float | None = None # Dimensiones del producto (de Amazon)
    ancho_cm: float | None = None
    alto_cm:  float | None = None
    ean: str | None = None        # EAN/GTIN extraído de la ficha de producto del proveedor
    num_variaciones: int | None = None  # nº de variaciones del listado padre (BSR agregado)


def parse_price_text(text: str | None, dominio: str = "") -> float:
    """Importe en EUROS. Si el precio viene en otra divisa, lo convierte.

    Antes borraba los simbolos (£, kr, zl, $, TRY) y devolvia el numero pelado,
    asi que 20 GBP entraban como 20 EUR (~17% de margen inflado) y con coronas
    suecas el error era de x11. La conversion ya existia (moneda_utils +
    tipos_cambio.json del BCE) pero solo se aplicaba en el lado proveedor
    (scrape_script.py), no aqui, que es donde se revalida el precio antes de
    comparar con Amazon.

    Sin tasa para esa divisa devuelve 0.0 a proposito: el producto se trata como
    sin precio, mejor que compararlo con un importe falso.

    `dominio` es el respaldo para cuando el precio llega sin simbolo (p.ej.
    "249" de una tienda sueca): la moneda se deduce del TLD. Hoy ninguna llamada
    lo pasa, porque los precios llegan con su simbolo; queda disponible para
    quien lo necesite.
    """
    if not text:
        return 0.0

    # La moneda se detecta ANTES de limpiar: despues ya no quedan pistas.
    try:
        from app.moneda_utils import detectar_moneda, a_euros
    except Exception:
        try:
            from moneda_utils import detectar_moneda, a_euros
        except Exception:
            detectar_moneda = None
            a_euros = None
    _moneda = detectar_moneda(text, dominio) if detectar_moneda else "EUR"

    raw = (
        str(text)
        .replace("\xa0", " ")
        .replace("EUR", "")
        .replace("GBP", "")
        .replace("£", "")
        .replace("€", "")
        .replace("$", "")
        .replace("zł", "")
        .replace("PLN", "")
        .replace("SEK", "")
        .replace("kr", "")
        .replace("TRY", "")
        .replace("₺", "")
        .strip()
    )

    # Captura números tipo: 1.234,56 | 1234,56 | 1234.56 | 1 234,56 | 2,258.30
    m = re.search(r"(\d[\d\s\.,]*\d|\d)", raw)
    if not m:
        return 0.0

    num = m.group(0).replace(" ", "")

    # Detectar formato por posición del último separador:
    # - Si el último separador es ',' y tiene dígitos después → 1234,56 (europeo sin miles)
    # - Si tiene ambos separadores, el que aparece ÚLTIMO es el decimal
    last_dot = num.rfind(".")
    last_comma = num.rfind(",")

    if last_dot > 0 and last_comma > 0:
        if last_comma > last_dot:
            # Europeo: 1.234,56 → coma es decimal, punto es miles
            num = num.replace(".", "").replace(",", ".")
        else:
            # Anglosajón: 2,258.30 → punto es decimal, coma es miles
            num = num.replace(",", "")
    elif last_comma > 0 and last_dot < 0:
        # Solo coma: 1234,56 → coma es decimal
        num = num.replace(",", ".")
    # Si solo hay punto o ninguno, dejarlo como está

    num = "".join(ch for ch in num if ch.isdigit() or ch == ".")
    # Si hay múltiples puntos (p.ej. "2.258.30" por doble replace), quedarnos con el último
    if num.count(".") > 1:
        parts = num.split(".")
        num = "".join(parts[:-1]) + "." + parts[-1]

    try:
        v = float(num)
    except Exception:
        return 0.0
    if v <= 0:
        return 0.0
    if _moneda and _moneda != "EUR" and a_euros is not None:
        _eur = a_euros(v, _moneda)
        return 0.0 if _eur is None else _eur
    return v


def _load_static_plan_for_url(url: str) -> dict | None:
    try:
        dominio = urlparse(url).netloc.replace("www.", "").strip().lower()
        if not dominio:
            return None
        if not os.path.exists(STATIC_PLAN_PATH):
            return None
        with open(STATIC_PLAN_PATH, "r", encoding="utf-8") as f:
            planes = json.load(f)
        # En el JSON suele venir sin www.
        return planes.get(dominio)
    except Exception:
        return None


async def _get_first_text(page, selectors: Iterable[str], *, _debug_label: str = "") -> str | None:
    for sel in selectors:
        try:
            loc = page.locator(sel)
            n = await loc.count()
            if n <= 0:
                log.debug("[price_checker] %s selector='%s' → 0 elementos", _debug_label, sel)
                continue
            txt = (await loc.first.inner_text(timeout=4000)).strip()
            if txt:
                log.debug("[price_checker] %s selector='%s' → '%s'", _debug_label, sel, txt[:80])
                return txt
            log.debug("[price_checker] %s selector='%s' → %d elem pero texto vacío", _debug_label, sel, n)
        except Exception as exc:
            log.debug("[price_checker] %s selector='%s' → excepción: %s", _debug_label, sel, exc)
    return None


async def _scrape_provider_cffi(url: str, selectors: list[str]) -> PriceResult | None:
    """Fallback curl_cffi para scraping de precio de proveedor cuando Playwright falla."""
    try:
        from curl_cffi.requests import AsyncSession
        from bs4 import BeautifulSoup
        async with AsyncSession(impersonate="chrome124") as s:
            r = await s.get(url, timeout=20, headers={"Accept-Language": "es-ES,es;q=0.9"})
            if r.status_code != 200:
                return None
            soup = BeautifulSoup(r.text, "html.parser")

            # Intentar con selectores del plan estático primero
            for sel in selectors:
                try:
                    el = soup.select_one(sel)
                    if not el:
                        # meta tags
                        if sel.startswith("meta"):
                            el = soup.select_one(sel)
                            if el:
                                txt = el.get("content", "")
                                v = parse_price_text(txt)
                                if v > 0:
                                    log.info("[price_checker][proveedor][cffi] Precio vía meta '%s': %.2f€", sel, v)
                                    return PriceResult(price=v, available=True, raw_text=txt)
                        continue
                    if "meta" in sel.lower():
                        txt = el.get("content", "")
                    else:
                        txt = el.get_text(strip=True)
                    v = parse_price_text(txt)
                    if v > 0:
                        log.info("[price_checker][proveedor][cffi] Precio vía '%s': %.2f€", sel, v)
                        return PriceResult(price=v, available=True, raw_text=txt)
                except Exception:
                    pass

            # Fallback: meta tags de precio
            for meta_sel in [
                'meta[property="product:price:amount"]',
                'meta[property="og:price:amount"]',
                'meta[itemprop="price"]',
                'meta[name="price"]',
            ]:
                el = soup.select_one(meta_sel)
                if el:
                    txt = el.get("content", "")
                    v = parse_price_text(txt)
                    if v > 0:
                        log.info("[price_checker][proveedor][cffi] Precio vía meta '%s': %.2f€", meta_sel, v)
                        return PriceResult(price=v, available=True, raw_text=txt)

            # Fallback: buscar patrón €/EUR en el HTML
            price_matches = re.findall(
                r'(\d[\d.,\s]{0,8})\s*(?:€|EUR)',
                r.text
            )
            valid_prices = [parse_price_text(m) for m in price_matches]
            valid_prices = [x for x in valid_prices if 1.0 < x < 100000]
            if valid_prices:
                from collections import Counter
                precio = Counter(valid_prices).most_common(1)[0][0]
                log.info("[price_checker][proveedor][cffi] Precio vía regex HTML: %.2f€", precio)
                return PriceResult(price=precio, available=True, raw_text=f"regex:{precio}")

        return None
    except ImportError:
        log.debug("[price_checker][proveedor][cffi] curl_cffi no disponible")
        return None
    except Exception as exc:
        log.debug("[price_checker][proveedor][cffi] excepción: %s", exc)
        return None


def _extract_ean_from_product_html_raw(html: str) -> str | None:
    """Extrae EAN/GTIN de la ficha de producto a partir del HTML crudo.

    Orden de prioridad:
    1. JSON-LD gtin13 / gtin / gtin14 / isbn
    2. Campo "ean" en window.__PRELOADED_STATE__ (MediaMarkt)
    3. Patrón -EAN13- en la URL actual (NovoAtalho, ya debería venir del scraper)
    4. Regex \\d{13} en campos ean/gtin del HTML
    """
    import json as _json

    # 1. JSON-LD
    for raw_ld in re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html, re.DOTALL | re.IGNORECASE
    ):
        try:
            ld = _json.loads(raw_ld.strip())
            items = ld if isinstance(ld, list) else [ld]
            for item in items:
                if not isinstance(item, dict):
                    continue
                for field in ("gtin13", "gtin12", "gtin", "gtin14", "isbn", "gtin8", "identifier"):
                    val = item.get(field) or ""
                    val = str(val).strip()
                    if re.match(r'^\d{8,14}$', val):
                        return val
                # Decathlon usa "gtins": [...]
                gtins = item.get("gtins") or []
                if isinstance(gtins, list):
                    for g in gtins:
                        g = str(g).strip()
                        if re.match(r'^\d{8,14}$', g) and not g.startswith('2'):
                            return g
        except Exception:
            continue

    # 2. Campo "ean" en __PRELOADED_STATE__ (MediaMarkt)
    m = re.search(r'"ean"\s*:\s*"(\d{8,14})"', html)
    if m:
        return m.group(1)

    # 3. Campo ean/gtin/barcode en JSON genérico (Shopify barcode, bygghemma customattr, etc.)
    m = re.search(r'"(?:ean13?|gtin1[23]?|barcode|EAN-nr)"\s*:\s*"(\d{8,14})"', html, re.IGNORECASE)
    if m:
        return m.group(1)

    # 4. itemprop gtin13 en HTML (PrestaShop / kontrolsat)
    m = re.search(r'itemprop=["\']gtin13["\'][^>]*>(\d{8,14})<', html, re.IGNORECASE)
    if m:
        return m.group(1)

    # 5. Shopify product-info__barcode-value span
    m = re.search(r'class=["\'][^"\']*barcode[^"\']*["\'][^>]*>(\d{8,14})<', html, re.IGNORECASE)
    if m:
        return m.group(1)

    # 6. EAN en tabla HTML de especificaciones (bygghemma, genérico)
    #    Patrón: label "EAN" o "EAN-nr" en una celda, valor en la celda siguiente
    m = re.search(r'EAN[^<]{0,10}</[^>]+>\s*<[^>]+>\s*(\d{8,14})\s*<', html, re.IGNORECASE)
    if m:
        return m.group(1).strip()

    # 7. <meta itemprop="gtin13" content="..."> — el atributo, no el texto del nodo.
    #    bresser.de y otras Shopware lo publican asi; el patron 4 solo casaba con
    #    <span itemprop=...>123</span>.
    m = re.search(r'itemprop=["\'](?:gtin1[2348]?|gtin|ean)["\'][^>]*content=["\'](\d{8,14})["\']', html, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.search(r'content=["\'](\d{8,14})["\'][^>]*itemprop=["\'](?:gtin1[2348]?|gtin|ean)["\']', html, re.IGNORECASE)
    if m:
        return m.group(1)

    # 8. dataLayer / JS inline: productEAN, ean_code, gtin = "..." (berrybase.de)
    m = re.search(r'(?:productEAN|ean_?code|product_?ean)["\']?\s*[:=]\s*["\'](\d{8,14})["\']', html, re.IGNORECASE)
    if m:
        return m.group(1)

    return None



def _extract_ean_from_product_html(html: str) -> str | None:
    """Igual que _raw, pero solo devuelve codigos que identifiquen el producto.

    Sin esta puerta entraban ids internos de tienda y codigos con el digito de
    control mal: medido el 2026-10-01, el 37,6% de los EAN guardados no valia.
    """
    bruto = _extract_ean_from_product_html_raw(html)
    if not bruto:
        return None
    try:
        from app.ean_utils import normalizar_ean
    except Exception:
        try:
            from ean_utils import normalizar_ean
        except Exception:
            return bruto
    return normalizar_ean(bruto)


async def scrape_price_provider(url: str) -> PriceResult:
    log.info("[price_checker][proveedor] Iniciando scrape → %s", url)
    _ks("comparador", "[Verificador] Scrapeando precio proveedor", url_proveedor=url)
    plan = _load_static_plan_for_url(url)
    selectors: list[str] = []
    if plan:
        # Priorizar selector de ficha de producto (para verificador)
        precio_ficha = (plan.get("selectores") or {}).get("precio_ficha")
        if precio_ficha:
            if isinstance(precio_ficha, list):
                selectors.extend([str(s) for s in precio_ficha if s])
            elif isinstance(precio_ficha, str) and precio_ficha.strip():
                selectors.append(precio_ficha.strip())

        # También añadir los selectores de precio del listado como fallback
        # Soporta tanto "precio" (carrefour) como "sel_precio" (pccomponentes)
        for _key in ("precio", "sel_precio"):
            precio_sel = (plan.get("selectores") or {}).get(_key)
            if isinstance(precio_sel, list):
                selectors.extend([str(s) for s in precio_sel if s])
            elif isinstance(precio_sel, str) and precio_sel.strip():
                selectors.append(precio_sel.strip())

    # Fallbacks comunes cuando no hay plan (o el plan no encaja con ficha de producto)
    if not selectors:
        log.info("[price_checker][proveedor] Sin plan estático para %s — usando selectores genéricos", url)
        selectors.extend(
            [
                ".buybox__price--current",  # Carrefour (ejemplo típico)
                "[class*='price--current']",
                "[class*='price__current']",
                "[itemprop='price']",
            ]
        )
    else:
        log.info("[price_checker][proveedor] Plan estático cargado con %d selectores: %s", len(selectors), selectors)

    fallback_meta_selectors = [
        'meta[property="product:price:amount"]',
        'meta[property="og:price:amount"]',
        'meta[itemprop="price"]',
        'meta[name="price"]',
    ]

    _ean_proveedor: str | None = None
    _raw_html: str | None = None
    browser = await get_shared_browser()
    context = await browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        locale="es-ES",
    )
    page = await context.new_page()
    try:
        resp = await page.goto(url, timeout=25000, wait_until="domcontentloaded")
        status = resp.status if resp else "?"
        final_url = page.url
        page_title = ""
        try:
            page_title = await page.title()
        except Exception:
            pass
        log.info(
            "[price_checker][proveedor] Página cargada: status=%s url_final='%s' título='%s'",
            status, final_url, page_title,
        )
        _ks(
            "comparador",
            f"[Verificador] Proveedor cargado: {page_title[:60]!r}",
            url_proveedor=url,
            url_final=final_url,
            http_status=status,
            page_title=page_title[:120],
        )

        if str(status) in ("403", "429", "503"):
            log.warning("[price_checker][proveedor] HTTP %s → sin disponibilidad confirmada", status)
            _ks("comparador", f"[Verificador] Proveedor bloqueó la petición: HTTP {status}",
                level="WARN", url_proveedor=url, http_status=status)

        # Extraer EAN de la ficha del proveedor (best-effort, no bloquea el precio)
        try:
            _raw_html = await page.content()
            _ean_proveedor = _extract_ean_from_product_html(_raw_html)
            if _ean_proveedor:
                log.debug("[price_checker][proveedor] EAN extraído: %s", _ean_proveedor)
        except Exception:
            pass

        if selectors:
            txt = await _get_first_text(page, selectors, _debug_label="proveedor")
            v = parse_price_text(txt)
            if v > 0:
                log.info("[price_checker][proveedor] Precio encontrado: %.2f€  raw='%s'", v, (txt or "")[:60])
                _ks("comparador", f"[Verificador] Proveedor precio OK: {v:.2f}€",
                    url_proveedor=url, precio=v, raw_text=(txt or "")[:60])
                return PriceResult(price=v, available=True, raw_text=txt or "", ean=_ean_proveedor)
            log.info("[price_checker][proveedor] Selectores principales sin precio — probando meta tags")

        # Fallback: meta tags
        for sel in fallback_meta_selectors:
            try:
                node = page.locator(sel).first
                if await node.count() <= 0:
                    continue
                content = await node.get_attribute("content")
                v = parse_price_text(content)
                if v > 0:
                    log.info("[price_checker][proveedor] Precio vía meta '%s': %.2f€", sel, v)
                    _ks("comparador", f"[Verificador] Proveedor precio vía meta: {v:.2f}€",
                        url_proveedor=url, precio=v, selector=sel)
                    return PriceResult(price=v, available=True, raw_text=content or "", ean=_ean_proveedor)
            except Exception as exc:
                log.debug("[price_checker][proveedor] meta selector '%s' excepción: %s", sel, exc)

        # Fallback: JSON-LD schema.org (fiable en PCComponentes y otros SPA con SSR)
        try:
            html_content = _raw_html or await page.content()
            import json as _json
            for raw_ld in re.findall(
                r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
                html_content, re.DOTALL | re.IGNORECASE
            ):
                try:
                    ld = _json.loads(raw_ld.strip())
                    offers = ld.get("offers") or {}
                    if isinstance(offers, dict):
                        # Preferir offers.offers.price (precio directo) sobre lowPrice/highPrice
                        nested = offers.get("offers") or {}
                        if isinstance(nested, dict):
                            v = parse_price_text(str(nested.get("price", "")))
                            if v > 0:
                                log.info("[price_checker][proveedor] Precio vía JSON-LD offers.offers.price: %.2f€", v)
                                _ks("comparador", f"[Verificador] Proveedor precio vía JSON-LD: {v:.2f}€",
                                    url_proveedor=url, precio=v)
                                return PriceResult(price=v, available=True, raw_text=f"json-ld:{v}", ean=_ean_proveedor)
                        v = parse_price_text(str(offers.get("lowPrice", "") or offers.get("price", "")))
                        if v > 0:
                            log.info("[price_checker][proveedor] Precio vía JSON-LD offers.lowPrice: %.2f€", v)
                            _ks("comparador", f"[Verificador] Proveedor precio vía JSON-LD: {v:.2f}€",
                                url_proveedor=url, precio=v)
                            return PriceResult(price=v, available=True, raw_text=f"json-ld:{v}", ean=_ean_proveedor)
                except Exception:
                    continue
        except Exception as exc:
            log.debug("[price_checker][proveedor] JSON-LD fallback excepción: %s", exc)

        # Último recurso: regex sobre HTML crudo (solo strings claramente precio: "XX,XX€" o "XX.XX€")
        try:
            html_content = _raw_html or await page.content()
            price_matches = re.findall(
                r'(\d{1,6}[.,]\d{2})\s*(?:€|EUR)',
                html_content,
            )
            log.debug("[price_checker][proveedor] Fallback regex HTML — matches: %s", price_matches[:10])
            valid = [parse_price_text(m) for m in price_matches]
            valid = [x for x in valid if x >= 2.0]
            if valid:
                from collections import Counter
                precio_html = Counter(valid).most_common(1)[0][0]
                log.info("[price_checker][proveedor] Precio vía regex HTML: %.2f€", precio_html)
                _ks("comparador", f"[Verificador] Proveedor precio vía regex HTML: {precio_html:.2f}€",
                    url_proveedor=url, precio=precio_html)
                return PriceResult(price=precio_html, available=True, raw_text=f"regex:{precio_html}", ean=_ean_proveedor)
        except Exception as exc:
            log.debug("[price_checker][proveedor] Fallback regex HTML excepción: %s", exc)

        log.warning(
            "[price_checker][proveedor] Playwright no pudo extraer precio — probando curl_cffi. "
            "url='%s' status=%s título='%s'",
            url, status, page_title,
        )
        cffi_result = await _scrape_provider_cffi(url, selectors)
        if cffi_result and cffi_result.price > 0:
            if _ean_proveedor and not cffi_result.ean:
                cffi_result.ean = _ean_proveedor
            log.info("[price_checker][proveedor] Precio vía curl_cffi: %.2f€", cffi_result.price)
            _ks("comparador", f"[Verificador] Proveedor precio vía curl_cffi: {cffi_result.price:.2f}€",
                url_proveedor=url, precio=cffi_result.price)
            return cffi_result

        _ks(
            "comparador",
            "[Verificador] No se pudo extraer precio del proveedor",
            level="WARN",
            url_proveedor=url,
            url_final=final_url,
            http_status=status,
            page_title=page_title[:120],
            selectores_probados=selectors,
        )
        return PriceResult(price=0.0, available=True, raw_text="", ean=_ean_proveedor)
    except Exception as exc:
        log.exception("[price_checker][proveedor] Excepción inesperada scrapeando %s", url)
        _ks("comparador", "[Verificador] Excepción scrapeando proveedor",
            level="ERROR", url_proveedor=url, error=str(exc))
        cffi_result = await _scrape_provider_cffi(url, selectors)
        if cffi_result and cffi_result.price > 0:
            return cffi_result
        return PriceResult(price=0.0, available=True, raw_text="")
    finally:
        await context.close()


_AMAZON_SELLER_SELECTORS = [
    "#sellerProfileTriggerId",                         # "Vendido por X" en buy box normal
    "#tabular-buybox-truncate-0 .a-size-small a",      # Buy box tabular (desktop)
    "#tabular-buybox .tabular-buybox-text a",
    "#merchant-info a",                                # Algunos layouts
    "#soldByThirdParty a",
    ".mbcMerchantName",
]


async def _extract_amazon_seller(page) -> str:
    """Intenta extraer el nombre del vendedor del Buy Box de Amazon."""
    for sel in _AMAZON_SELLER_SELECTORS:
        try:
            loc = page.locator(sel)
            n = await loc.count()
            if n <= 0:
                continue
            txt = (await loc.first.inner_text(timeout=3000)).strip()
            if txt:
                log.debug("[price_checker][amazon] Seller vía '%s': '%s'", sel, txt[:80])
                return txt
        except Exception as exc:
            log.debug("[price_checker][amazon] seller selector '%s' excepción: %s", sel, exc)
    return ""


# ── Selectores / textos que indican producto NO disponible en Amazon ────────
_AMAZON_UNAVAILABLE_SELECTORS = [
    "span.a-color-price.a-text-bold",           # "No disponible."
    "#availabilityInsideBuyBox_feature_div",     # bloque de disponibilidad
    "#availability span.a-color-price",          # "Currently unavailable"
    "#outOfStock span.a-color-price",
]
_AMAZON_UNAVAILABLE_KEYWORDS = [
    "no disponible",      # ES
    "currently unavailable",  # EN
    "not available",      # EN
    "agotado",            # ES
    "out of stock",       # EN
    "non disponibile",    # IT
    "nicht verfügbar",    # DE
    "nicht vorrätig",     # DE
    "pas disponible",     # FR
    "indisponible",       # FR
    "niet beschikbaar",   # NL
    "niedostępny",        # PL
    "obecnie niedostępny", # PL - "currently unavailable"
    "inte tillgänglig",   # SE
    "niet leverbaar",     # NL
    "stokta yok",         # TR
    "mevcut değil",       # TR
    "şu anda mevcut değil",  # TR
    "bu ürün şu anda",    # TR
    "server is busy",     # Server Busy page
    "we're sorry",        # Amazon error page
    "something went wrong",
]

# Frases que indican que el producto directamente NO EXISTE en ese mercado (404 disfrazado).
# Se tratan como NOT_FOUND (precio=0, available=True) sin contar como error.
_AMAZON_NOT_FOUND_PHRASES = [
    # ES
    "buscas algo",
    "no corresponde a una página válida",
    "lo sentimos. la dirección web",
    # PL
    "szukasz czegoś",
    "przykro nam. adres internetowy",
    # TR
    "aradığınız bir şey mi var",
    "karşılık gelmiyor",
    "üzgünüz. girdiğiniz web adresi",
    # DE
    "suchen sie etwas",
    "die eingegebene internetadresse",
    # FR
    "vous cherchez quelque chose",
    "l'adresse que vous avez saisie",
    # IT
    "stai cercando qualcosa",
    "l'indirizzo web che hai inserito",
    # NL
    "zoekt u iets",
    "het webadres dat u heeft ingevoerd",
    # SE
    "letar du efter något",
    "webbadressen du angav",
    # UK/EN generic
    "looking for something",
    "the web address you entered",
    "dogs of amazon",  # Amazon 404 page EN
]


async def _amazon_is_unavailable(page) -> tuple[bool, str]:
    """Devuelve (True, motivo) si Amazon indica que el producto NO está disponible."""
    for sel in _AMAZON_UNAVAILABLE_SELECTORS:
        try:
            loc = page.locator(sel)
            if await loc.count() <= 0:
                continue
            txt = (await loc.first.inner_text(timeout=4000)).strip().lower()
            if any(kw in txt for kw in _AMAZON_UNAVAILABLE_KEYWORDS):
                return True, f"{sel}: '{txt[:80]}'"
        except Exception as exc:
            log.debug("[price_checker][amazon] _unavailable selector '%s' excepción: %s", sel, exc)

    # También revisar el bloque #availability genérico
    try:
        avail_loc = page.locator("#availability")
        if await avail_loc.count() > 0:
            avail_txt = (await avail_loc.first.inner_text(timeout=4000)).strip().lower()
            if any(kw in avail_txt for kw in _AMAZON_UNAVAILABLE_KEYWORDS):
                return True, f"#availability: '{avail_txt[:80]}'"
    except Exception as exc:
        log.debug("[price_checker][amazon] _unavailable #availability excepción: %s", exc)

    return False, ""


def _parse_bsr_number(text: str) -> int | None:
    """Extrae el entero de un texto tipo 'N.º 4.823 en Hogar y cocina'."""
    m = re.search(r"[\d][\d\.\,\s]*", text.replace("\xa0", " "))
    if not m:
        return None
    raw = m.group(0).strip().replace(".", "").replace(",", "").replace(" ", "")
    try:
        v = int(raw)
        return v if v > 0 else None
    except (ValueError, TypeError):
        return None


def _parse_bsr_categoria(text: str) -> str | None:
    """Extrae la categoría raíz de un texto BSR de Amazon.

    Busca el patrón 'Nº XXXX en CATEGORÍA', asegurando que el 'en'
    viene DESPUÉS del número BSR (no el primer 'en' del texto como
    'Clasificación en los más vendidos').
    """
    # Buscar "Nº X en CATEGORÍA" — el "en" debe ir tras el número
    # Cubre: "N.º 4.823 en X", "Nº1 en X", "nº1 en X", "#4,823 in X"
    m = re.search(
        r"(?:N[º.°]+|nº|#)\s*[\d][\d.,\s]*\s+(?:en|in)\s+([^(\n#]+)",
        text, re.IGNORECASE
    )
    if m:
        cat = m.group(1).strip()
        # Truncar en paréntesis o salto de línea
        cat = re.split(r"[\(\n\r]", cat)[0].strip()
        return cat[:200] if cat else None
    return None


def _pick_root_bsr(entries: list[tuple[int, str]]) -> tuple[int | None, str | None]:
    """De todas las entradas BSR de una página, devuelve la de CATEGORÍA RAÍZ.

    Amazon lista varias clasificaciones por producto, p.ej.::

        Nº2.544 en Electrónica            ← categoría RAÍZ (más productos → rank mayor)
        Nº31 en Protectores de pantalla   ← subcategoría hoja (rank menor)

    El BSR NO es comparable entre categorías: un #31 en una hoja vende mucho menos
    que un #31 en la raíz. Nuestras tablas de ventas están calibradas para la
    categoría RAÍZ, así que de todas las entradas nos quedamos con la de MAYOR
    rank absoluto (la raíz, que tiene más productos compitiendo). Coger la primera
    entrada (subcategoría) sobreestimaba sistemáticamente las ventas.
    """
    validos = [(b, c) for b, c in entries if b and b > 0]
    if not validos:
        return None, None
    # Mayor rank = categoría con más productos = raíz.
    bsr, categoria = max(validos, key=lambda e: e[0])
    return bsr, categoria


async def _extract_is_bestseller(page) -> bool:
    """Detecta si el producto tiene el badge '#1 más vendido' de Amazon."""
    selectors = [
        ".best_seller_badge_unified_text",
        "#best-seller-badge",
        "span[id*='best-seller']",
        ".bestseller-badge",
        "i[aria-label*='más vendido']",
        "i[aria-label*='best seller']",
        "i[aria-label*='Best Seller']",
        "span.badge-label",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel)
            if await loc.count() > 0:
                txt = (await loc.first.inner_text(timeout=2000)).strip()
                if re.search(r"más vendido|best.?seller", txt, re.IGNORECASE):
                    log.debug("[price_checker][bestseller] badge encontrado vía '%s': %r", sel, txt[:60])
                    return True
        except Exception:
            pass
    # Búsqueda en el body como último recurso (texto visible)
    try:
        body_txt = await page.locator("body").inner_text(timeout=4000)
        if re.search(r"[Ee]l\s+n[.º°]+\s*1\s+más vendido|#1\s+best\s+seller", body_txt, re.IGNORECASE):
            log.debug("[price_checker][bestseller] badge encontrado en body text")
            return True
    except Exception:
        pass
    return False


async def _extract_bsr(page) -> tuple[int | None, str | None]:
    """Extrae BSR (categoría raíz) de una página de Amazon."""
    entries: list[tuple[int, str]] = []

    # Selector 1: #detailBulletsWrapper_feature_div
    try:
        loc = page.locator("#detailBulletsWrapper_feature_div")
        if await loc.count() > 0:
            items = page.locator("#detailBulletsWrapper_feature_div li")
            n = await items.count()
            for i in range(n):
                txt = (await items.nth(i).inner_text(timeout=3000)).strip()
                if re.search(r"N[º.°]\s*[\d]|Best Sellers|Clasificaci", txt, re.IGNORECASE):
                    # Buscar todas las entradas BSR dentro del bloque
                    spans = items.nth(i).locator("span")
                    ns = await spans.count()
                    for j in range(ns):
                        stxt = (await spans.nth(j).inner_text(timeout=2000)).strip()
                        bnum = _parse_bsr_number(stxt)
                        if bnum:
                            cat = _parse_bsr_categoria(stxt)
                            if cat:
                                entries.append((bnum, cat))
    except Exception as exc:
        log.debug("[price_checker][bsr] selector1 exc: %s", exc)

    # Selector 2: #productDetails_detailBullets_sections1 tr
    if not entries:
        try:
            rows = page.locator("#productDetails_detailBullets_sections1 tr")
            n = await rows.count()
            for i in range(n):
                header = page.locator(f"#productDetails_detailBullets_sections1 tr:nth-child({i+1}) th")
                if await header.count() > 0:
                    hdr_txt = (await header.first.inner_text(timeout=2000)).strip()
                    if re.search(r"Clasificaci|Best Sellers", hdr_txt, re.IGNORECASE):
                        td = page.locator(f"#productDetails_detailBullets_sections1 tr:nth-child({i+1}) td")
                        if await td.count() > 0:
                            td_txt = (await td.first.inner_text(timeout=3000)).strip()
                            # Puede contener múltiples líneas con N.º X en Categoría
                            for line in re.split(r"\n|#", td_txt):
                                bnum = _parse_bsr_number(line)
                                if bnum:
                                    cat = _parse_bsr_categoria(line)
                                    if cat:
                                        entries.append((bnum, cat))
        except Exception as exc:
            log.debug("[price_checker][bsr] selector2 exc: %s", exc)

    # Selector 3: spans con "N.º X en Categoría"
    if not entries:
        try:
            all_spans = page.locator(".a-section .a-spacing-mini span, #prodDetails span, #detailBullets_feature_div span")
            ns = await all_spans.count()
            for i in range(min(ns, 30)):
                stxt = (await all_spans.nth(i).inner_text(timeout=1500)).strip()
                if re.search(r"N[º.°]\s*[\d]|#\s*[\d]", stxt):
                    bnum = _parse_bsr_number(stxt)
                    if bnum:
                        cat = _parse_bsr_categoria(stxt)
                        if cat:
                            entries.append((bnum, cat))
        except Exception as exc:
            log.debug("[price_checker][bsr] selector3 exc: %s", exc)

    if not entries:
        return None, None

    # Quedarse con la categoría RAÍZ (mayor rank), no con la subcategoría hoja.
    bsr, categoria = _pick_root_bsr(entries)
    log.debug("[price_checker][bsr] entries=%s → raíz bsr=%s cat='%s'", entries[:3], bsr, categoria)
    return bsr, categoria


_BADGE_BUCKETS = {
    "50+": 50, "100+": 100, "200+": 200, "500+": 500,
    "1k+": 1000, "1K+": 1000, "2k+": 2000, "2K+": 2000,
    "5k+": 5000, "5K+": 5000, "10k+": 10000, "10K+": 10000,
    "20k+": 20000, "20K+": 20000, "50k+": 50000, "50K+": 50000,
}


async def _extract_badge_compras(page) -> int | None:
    """Extrae el badge de compras del último mes de Amazon (ej. '1K+ comprado')."""
    try:
        # Buscar el elemento que contiene el badge de compras
        selectors = [
            "#social-proofing-faceout-title-tk_bought",
            "span[id*='bought']",
            ".social-proofing-faceout-title",
            "#averageCustomerReviews + div span",
        ]
        for sel in selectors:
            loc = page.locator(sel)
            if await loc.count() > 0:
                txt = (await loc.first.inner_text(timeout=3000)).strip()
                if re.search(r"comprado|bought", txt, re.IGNORECASE):
                    # Extraer número: "1K+ comprado el mes pasado"
                    m = re.match(r"([\d]+[kK]?)\+", txt.strip())
                    if m:
                        raw = m.group(1).lower()
                        if raw.endswith("k"):
                            return int(raw[:-1]) * 1000
                        return int(raw)
                    # Buscar en el texto completo
                    for key, val in _BADGE_BUCKETS.items():
                        if key.lower() in txt.lower():
                            return val
                    # Número simple
                    m2 = re.search(r"(\d+)\+", txt)
                    if m2:
                        return int(m2.group(1))
        # Búsqueda más amplia en el body
        body_txt = await page.locator("body").inner_text(timeout=5000)
        m3 = re.search(r"([\d]+[kK]?)\+\s*(?:comprad[oa]s?|bought)", body_txt, re.IGNORECASE)
        if m3:
            raw = m3.group(1).lower()
            if raw.endswith("k"):
                return int(raw[:-1]) * 1000
            return int(raw)
    except Exception as exc:
        log.debug("[price_checker][badge] exc: %s", exc)
    return None


async def _extract_num_reseñas(page) -> int | None:
    """Extrae el número total de reseñas de Amazon."""
    selectors = [
        "#acrCustomerReviewText",
        "span[data-hook='total-review-count']",
        "#reviews-medley-footer .a-link-normal",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel)
            if await loc.count() > 0:
                txt = (await loc.first.inner_text(timeout=3000)).strip()
                # Extraer número: "4.823 valoraciones"
                m = re.search(r"([\d][\d\.\,\s]*)", txt)
                if m:
                    raw = m.group(1).replace(".", "").replace(",", "").replace(" ", "").strip()
                    try:
                        return int(raw)
                    except (ValueError, TypeError):
                        pass
        except Exception as exc:
            log.debug("[price_checker][reseñas] selector='%s' exc: %s", sel, exc)
    return None


async def _extract_nombre_amazon(page) -> str:
    """Extrae el nombre/título del producto de una página de Amazon."""
    selectors = [
        "#productTitle",
        "#title span",
        "h1.a-size-large",
        "h1 span",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if await loc.count() > 0:
                txt = (await loc.inner_text(timeout=3000)).strip()
                if txt:
                    return txt
        except Exception:
            pass
    return ""


async def _extract_imagen_amazon(page) -> str:
    """Extrae la URL de la imagen principal del producto de una página de Amazon."""
    selectors = [
        "#landingImage",
        "#imgBlkFront",
        "#main-image",
        "#ebooksImgBlkFront",
        ".a-dynamic-image.a-stretch-vertical",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if await loc.count() > 0:
                # Intentar data-old-hires primero (mayor resolución)
                src = await loc.get_attribute("data-old-hires", timeout=2000)
                if not src:
                    src = await loc.get_attribute("src", timeout=2000)
                if src and src.startswith("http"):
                    return src
        except Exception:
            pass
    return ""


async def _extract_peso_amazon(page) -> dict:
    """Extrae peso y dimensiones del producto desde la ficha técnica de Amazon.

    Cubre todos los formatos encontrados en Amazon ES:
    - Formato 1 (detailBullets): "Dimensiones del producto : 30 x 20 x 10 cm; 500 g"
    - Formato 2 (tabla prodDetails): "Dimensiones del artículo ... 32,5f. x 33an. x 67,5al. centímetros"
    - Formato 3 (libro/música detailBullets): "Dimensiones : 17 x 1 x 26 cm" + "Peso del producto : 2,2 kg"
    - Formato 4 (Apple/tech): "Alto: 3,09 cm  Ancho: 2,18 cm  Grosor: 2,4 cm  Peso: 5,3 g"
    - Formato 5 (mm): "10 x 10 x 10 milímetros"
    """
    result = {"peso_g": None, "largo_cm": None, "ancho_cm": None, "alto_cm": None}

    _PESO_BLACKLIST = [
        "máximo", "maximo", "maximum", "maximal", "recomendado", "soporta",
        "capacidad de carga", "load capacity", "carga máxima",
    ]
    detail_selectors = [
        "#detailBullets_feature_div li",
        "#productDetails_techSpec_section_1 tr",
        "#productDetails_detailBullets_sections1 tr",
        "#prodDetails tr",
        "table.prodDetTable tr",
        "#detail-bullets li",
        ".content-grid-block tr",
    ]
    dim_labels = [
        "dimensiones del producto", "dimensiones del artículo", "dimensiones artículo",
        "dimensiones", "product dimensions", "item dimensions", "item package dimensions",
        "dimensions du produit", "dimensions de l’article", "dimensions de l'article",
        "abmessungen", "dimensioni", "dimensioni dell’articolo", "dimensioni dell'articolo",
        "tamaño del artículo",
    ]
    weight_labels = [
        "peso del producto", "peso del artículo", "peso del paquete",
        "product weight", "item weight", "package weight",
        "poids", "gewicht",
        "poids de l’article", "poids de l'article",
        "gewicht des artikels",
        "peso dell’articolo", "peso dell'articolo",
        "kilogrammes", "grammes", "chilogrammi", "grammi",
    ]
    weight_labels_risky = ["peso", "weight"]

    for sel in detail_selectors:
        try:
            rows = page.locator(sel)
            count = await rows.count()
            for i in range(min(count, 40)):
                try:
                    raw = (await rows.nth(i).inner_text(timeout=2000))
                    raw = raw.replace("\u200f", "").replace("\u200e", "").replace("\u202a", "")
                    row_txt = " ".join(raw.lower().split())

                    is_dim  = any(lbl in row_txt for lbl in dim_labels)
                    is_wt   = any(lbl in row_txt for lbl in weight_labels)
                    is_wt_r = (not is_wt) and any(lbl in row_txt for lbl in weight_labels_risky)

                    if (is_wt or is_wt_r) and any(bl in row_txt for bl in _PESO_BLACKLIST):
                        continue

                    if is_dim:
                        dims_cm = None

                        # Formato 1/2/3: N x N x N cm (con sufijos opcionales f./an./al./l.)
                        m = re.search(
                            r"([\d]+[.,][\d]+|[\d]+)[a-z.]*\s*[x\xd7]\s*([\d]+[.,][\d]+|[\d]+)[a-z.]*\s*[x\xd7]\s*([\d]+[.,][\d]+|[\d]+)[a-z.]*\s*(cent\w*|cm\b)",
                            row_txt
                        )
                        if m:
                            dims_cm = sorted([
                                float(m.group(1).replace(",", ".")),
                                float(m.group(2).replace(",", ".")),
                                float(m.group(3).replace(",", ".")),
                            ], reverse=True)

                        # Formato 5: mm / milímetros
                        if not dims_cm:
                            m = re.search(
                                r"([\d]+[.,][\d]+|[\d]+)[a-z.]*\s*[x\xd7]\s*([\d]+[.,][\d]+|[\d]+)[a-z.]*\s*[x\xd7]\s*([\d]+[.,][\d]+|[\d]+)[a-z.]*\s*(mil[ií]\w*|mm\b)",
                                row_txt
                            )
                            if m:
                                dims_cm = sorted([
                                    float(m.group(1).replace(",", ".")) / 10,
                                    float(m.group(2).replace(",", ".")) / 10,
                                    float(m.group(3).replace(",", ".")) / 10,
                                ], reverse=True)

                        # Formato 4 (Apple/tech): "Alto: 3,09 cm  Ancho: 2,18 cm  Grosor: 2,4 cm"
                        if not dims_cm:
                            vals = re.findall(
                                r"(?:alto|ancho|grosor|fondo|profundidad|largo|width|height|depth|length)\s*:?\s*([\d]+[.,][\d]+|[\d]+)\s*cm",
                                row_txt
                            )
                            if len(vals) >= 3:
                                dims_cm = sorted([float(v.replace(",", ".")) for v in vals[:3]], reverse=True)

                        if dims_cm and result["largo_cm"] is None:
                            result["largo_cm"] = dims_cm[0]
                            result["ancho_cm"] = dims_cm[1]
                            result["alto_cm"]  = dims_cm[2]

                        # Peso en la misma fila (tras ";")
                        if result["peso_g"] is None:
                            m_kg = re.search(r";\s*([\d]+[.,][\d]+|[\d]+)\s*kg", row_txt)
                            m_g  = re.search(r";\s*([\d]+[.,][\d]+|[\d]+)\s*g\b", row_txt)
                            if m_kg:
                                val = float(m_kg.group(1).replace(",", "."))
                                if 0.01 <= val <= 200:
                                    result["peso_g"] = int(round(val * 1000))
                            elif m_g:
                                val = float(m_g.group(1).replace(",", "."))
                                if 1 <= val <= 200000:
                                    result["peso_g"] = int(round(val))

                    if result["peso_g"] is None and (is_wt or is_wt_r):
                        m_kg = re.search(r"([\d]+[.,][\d]+|[\d]+)\s*(kg|kilogramos?|kilogrammes?|kilograms?|chilogramm[io]?)\b", row_txt)
                        m_g  = re.search(r"([\d]+[.,][\d]+|[\d]+)\s*(g|gramos?|grammes?|grams?|gramm[io]?)\b", row_txt)
                        if m_kg:
                            val = float(m_kg.group(1).replace(",", "."))
                            if 0.01 <= val <= 200:
                                result["peso_g"] = int(round(val * 1000))
                        elif m_g:
                            val = float(m_g.group(1).replace(",", "."))
                            if 1 <= val <= 200000:
                                result["peso_g"] = int(round(val))

                        # Formato Apple inline: "Peso: 5,3 g"
                        if result["peso_g"] is None:
                            m_ap = re.search(r"peso\s*:?\s*([\d]+[.,][\d]+|[\d]+)\s*(g|kg)\b", row_txt)
                            if m_ap:
                                val  = float(m_ap.group(1).replace(",", "."))
                                unit = m_ap.group(2)
                                if unit == "kg" and 0.01 <= val <= 200:
                                    result["peso_g"] = int(round(val * 1000))
                                elif unit == "g" and 1 <= val <= 200000:
                                    result["peso_g"] = int(round(val))

                except Exception:
                    continue
        except Exception:
            continue

        if result["peso_g"] is not None and result["largo_cm"] is not None:
            break

    return result



# Código postal representativo por mercado para fijar ubicación en Amazon
_MARKET_LOCATION = {
    "amazon.de":    ("https://www.amazon.de/",    "10115"),  # Berlín
    "amazon.fr":    ("https://www.amazon.fr/",    "75001"),  # París
    "amazon.it":    ("https://www.amazon.it/",    "00100"),  # Roma
    "amazon.co.uk": ("https://www.amazon.co.uk/", "EC1A"),   # Londres
}


async def _set_amazon_market_location(context, url_norm: str) -> None:
    """Abre una página temporal, fija la ubicación local vía el widget de dirección y la cierra."""
    market = next((m for m in _MARKET_LOCATION if m in url_norm), None)
    if not market:
        return
    homepage, zipcode = _MARKET_LOCATION[market]
    loc_page = await context.new_page()
    try:
        await loc_page.goto(homepage, wait_until="domcontentloaded", timeout=20000)
        await loc_page.wait_for_timeout(1500)
        loc_btn = loc_page.locator("#nav-global-location-popover-link, #glow-ingress-block")
        if await loc_btn.count() > 0:
            await loc_btn.first.click()
            # Esperar a que aparezca el input de código postal
            try:
                await loc_page.wait_for_selector("#GLUXZipUpdateInput", timeout=5000)
            except Exception:
                return
            zip_input = loc_page.locator("#GLUXZipUpdateInput")
            if await zip_input.count() > 0:
                await zip_input.first.fill(zipcode)
                await loc_page.wait_for_timeout(300)
                # Usar Enter para submit (evita problema con overlay que bloquea el botón)
                await zip_input.first.press("Enter")
                await loc_page.wait_for_timeout(2000)
                log.info("[price_checker][location] Ubicación fijada a %s (CP: %s)", market, zipcode)
    except Exception as exc:
        log.info("[price_checker][location] No se pudo fijar ubicación para %s: %s", market, exc)
    finally:
        await loc_page.close()


async def _set_amazon_market_location_on_page(page, url_norm: str) -> None:
    """Visita la homepage del mercado, extrae el token CSRF y llama directamente al
    endpoint de cambio de ubicación de Amazon para fijar el país de entrega."""
    market = next((m for m in _MARKET_LOCATION if m in url_norm), None)
    if not market:
        return
    homepage, zipcode = _MARKET_LOCATION[market]
    try:
        await page.goto(homepage, wait_until="domcontentloaded", timeout=12000)

        # El CSRF token solo aparece después de abrir el widget de ubicación
        await page.locator("#nav-global-location-popover-link, #glow-ingress-block").first.click()
        try:
            await page.wait_for_selector("#GLUXZipUpdateInput", timeout=5000)
        except Exception:
            log.debug("[price_checker][location] Widget de ubicación no apareció para %s", market)
            return

        csrf_token = await page.evaluate("""() => {
            // Buscar en input hidden (más fiable)
            const inp = document.querySelector('input[name=\"anti-csrftoken-a2z\"]');
            if (inp) return inp.value;
            // Buscar en el HTML
            const m = document.documentElement.outerHTML.match(/[\"']anti-csrftoken-a2z[\"'][:=][\"']([^\"']+)[\"']/);
            return m ? m[1] : null;
        }""")

        if not csrf_token:
            log.debug("[price_checker][location] No se encontró CSRF token para %s", market)
            return

        # Llamar al endpoint de cambio de ubicación directamente via fetch desde la página
        result = await page.evaluate(f"""async () => {{
            try {{
                const resp = await fetch('/portal-migration/hz/glow/address-change?actionSource=glow', {{
                    method: 'POST',
                    headers: {{
                        'Content-Type': 'application/json',
                        'anti-csrftoken-a2z': '{csrf_token}',
                        'X-Requested-With': 'XMLHttpRequest',
                    }},
                    body: JSON.stringify({{
                        locationType: 'LOCATION_INPUT',
                        zipCode: '{zipcode}',
                        deviceType: 'web',
                        storeContext: 'generic',
                        pageType: 'Gateway',
                        actionSource: 'glow',
                    }}),
                }});
                return resp.status;
            }} catch(e) {{ return -1; }}
        }}""")

        if result == 200:
            log.info("[price_checker][location] Ubicación fijada a %s (CP: %s)", market, zipcode)
        else:
            log.debug("[price_checker][location] address-change status=%s para %s", result, market)
    except Exception as exc:
        log.info("[price_checker][location] No se pudo fijar ubicación en page para %s: %s", market, exc)


async def _dismiss_amazon_cookie_wall(page) -> None:
    """Cierra overlays de Amazon EU (cookie walls + bot-check "Continua/Continue").

    Amazon DE/FR/IT/BE/NL/PL/SE/TR muestran un overlay o bot-check que tapa
    el precio. Intentamos hacer click en el botón correcto para descartarlo y,
    si la página cambia al producto real, esperamos a que el DOM se estabilice.
    """
    # El cookie wall de Amazon EU carga de forma lazy (JS): esperar hasta 3s a que aparezca
    # antes de intentar los selectores, para no disparar en falso si aún no existe.
    try:
        await page.wait_for_selector(
            "#sp-cc-wrapper, #sp-cc-rejectall-link, #sp-cc-accept, "
            "input[name='rejectAll'], input[name='acceptAll']",
            timeout=3000,
        )
    except Exception:
        pass  # Si no aparece en 3s, no hay cookie wall o ya fue descartado

    # 1. Selectores de consentimiento de cookies de Amazon EU
    _COOKIE_BTN_SELECTORS = [
        "#sp-cc-rejectall-link",
        "[id='sp-cc-rejectall-link']",
        "input[name='rejectAll']",
        "input[data-cel-widget='sp-cc-rejectall-link']",
        "a#sp-cc-rejectall-link",
        "button#sp-cc-rejectall-link",
        "button[data-cel-widget='sp-cc-rejectall-link']",
        "input[name='acceptAll']",
        "#sp-cc-accept",
        "[id='sp-cc-accept']",
        "input[data-cel-widget='sp-cc-accept']",
        "button#sp-cc-accept",
        "button[data-cel-widget='sp-cc-accept']",
    ]
    for sel in _COOKIE_BTN_SELECTORS:
        try:
            loc = page.locator(sel)
            if await loc.count() > 0:
                await loc.first.click(timeout=3000)
                await page.wait_for_timeout(1500)
                log.debug("[price_checker][amazon] Cookie wall cerrada vía '%s'", sel)
                return
        except Exception:
            pass

    # 2. Bot-check "Continua con gli acquisti / Continue shopping / Weiter shoppen…"
    #    Amazon muestra una página con un único input[type=submit] cuyo value es
    #    una variante de "continue" en el idioma del mercado.
    _BOT_CHECK_PHRASES = [
        "continua", "continue", "weiter", "doorgaan", "kontynuuj",
        "fortsätt", "devam", "aceptar", "accetta", "accepter", "akzeptieren",
        # Cookie walls por país
        "accept", "decline", "rifiuta", "ablehnen", "afwijzen",
        "accepteren", "weigeren",      # NL
        "odrzucić", "zaakceptować",    # PL
        "acceptera", "avvisa",         # SE (Avvisa = rechazar)
        "godkänn",                     # SE (Godkänn = aceptar)
        "kabul", "reddet",             # TR
        "accetta", "rifiuta",          # IT
        "akceptuj", "odrzuć",          # PL
    ]
    try:
        btns = page.locator("input[type='submit']")
        n = await btns.count()
        for i in range(min(n, 5)):
            try:
                val = (await btns.nth(i).get_attribute("value") or "").strip().lower()
                txt = ""
                try:
                    txt = (await btns.nth(i).inner_text(timeout=500)).strip().lower()
                except Exception:
                    pass
                combined = (val + " " + txt).lower()
                if any(ph in combined for ph in _BOT_CHECK_PHRASES):
                    await btns.nth(i).click(timeout=4000)
                    # Esperar a que el DOM del producto cargue
                    try:
                        await page.wait_for_selector(
                            ".priceToPay, #corePriceDisplay_desktop_feature_div, "
                            "span.a-price-whole, #availability, #productTitle",
                            timeout=8000,
                        )
                    except Exception:
                        await page.wait_for_timeout(2000)
                    log.debug("[price_checker][amazon] Bot-check cerrado vía submit '%s'", val[:40])
                    return
            except Exception:
                pass
    except Exception:
        pass

    # 3. Fallback: botón por texto visible (cookie walls con texto)
    _COOKIE_LABELS = [
        "ablehnen", "rejeter", "rifiuta", "afwijzen", "odmów", "avvisa", "reddet",
        "reject all", "rechazar", "rechazar todo", "accept all", "aceptar",
        "accepter", "akzeptieren",
        # UK / genérico
        "accept", "decline", "accept cookies", "decline cookies",
        "reject cookies", "save preferences",
        # Variantes adicionales
        "i accept", "i decline", "agree", "disagree",
    ]
    try:
        buttons = page.locator("button, a[id*='cookie'], a[id*='consent'], a[id*='sp-cc'], button[id*='sp-cc']")
        n = await buttons.count()
        for i in range(min(n, 15)):
            try:
                txt = (await buttons.nth(i).inner_text(timeout=1000)).strip().lower()
                if any(lbl in txt for lbl in _COOKIE_LABELS):
                    await buttons.nth(i).click(timeout=3000)
                    await page.wait_for_timeout(1500)
                    log.debug("[price_checker][amazon] Cookie wall cerrada vía texto '%s'", txt[:40])
                    return
            except Exception:
                pass
    except Exception:
        pass


# Sin proxy: la IP del servidor (española residencial) tiene acceso directo a todos
# los mercados Amazon EU. curl_cffi imita el TLS fingerprint de Chrome y evita el
# bloqueo por bot detection sin necesidad de proxy externo.
def _tor_proxy_for_url(url: str) -> str | None:
    return None


def _tor_ctrl_port_for_url(url: str) -> int | None:
    return None


def _rotate_tor_circuit(ctrl_port: int) -> bool:
    """Solicita NEWNYM al ControlPort de Tor para obtener un nuevo exit node."""
    import socket as _socket
    # Cookie del Tor del sistema (instancia principal)
    _COOKIE_PATHS = ["/run/tor/control.authcookie", "/var/run/tor/control.authcookie"]
    cookie = ""
    for path in _COOKIE_PATHS:
        try:
            with open(path, "rb") as f:
                cookie = f.read().hex()
            break
        except OSError:
            pass

    try:
        s = _socket.socket()
        s.settimeout(5)
        s.connect(("127.0.0.1", ctrl_port))
        auth_cmd = f"AUTHENTICATE {cookie}\r\n".encode() if cookie else b"AUTHENTICATE\r\n"
        s.send(auth_cmd)
        resp = s.recv(256)
        if b"250" not in resp:
            s.close()
            return False
        s.send(b"SIGNAL NEWNYM\r\n")
        resp = s.recv(256)
        s.close()
        ok = b"250" in resp
        if ok:
            log.info("[price_checker][tor] Circuito rotado (NEWNYM) ctrl_port=%d", ctrl_port)
        return ok
    except Exception as exc:
        log.debug("[price_checker][tor] No se pudo rotar circuito ctrl_port=%d: %s", ctrl_port, exc)
        return False


async def _scrape_amazon_cffi(url_norm: str, _retry: bool = True) -> PriceResult | None:
    """Usa curl_cffi con Chrome TLS + proxy Tor del país del mercado.

    Cada mercado Amazon tiene su propia instancia Tor con ExitNodes forzado al país
    correspondiente, evitando el bloqueo por geolocalización de Amazon.
    """
    try:
        from curl_cffi.requests import AsyncSession
        from bs4 import BeautifulSoup

        version = _cffi_version_for_url(url_norm)
        lang = _lang_for_url(url_norm)

        _tor_proxy = _tor_proxy_for_url(url_norm)
        _proxy_kwargs = {"proxies": {"https": _tor_proxy, "http": _tor_proxy}} if _tor_proxy else {}
        if _tor_proxy:
            log.debug("[price_checker][amazon][cffi] Proxy Tor %s para %s", _tor_proxy, url_norm)

        jitter = random.uniform(0.2, 0.8)
        await asyncio.sleep(jitter)

        _max_attempts = 4
        html = ""
        for _attempt in range(_max_attempts):
            async with AsyncSession(impersonate=version, **_proxy_kwargs) as s:
                r = await s.get(url_norm, timeout=30, headers={
                    "Accept-Language": lang,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                    "Accept-Encoding": "gzip, deflate, br",
                    "Upgrade-Insecure-Requests": "1",
                    "Sec-Fetch-Dest": "document",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Site": "none",
                    "Sec-Fetch-User": "?1",
                })

            # 202 = Amazon WAF challenge (bloqueo de IP Tor) — rotar circuito y reintentar
            if r.status_code == 202 and _tor_proxy:
                log.warning("[price_checker][amazon][cffi] WAF 202 intento=%d/%d %s — rotando circuito Tor",
                            _attempt + 1, _max_attempts, url_norm)
                ctrl = _tor_ctrl_port_for_url(url_norm)
                if ctrl:
                    _rotate_tor_circuit(ctrl)
                await asyncio.sleep(random.uniform(1.0, 2.0))
                version = _cffi_version_for_url(url_norm)  # también rotar versión Chrome
                continue

            if r.status_code == 404:
                log.debug("[price_checker][amazon][cffi] HTTP 404 — no existe en este mercado: %s", url_norm)
                return PriceResult(price=0.0, available=True, raw_text="NOT_FOUND")
            if r.status_code != 200:
                log.debug("[price_checker][amazon][cffi] HTTP %s version=%s url=%s", r.status_code, version, url_norm)
                return None

            html = r.text
            _html_lc = html[:2000].lower()

            # Detectar página challenge de 5kb (Amazon sirve página vacía que requiere JS)
            _waf_page = len(html) < 8000 and "a-no-js" in _html_lc and not any(
                sel in html for sel in ["a-offscreen", "priceblock", "buybox"]
            )
            if _waf_page and _tor_proxy and _attempt < _max_attempts - 1:
                log.warning("[price_checker][amazon][cffi] Página WAF/JS vacía intento=%d/%d %s — rotando",
                            _attempt + 1, _max_attempts, url_norm)
                ctrl = _tor_ctrl_port_for_url(url_norm)
                if ctrl:
                    _rotate_tor_circuit(ctrl)
                await asyncio.sleep(random.uniform(3.0, 6.0))
                version = _cffi_version_for_url(url_norm)
                continue

            break  # respuesta válida, salir del loop

        if not html:
            return None

        # Detectar páginas "producto no existe" (404 disfrazado) — NOT_FOUND rápido
        _html_lc = html[:4000].lower()
        _is_not_found = (
            ("server is busy" in _html_lc and len(html) < 6000) or
            any(ph in _html_lc for ph in _AMAZON_NOT_FOUND_PHRASES)
        )
        if _is_not_found:
            log.debug("[price_checker][amazon][cffi] NOT_FOUND page — %s", url_norm)
            return PriceResult(price=0.0, available=True, raw_text="NOT_FOUND")

        # Detectar CAPTCHA/bloqueo en el HTML recibido
        _captcha_detected = (
            "captcha" in _html_lc or "robot" in _html_lc or "sorry" in _html_lc or
            "seguir comprando" in _html_lc or "continue shopping" in _html_lc or
            "continuer vos achats" in _html_lc or "weiter shoppen" in _html_lc or
            "continua gli acquisti" in _html_lc or
            "doorgaan met winkelen" in _html_lc or        # NL bot-check
            "cookies en advertentiekeuzes" in _html_lc or  # NL cookie wall
            "fortsätt handla" in _html_lc or               # SE
            "kontynuuj zakupy" in _html_lc or              # PL
            "alışverişe devam" in _html_lc or              # TR
            ("<title>amazon" in _html_lc and len(html) < 5000)
        )
        if _captcha_detected:
            log.warning("[price_checker][amazon][cffi] CAPTCHA con version=%s — %s",
                        version, "reintentando" if _retry else "sin más reintentos")
            if _retry:
                ctrl = _tor_ctrl_port_for_url(url_norm)
                if ctrl:
                    _rotate_tor_circuit(ctrl)
                await asyncio.sleep(random.uniform(0.5, 1.5))
                return await _scrape_amazon_cffi(url_norm, _retry=False)
            return None

        soup = BeautifulSoup(html, "html.parser")

        # Amazon España no rellena span.a-offscreen en el precio real (.priceToPay).
        # Primero intentar .priceToPay / .apex-pricetopay-value (precio real sin recomendado).
        price = 0.0
        for sel in [
            ".priceToPay span.a-offscreen",
            ".apex-pricetopay-value span.a-offscreen",
            "#corePriceDisplay_desktop_feature_div .priceToPay span.a-offscreen",
            "#apex_offerDisplay_desktop .priceToPay span.a-offscreen",
            # UK/otros mercados sin .priceToPay
            "#apex_offerDisplay_desktop span.a-offscreen",
            "#buybox span.a-offscreen",
            "#corePrice_feature_div span.a-offscreen",
            "#priceblock_ourprice",
            "#priceblock_dealprice",
        ]:
            for el in soup.select(sel)[:3]:
                v = parse_price_text(el.get_text())
                if v > 0:
                    price = v
                    break
            if price > 0:
                break
        # Fallback: reconstruir desde a-price-whole + a-price-fraction dentro de .priceToPay
        if price == 0.0:
            whole_el = soup.select_one(".priceToPay span.a-price-whole, .apex-pricetopay-value span.a-price-whole")
            frac_el = soup.select_one(".priceToPay span.a-price-fraction, .apex-pricetopay-value span.a-price-fraction")
            if whole_el:
                whole_digits = re.sub(r"\D", "", whole_el.get_text())
                frac_digits = re.sub(r"\D", "", frac_el.get_text())[:2] if frac_el else "00"
                if whole_digits:
                    price = parse_price_text(f"{whole_digits}.{frac_digits or '00'}")

        # BSR: recopilar TODAS las clasificaciones (DOM + regex HTML) y quedarse con
        # la categoría RAÍZ. Coger la primera (subcategoría) sobreestimaba ventas.
        bsr: int | None = None
        bsr_cat: str | None = None
        _bsr_entries: list[tuple[int, str]] = []
        for li in soup.select(
            "#detailBulletsWrapper_feature_div li, #detailBullets_feature_div li, "
            "#productDetails_detailBullets_sections1 tr, #SalesRank, .a-list-item"
        ):
            txt = li.get_text(" ", strip=True)
            if re.search(r"N[º.°]\s*[\d]|#\s*[\d]|Best Sellers|Clasificaci|más vendido|bestseller", txt, re.IGNORECASE):
                # Una misma celda puede contener varias líneas "Nº X en Cat"
                for parte in re.split(r"#|\n", txt):
                    bnum = _parse_bsr_number(parte)
                    cat = _parse_bsr_categoria(parte)
                    if bnum and cat:
                        _bsr_entries.append((bnum, cat))
        # Regex sobre HTML crudo (ES "nº X en", EN "#X in") — siempre, para sumar cobertura
        for raw_num, raw_cat in re.findall(
            r'(?:n[º°.]+|#)\s*([\d.,\s]+)\s+(?:en|in)\s+([A-Za-záéíóúüñÁÉÍÓÚÜÑ ,&y]+?)[\s<(]',
            html, re.IGNORECASE
        ):
            try:
                bnum = int(raw_num.replace(".", "").replace(",", "").replace("\xa0", "").replace(" ", "").strip())
                if bnum > 0:
                    _bsr_entries.append((bnum, raw_cat.strip()[:200]))
            except (ValueError, TypeError):
                pass
        if _bsr_entries:
            bsr, bsr_cat = _pick_root_bsr(_bsr_entries)

        # Badge compras ("X+ comprado el mes pasado") — la señal MÁS fiable (dato
        # real de Amazon). Solo lo teníamos en el 0,4% de productos, así que aquí
        # se amplían selectores + fallback regex sobre HTML crudo.
        badge: int | None = None
        for el in soup.select(
            "#social-proofing-faceout-title-tk_bought, [id*='bought'], "
            ".social-proofing-faceout-title, [data-csa-c-content-id*='bought']"
        ):
            txt = el.get_text(strip=True)
            if re.search(r"comprado|bought", txt, re.IGNORECASE):
                for key, val in _BADGE_BUCKETS.items():
                    if key.lower() in txt.lower():
                        badge = val
                        break
                if not badge:
                    m = re.search(r"([\d]+[kK]?)\+", txt)
                    if m:
                        raw = m.group(1).lower()
                        badge = int(raw[:-1]) * 1000 if raw.endswith("k") else int(raw)
                if badge:
                    break
        # Fallback: regex sobre HTML crudo (cubre "1K+ comprado/comprados/bought")
        if not badge:
            mb = re.search(r"([\d]+)\s*([kKmM])?\+?\s*(?:comprad[oa]s?|bought)", html, re.IGNORECASE)
            if mb:
                n = int(mb.group(1))
                suf = (mb.group(2) or "").lower()
                badge = n * 1000 if suf == "k" else (n * 1000000 if suf == "m" else n)

        # Reseñas
        reseñas: int | None = None
        for el in soup.select("#acrCustomerReviewText, [data-hook='total-review-count']"):
            m = re.search(r"([\d][\d.,\s]*)", el.get_text(strip=True))
            if m:
                try:
                    reseñas = int(m.group(1).replace(".", "").replace(",", "").replace(" ", ""))
                    break
                except (ValueError, TypeError):
                    pass

        # Variaciones: el BSR se asigna al ASIN PADRE y agrega las ventas de todas
        # las variaciones (talla/color). Contamos los ASIN hijo embebidos en el JSON
        # del listado para luego repartir la estimación y no sobreestimar por variante.
        num_variaciones: int | None = None
        try:
            mdv = re.search(r'"dimensionValuesDisplayData"\s*:\s*\{(.*?)\}', html, re.DOTALL)
            if mdv:
                n = len(re.findall(r'"[A-Z0-9]{10}"\s*:', mdv.group(1)))
                if n > 1:
                    num_variaciones = n
            if num_variaciones is None:
                mav = re.search(r'"asinVariationValues"\s*:\s*\{(.*?)\}\s*,\s*"', html, re.DOTALL)
                if mav:
                    n = len(re.findall(r'"[A-Z0-9]{10}"\s*:', mav.group(1)))
                    if n > 1:
                        num_variaciones = n
        except Exception:
            pass

        # Nombre
        nombre = ""
        for sel in ["#productTitle", "#title span", "h1.a-size-large"]:
            el = soup.select_one(sel)
            if el:
                nombre = el.get_text(strip=True)
                break

        # Imagen
        imagen = ""
        for sel in ["#landingImage", "#imgBlkFront", "#main-image"]:
            el = soup.select_one(sel)
            if el:
                imagen = el.get("data-old-hires") or el.get("src") or ""
                if imagen.startswith("http"):
                    break
                else:
                    imagen = ""

        # Vendedor
        seller = ""
        for sel in ["#sellerProfileTriggerId", "#tabular-buybox .tabular-buybox-text a", "#merchant-info a"]:
            el = soup.select_one(sel)
            if el:
                seller = el.get_text(strip=True)
                break

        is_bs = bool(re.search(r"[Ee]l\s+n[.º°]+\s*1\s+más vendido|#1\s+best\s+seller", html, re.IGNORECASE))

        _via = f"Tor+cffi({_tor_proxy.split(':')[-1]})" if _tor_proxy else "cffi"
        log.info("[price_checker][amazon][cffi] [%s] precio=%.2f bsr=%s cat='%s' badge=%s reseñas=%s",
                 _via, price, bsr, bsr_cat, badge, reseñas)
        return PriceResult(
            price=price,
            available=True,
            raw_text="curl_cffi",
            seller=seller,
            bsr=bsr,
            bsr_categoria=bsr_cat,
            badge_compras=badge,
            num_reseñas=reseñas,
            is_best_seller=is_bs,
            nombre=nombre,
            imagen=imagen,
            num_variaciones=num_variaciones,
        )
    except ImportError:
        log.debug("[price_checker][amazon][cffi] curl_cffi no disponible")
        return None
    except Exception as exc:
        log.debug("[price_checker][amazon][cffi] excepción: %s", exc)
        return None


async def scrape_price_amazon(url: str) -> PriceResult:
    url_norm = normalize_amazon_url(url) or url
    return await _scrape_price_amazon_impl(url, url_norm)


async def _scrape_price_amazon_impl(url: str, url_norm: str) -> PriceResult:
    async with _get_amazon_sem():
        return await _scrape_price_amazon_impl_inner(url, url_norm)


async def _scrape_price_amazon_impl_inner(url: str, url_norm: str) -> PriceResult:
    log.info("[price_checker][amazon] Iniciando scrape → url_orig='%s'  url_norm='%s'", url, url_norm)
    _ks("comparador", "[Verificador] Scrapeando precio Amazon",
        url_orig=url, url_norm=url_norm)

    # [SCRAPLING TEST] Intentar primero con Scrapling StealthyFetcher (más rápido que Playwright)
    try:
        from app.scrapling_fase0_amazon import intentar_scrapling_amazon
        scrapling_first = await intentar_scrapling_amazon(url_norm)
        if scrapling_first is not None:
            if scrapling_first.raw_text in ("scrapling_no_price", "scrapling_unavailable"):
                # HTML completo descargado pero sin precio, o producto no disponible.
                # Playwright no añadiría información — devolver directamente.
                log.info("[price_checker][amazon] Scrapling resultado final (sin Playwright): raw_text=%s url=%s",
                         scrapling_first.raw_text, url_norm)
                return scrapling_first
            log.info("[price_checker][amazon] Precio vía Scrapling: %.2f€ bsr=%s",
                     scrapling_first.price, scrapling_first.bsr)
            _ks("comparador", f"[Verificador] Amazon precio vía Scrapling: {scrapling_first.price:.2f}€",
                url_norm=url_norm, precio=scrapling_first.price)
            return scrapling_first
        log.info("[price_checker][amazon] Scrapling no obtuvo precio — usando Playwright como fallback")
    except Exception as _scr_exc:
        log.warning("[price_checker][amazon] Scrapling error: %s — usando Playwright", _scr_exc)

    # [curl_cffi COMENTADO — reemplazado por Scrapling arriba]
    # cffi_first = await _scrape_amazon_cffi(url_norm)
    # if cffi_first is None:
    #     log.info("[price_checker][amazon] curl_cffi devolvió None (CAPTCHA sin resolver) — usando Playwright")
    # elif cffi_first.raw_text == "NOT_FOUND":
    #     log.info("[price_checker][amazon] HTTP 404 — producto no existe en este mercado: %s", url_norm)
    #     return PriceResult(price=0.0, available=True, raw_text="")
    # elif cffi_first.price > 0 or cffi_first.bsr:
    #     log.info("[price_checker][amazon] Precio vía curl_cffi (primera pasada): %.2f€ bsr=%s",
    #              cffi_first.price, cffi_first.bsr)
    #     _ks("comparador", f"[Verificador] Amazon precio vía curl_cffi: {cffi_first.price:.2f}€",
    #         url_norm=url_norm, precio=cffi_first.price)
    #     return cffi_first
    # else:
    #     log.info("[price_checker][amazon] curl_cffi obtuvo página pero sin precio/BSR (price=%.2f bsr=%s) — usando Playwright",
    #              cffi_first.price, cffi_first.bsr)
    # log.info("[price_checker][amazon] curl_cffi no obtuvo precio — usando Playwright como fallback")

    # Nota: Amazon España NO rellena span.a-offscreen en el precio real (.priceToPay);
    # solo lo rellena en .a-text-price (precio recomendado/tachado).
    # El precio real hay que extraerlo via a-price-whole + a-price-fraction (ver fallback más abajo).
    # Estos selectores son para layouts donde sí hay a-offscreen útil (otros mercados/layouts).
    selectors = [
        ".priceToPay span.a-offscreen",
        ".apex-pricetopay-value span.a-offscreen",
        "#corePriceDisplay_desktop_feature_div .priceToPay span.a-offscreen",
        "#apex_offerDisplay_desktop .priceToPay span.a-offscreen",
        "#corePrice_feature_div .priceToPay span.a-offscreen",
        "#twister-plus-hero-quick-promotions .priceToPay span.a-offscreen",
        "#price_feature_div .priceToPay span.a-offscreen",
        # UK/otros mercados sin .priceToPay — usan #apex_offerDisplay_desktop directamente
        "#apex_offerDisplay_desktop span.a-offscreen",
        # [SCRAPLING TEST] "#buybox span.a-offscreen" excluido — demasiado genérico,
        # recoge RRP y precios de otros sellers además del precio real
        # "#buybox span.a-offscreen",
        "#corePrice_feature_div span.a-offscreen",
        # Legacy
        "#priceblock_ourprice",
        "#priceblock_dealprice",
    ]

    _market_langs_js = {
        "amazon.de": "['de-DE','de','en']",
        "amazon.fr": "['fr-FR','fr','en']",
        "amazon.it": "['it-IT','it','en']",
        "amazon.co.uk": "['en-GB','en']",
    }
    _js_lang = next((v for k, v in _market_langs_js.items() if k in url_norm), "['es-ES','es','en']")

    _STEALTH_JS = f"""
() => {{
    Object.defineProperty(navigator, 'webdriver', {{get: () => undefined}});
    Object.defineProperty(navigator, 'plugins', {{get: () => [1,2,3,4,5]}});
    Object.defineProperty(navigator, 'languages', {{get: () => {_js_lang}}});
    Object.defineProperty(navigator, 'platform', {{get: () => 'Win32'}});
    Object.defineProperty(navigator, 'hardwareConcurrency', {{get: () => 8}});
    Object.defineProperty(navigator, 'deviceMemory', {{get: () => 8}});
    Object.defineProperty(screen, 'width', {{get: () => 1920}});
    Object.defineProperty(screen, 'height', {{get: () => 1080}});
    Object.defineProperty(screen, 'colorDepth', {{get: () => 24}});
    const origQuery = window.navigator.permissions.query;
    window.navigator.permissions.query = (p) => p.name === 'notifications'
        ? Promise.resolve({{state: Notification.permission}})
        : origQuery(p);
    window.chrome = {{runtime: {{}}}};
}}
"""

    browser = await get_shared_browser()
    _pw_locale_map = {
        "amazon.de": "de-DE", "amazon.fr": "fr-FR",
        "amazon.it": "it-IT", "amazon.co.uk": "en-GB",
    }
    _pw_locale = next((v for k, v in _pw_locale_map.items() if k in url_norm), "es-ES")
    _pw_lang = _lang_for_url(url_norm)
    _pw_ua = random.choice(_PW_USER_AGENTS)
    context = await browser.new_context(
        user_agent=_pw_ua,
        locale=_pw_locale,
        viewport={"width": 1920, "height": 1080},
        extra_http_headers={
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": _pw_lang,
            "Accept-Encoding": "gzip, deflate, br",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1",
        },
    )
    await context.add_init_script(_STEALTH_JS)
    try:
        from playwright_stealth import Stealth as _Stealth
        _stealth_instance = _Stealth()
    except ImportError:
        _stealth_instance = None

    page = await context.new_page()
    if _stealth_instance:
        await _stealth_instance.apply_stealth_async(page)


    try:
        resp = await page.goto(url_norm, timeout=40000, wait_until="domcontentloaded")
        # Esperar al contenedor de precio o a una señal de bloqueo/cookie wall
        try:
            await page.wait_for_selector(
                ".priceToPay, #corePriceDisplay_desktop_feature_div, #apex_offerDisplay_desktop, "
                "span.a-price-whole, #availability, #addToCart_feature_div, #buybox",
                timeout=15000,
            )
        except Exception:
            # Segunda oportunidad: esperar un poco más a que el JS termine
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass

        # ── Dismiss automático de cookie walls de Amazon EU ─────────────────────
        # Amazon DE/FR/IT/BE/SE/PL/TR muestran un overlay de consentimiento que
        # tapa el precio y hay que cerrar antes de poder extraerlo.
        await _dismiss_amazon_cookie_wall(page)
        # Tras el dismiss, esperar a que el precio o la disponibilidad aparezcan
        try:
            await page.wait_for_selector(
                ".priceToPay, #corePriceDisplay_desktop_feature_div, "
                "span.a-price-whole, #availability, #addToCart_feature_div",
                timeout=6000,
            )
        except Exception:
            pass

        status = resp.status if resp else "?"
        final_url = page.url
        page_title = ""
        try:
            page_title = await page.title()
        except Exception:
            pass
        log.info(
            "[price_checker][amazon] Página cargada: status=%s url_final='%s' título='%s'",
            status, final_url, page_title,
        )
        _ks(
            "comparador",
            f"[Verificador] Amazon página cargada: {page_title[:60]!r}",
            url_norm=url_norm,
            url_final=final_url,
            http_status=status,
            page_title=page_title[:120],
        )

        if str(status) in ("403", "429", "503"):
            log.warning("[price_checker][amazon] HTTP %s — posible bloqueo. url_final='%s'", status, final_url)
            _ks("comparador", f"[Verificador] Amazon bloqueó la petición: HTTP {status}",
                level="WARN", url_norm=url_norm, http_status=status, url_final=final_url)

        # Detectar páginas "producto no existe" o "Server Busy" — fast-return sin precio
        _title_lc = (page_title or "").lower()
        _not_found_by_title = (
            page_title == "Server Busy" or
            "server is busy" in _title_lc or
            any(ph in _title_lc for ph in _AMAZON_NOT_FOUND_PHRASES)
        )
        if not _not_found_by_title:
            # Comprobar también en el body (algunos layouts ponen el texto fuera del título)
            try:
                _body_nf = (await page.inner_text("body") or "")[:800].lower()
                _not_found_by_title = any(ph in _body_nf for ph in _AMAZON_NOT_FOUND_PHRASES)
            except Exception:
                pass
        if _not_found_by_title:
            log.info("[price_checker][amazon] NOT_FOUND page (no existe en este mercado): %s", url_norm)
            return PriceResult(price=0.0, available=True, raw_text="")

        # ── Detectar CAPTCHA/bloqueo bot ──────────────────────────
        _BLOCKED_TITLES = {
            "Amazon.es", "Amazon.de", "Amazon.fr", "Amazon.it",
            "Amazon.co.uk", "Amazon.com", "Amazon.nl", "Amazon.se",
            "Amazon.com.be", "Amazon.com.tr", "Amazon.pl",
        }
        _BLOCK_PHRASES = [
            "seguir comprando",             # ES
            "continue shopping",            # EN
            "continuer vos achats",         # FR
            "weiter shoppen",               # DE
            "continua con gli acquisti",    # IT bot-check
            "doorgaan met winkelen",        # NL bot-check
            "cookies en advertentiekeuzes", # NL cookie wall
            "fortsätt handla",              # SE bot-check
            "alışverişe devam",             # TR
            "kontynuuj zakupy",             # PL
            "sorry", "robot", "captcha",
        ]
        if page_title in _BLOCKED_TITLES or \
           any(p in (page_title or "").lower() for p in _BLOCK_PHRASES):
            # Si el precio ya está en el DOM la página cargó bien (solo hay un banner de cookies)
            _price_present = await page.locator(".priceToPay span.a-price-whole").count() > 0
            if not _price_present:
                body_check = ""
                try:
                    body_check = (await page.inner_text("body") or "")[:400]
                except Exception:
                    pass
                _bc = body_check.lower()
                if any(p in _bc for p in _BLOCK_PHRASES):
                    log.warning("[price_checker][amazon] CAPTCHA/bloqueo detectado — usando curl_cffi. url='%s'",
                                url_norm)
                    _ks("comparador", "[Verificador] Amazon: CAPTCHA detectado, intentando curl_cffi",
                        level="WARN", url_norm=url_norm)
                    cffi_result = await _scrape_amazon_cffi(url_norm)
                    if cffi_result:
                        return cffi_result
                    return PriceResult(price=0.0, available=True, raw_text="CAPTCHA")

        # ── Detectar "No disponible" ANTES de buscar precios ──────
        unavailable, unavail_reason = await _amazon_is_unavailable(page)
        if unavailable:
            log.warning(
                "[price_checker][amazon] Producto NO disponible. razón='%s' url='%s'",
                unavail_reason, url_norm,
            )
            _ks(
                "comparador",
                "[Verificador] Amazon: producto NO DISPONIBLE",
                level="WARN",
                url_norm=url_norm,
                url_final=final_url,
                page_title=page_title[:120],
                razon_no_disponible=unavail_reason,
            )
            return PriceResult(price=0.0, available=False, raw_text="No disponible",
                               bsr=None, bsr_categoria=None, badge_compras=None, num_reseñas=None)

        # ── Extraer vendedor del Buy Box ────────────────────────────
        seller = await _extract_amazon_seller(page)

        # ── Extraer BSR, badge de compras, reseñas y bestseller ──
        bsr: int | None = None
        bsr_cat: str | None = None
        badge: int | None = None
        reseñas: int | None = None
        is_bs: bool = False
        bsr, bsr_cat = await _extract_bsr(page)
        badge = await _extract_badge_compras(page)
        reseñas = await _extract_num_reseñas(page)
        is_bs = await _extract_is_bestseller(page)
        nombre_prod = await _extract_nombre_amazon(page)
        imagen_prod = await _extract_imagen_amazon(page)
        dims_prod = await _extract_peso_amazon(page)
        log.debug(
            "[price_checker][amazon] BSR=%s cat='%s' badge=%s reseñas=%s is_best_seller=%s nombre='%s' dims=%s",
            bsr, bsr_cat, badge, reseñas, is_bs, nombre_prod[:60] if nombre_prod else "", dims_prod,
        )

        txt = await _get_first_text(page, selectors, _debug_label="amazon")
        v = parse_price_text(txt)
        if v > 0:
            log.info("[price_checker][amazon] Precio encontrado: %.2f€  raw='%s'", v, (txt or "")[:60])
            _ks("comparador", f"[Verificador] Amazon precio OK: {v:.2f}€",
                url_norm=url_norm, precio=v, raw_text=(txt or "")[:60])
            return PriceResult(price=v, available=True, raw_text=txt or "", seller=seller,
                               bsr=bsr, bsr_categoria=bsr_cat, badge_compras=badge, num_reseñas=reseñas, is_best_seller=is_bs,
                               nombre=nombre_prod, imagen=imagen_prod, peso_g=dims_prod["peso_g"], largo_cm=dims_prod["largo_cm"], ancho_cm=dims_prod["ancho_cm"], alto_cm=dims_prod["alto_cm"])

        log.info("[price_checker][amazon] Selectores principales sin precio — probando whole/fraction")

        # Fallback: Amazon España (libros) usa a-price-whole + a-price-fraction dentro de .priceToPay
        # y NO rellena span.a-offscreen en el precio real. Hay que reconstruir el precio manualmente.
        # UK usa span.a-price-whole directamente en #apex_offerDisplay_desktop (sin .priceToPay wrapper).
        try:
            whole_loc = page.locator(
                ".priceToPay span.a-price-whole, .apex-pricetopay-value span.a-price-whole, "
                "#apex_offerDisplay_desktop span.a-price-whole, #buybox span.a-price-whole"
            ).first
            if await whole_loc.count() > 0:
                whole_txt = (await whole_loc.inner_text(timeout=4000)).strip()
                frac_loc = page.locator(
                    ".priceToPay span.a-price-fraction, .apex-pricetopay-value span.a-price-fraction, "
                    "#apex_offerDisplay_desktop span.a-price-fraction, #buybox span.a-price-fraction"
                ).first
                frac_txt = ""
                if await frac_loc.count() > 0:
                    frac_txt = (await frac_loc.inner_text(timeout=4000)).strip()
                log.debug("[price_checker][amazon] whole='%s' fraction='%s'", whole_txt, frac_txt)

                whole_digits = re.sub(r"\D", "", whole_txt)
                frac_digits = re.sub(r"\D", "", frac_txt)[:2] if frac_txt else ""
                if whole_digits:
                    combined = f"{whole_digits}.{(frac_digits or '00')}"
                    vv = parse_price_text(combined)
                    if vv > 0:
                        log.info("[price_checker][amazon] Precio vía whole/fraction: %.2f€", vv)
                        _ks("comparador", f"[Verificador] Amazon precio vía whole/fraction: {vv:.2f}€",
                            url_norm=url_norm, precio=vv)
                        return PriceResult(price=vv, available=True, raw_text=f"{whole_txt},{frac_txt}", seller=seller,
                                           bsr=bsr, bsr_categoria=bsr_cat, badge_compras=badge, num_reseñas=reseñas, is_best_seller=is_bs,
                                           nombre=nombre_prod, imagen=imagen_prod, peso_g=dims_prod["peso_g"], largo_cm=dims_prod["largo_cm"], ancho_cm=dims_prod["ancho_cm"], alto_cm=dims_prod["alto_cm"])
            else:
                log.debug("[price_checker][amazon] span.a-price-whole → 0 elementos")
        except Exception as exc:
            log.debug("[price_checker][amazon] Fallback whole/fraction excepción: %s", exc)

        # Fallback: recoger a-offscreen dentro de .priceToPay (precio real, nunca recomendado)
        try:
            buybox_selectors = [
                ".priceToPay span.a-offscreen",
                ".apex-pricetopay-value span.a-offscreen",
                "#corePriceDisplay_desktop_feature_div .priceToPay span.a-offscreen",
                "#apex_offerDisplay_desktop .priceToPay span.a-offscreen",
                # UK/otros mercados sin .priceToPay
                "#apex_offerDisplay_desktop span.a-offscreen",
                "#buybox span.a-offscreen",
                "#corePrice_feature_div span.a-offscreen",
            ]
            texts = []
            for bb_sel in buybox_selectors:
                t = await page.locator(bb_sel).all_inner_texts()
                texts.extend(t)
                if texts:
                    break
            log.debug("[price_checker][amazon] span.a-offscreen (no-recomendado) total=%d  primeros=%s", len(texts), texts[:5])
            vals = [parse_price_text(t) for t in texts]
            vals = [x for x in vals if x > 0]
            if vals:
                precio_min = min(vals)
                log.info("[price_checker][amazon] Precio vía a-offscreen mínimo: %.2f€", precio_min)
                _ks("comparador", f"[Verificador] Amazon precio vía a-offscreen: {precio_min:.2f}€",
                    url_norm=url_norm, precio=precio_min)
                return PriceResult(price=precio_min, available=True, raw_text=str(texts[:3]), seller=seller,
                                   bsr=bsr, bsr_categoria=bsr_cat, badge_compras=badge, num_reseñas=reseñas, is_best_seller=is_bs,
                                   nombre=nombre_prod, imagen=imagen_prod, peso_g=dims_prod["peso_g"], largo_cm=dims_prod["largo_cm"], ancho_cm=dims_prod["ancho_cm"], alto_cm=dims_prod["alto_cm"])
            log.info("[price_checker][amazon] span.a-offscreen encontrados: %d pero ninguno parseable como precio", len(texts))
        except Exception as exc:
            log.debug("[price_checker][amazon] Fallback a-offscreen excepción: %s", exc)

        # Fallback: regex sobre el HTML crudo (captura precios "1.395,00 €" aunque no estén en selectores)
        # Útil cuando el buy box muestra restricción de entrega y no renderiza los spans habituales
        try:
            html_content = await page.content()
            # Buscar patrones de precio europeo: 1.395,00 € | 1395,99€ | 1 395,00€
            price_matches = re.findall(
                r'["\'>]\s*(\d[\d\.\s]{0,8}[\.,]\d{2})\s*(?:€|£|EUR|GBP|&euro;|&pound;)',
                html_content,
            )
            # También capturar formato UK: £13.99 o €13.99 al inicio
            price_matches += re.findall(
                r'(?:€|£)\s*(\d{1,4}(?:[.,]\d{2})?)',
                html_content,
            )
            log.debug("[price_checker][amazon] Fallback regex HTML — matches brutos: %s", price_matches[:10])
            regex_vals = [parse_price_text(m) for m in price_matches]
            regex_vals = [x for x in regex_vals if x > 0]
            if regex_vals:
                # Tomar el precio más frecuente (el producto real) en lugar del mínimo
                from collections import Counter
                precio_regex = Counter(regex_vals).most_common(1)[0][0]
                log.info("[price_checker][amazon] Precio vía regex HTML: %.2f€", precio_regex)
                _ks("comparador", f"[Verificador] Amazon precio vía regex HTML: {precio_regex:.2f}€",
                    url_norm=url_norm, precio=precio_regex)
                return PriceResult(price=precio_regex, available=True, raw_text=f"regex:{price_matches[:3]}", seller=seller,
                                   bsr=bsr, bsr_categoria=bsr_cat, badge_compras=badge, num_reseñas=reseñas, is_best_seller=is_bs,
                                   nombre=nombre_prod, imagen=imagen_prod, peso_g=dims_prod["peso_g"], largo_cm=dims_prod["largo_cm"], ancho_cm=dims_prod["ancho_cm"], alto_cm=dims_prod["alto_cm"])
            log.info("[price_checker][amazon] Fallback regex HTML sin precios válidos")
        except Exception as exc:
            log.debug("[price_checker][amazon] Fallback regex HTML excepción: %s", exc)

        # ── Diagnóstico final ──────────────────────────────────────
        # Capturar un fragmento del body para diagnosticar qué vio el scraper
        body_snippet = ""
        try:
            body_snippet = (await page.inner_text("body") or "")[:600].replace("\n", " ")
        except Exception:
            pass

        log.warning(
            "[price_checker][amazon] No se pudo extraer precio. "
            "url_norm='%s' status=%s titulo='%s' body_snippet='%s'",
            url_norm, status, page_title, body_snippet,
        )
        _ks(
            "comparador",
            "[Verificador] No se pudo extraer precio de Amazon",
            level="WARN",
            url_orig=url,
            url_norm=url_norm,
            url_final=final_url,
            http_status=status,
            page_title=page_title[:120],
            body_snippet=body_snippet[:400],
        )
        # [curl_cffi COMENTADO — reemplazado por Scrapling como fallback final]
        # cffi_result = await _scrape_amazon_cffi(url_norm)
        # if cffi_result and cffi_result.raw_text == "NOT_FOUND":
        #     log.info("[price_checker][amazon] HTTP 404 vía cffi fallback — producto no existe: %s", url_norm)
        #     return PriceResult(price=0.0, available=True, raw_text="")
        # if cffi_result and cffi_result.price > 0:
        #     log.info("[price_checker][amazon] Precio vía curl_cffi fallback: %.2f€", cffi_result.price)
        #     _ks("comparador", f"[Verificador] Amazon precio vía curl_cffi: {cffi_result.price:.2f}€",
        #         url_norm=url_norm, precio=cffi_result.price)
        #     if cffi_result.bsr is None and bsr:
        #         cffi_result = PriceResult(
        #             price=cffi_result.price, available=cffi_result.available,
        #             raw_text=cffi_result.raw_text, seller=cffi_result.seller or seller,
        #             bsr=bsr, bsr_categoria=bsr_cat,
        #             badge_compras=cffi_result.badge_compras or badge,
        #             num_reseñas=cffi_result.num_reseñas or reseñas,
        #             is_best_seller=cffi_result.is_best_seller or is_bs,
        #             nombre=cffi_result.nombre or nombre_prod,
        #             imagen=cffi_result.imagen or imagen_prod,
        #             peso_g=cffi_result.peso_g or dims_prod["peso_g"],
        #             largo_cm=cffi_result.largo_cm or dims_prod["largo_cm"],
        #             ancho_cm=cffi_result.ancho_cm or dims_prod["ancho_cm"],
        #             alto_cm=cffi_result.alto_cm or dims_prod["alto_cm"],
        #         )
        #     return cffi_result

        return PriceResult(price=0.0, available=True, raw_text="",
                           bsr=bsr, bsr_categoria=bsr_cat, badge_compras=badge, num_reseñas=reseñas, is_best_seller=is_bs,
                           nombre=nombre_prod, imagen=imagen_prod, peso_g=dims_prod["peso_g"], largo_cm=dims_prod["largo_cm"], ancho_cm=dims_prod["ancho_cm"], alto_cm=dims_prod["alto_cm"])
    except Exception as exc:
        log.exception("[price_checker][amazon] Excepción inesperada scrapeando %s", url_norm)
        _ks("comparador", "[Verificador] Excepción scrapeando Amazon",
            level="ERROR", url_norm=url_norm, url_orig=url, error=str(exc))
        cffi_result = await _scrape_amazon_cffi(url_norm)
        if cffi_result and cffi_result.raw_text != "NOT_FOUND":
            return cffi_result
        return PriceResult(price=0.0, available=True, raw_text="")
    finally:
        await context.close()
