import asyncio
import random
import re
import re as _re
from urllib.parse import quote_plus
from playwright.async_api import async_playwright
import os
import sys
from difflib import SequenceMatcher

from app.ean_utils import normalizar_ean, motivo_descarte
import logging
import uuid
import signal
from datetime import datetime
from app.amazon_url_utils import extract_asin, normalize_amazon_url
from app.local_job_control import stop_requested_from_env

# Configurar logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Identificador único para este scraper
SCRAPER_ID = str(uuid.uuid4())
logger.info(f"🆔 Scraper ID: {SCRAPER_ID}")
STOP_REQUESTED = False

# Mantener referencias a tasks de price-check para evitar que el GC los cancele
_price_check_tasks: set = set()


def _mark_stop_requested(*_: object) -> None:
    global STOP_REQUESTED
    STOP_REQUESTED = True


def _should_stop() -> bool:
    return STOP_REQUESTED or stop_requested_from_env()


for _sig_name in ("SIGTERM", "SIGINT", "SIGBREAK"):
    _sig = getattr(signal, _sig_name, None)
    if _sig is None:
        continue
    try:
        signal.signal(_sig, _mark_stop_requested)
    except Exception:
        pass

sys.path.append(os.path.dirname(os.path.abspath(__file__)))  # Para imports locales
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))  # Para acceder a modelo_matching

from app.database import async_session_maker
from app.models import (
    ProductoScrapeado, ComparacionAmazon, ProductoEnProceso, ComparacionEvento,
    ComparacionPriceHistory, ComparacionPriceCheck, BsrSnapshot, BsrCalibrationData,
    ComparacionFBA, ComparacionFBM,
)
from app.rentabilidad_calculator import calcular_rentabilidad, calcular_fba_fee, log_rentabilidad
from app.price_checker import scrape_price_amazon, scrape_price_provider, PriceResult
from app.amazon_url_utils import get_amazon_domain
from app.sales_estimation import estimar_ventas, actualizar_category_multiplier

# ── Anti-bot: User-Agents y Accept-Language por mercado ─────────────────────
_PW_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]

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

def _lang_for_amazon(domain: str) -> str:
    for key, lang in _MARKET_LANG.items():
        if key in domain:
            return lang
    return "es-ES,es;q=0.9,en;q=0.8"

# Mapa proveedor (dominio) → dominio Amazon preferido
_PROVEEDOR_AMAZON_DOMAIN: dict[str, str] = {
    # España
    "carrefour.es":        "www.amazon.es",
    "mediamarkt.es":       "www.amazon.es",
    "pccomponentes.com":   "www.amazon.es",
    "abacus.coop":         "www.amazon.es",
    "decathlon.es":        "www.amazon.es",
    "kontrolsat.com":      "www.amazon.es",
    "benchmark-test.es":   "www.amazon.es",
    # Portugal
    "novoatalho.pt":       "www.amazon.es",   # mercado más cercano con stock ES
    "ligatu.pt":           "www.amazon.es",
    # Bélgica
    "maxizoo.be":          "www.amazon.com.be",
    "passion132.com":      "www.amazon.com.be",
    "perfumesclub.be":     "www.amazon.com.be",
    "mediamarkt.be":       "www.amazon.com.be",
    # Suecia
    "bauhaus.se":          "www.amazon.se",
    "sportfiskeprylar.se": "www.amazon.se",
    "bokus.com":           "www.amazon.se",
    "elgiganten.se":       "www.amazon.se",
    "proshop.se":          "www.amazon.se",
    # Dinamarca / Finlandia → usar amazon.de (más cobertura nórdica)
    "proshop.dk":          "www.amazon.de",
    "proshop.fi":          "www.amazon.de",
}

def _amazon_domain_para_proveedor(url_proveedor: str | None) -> str:
    """Devuelve el dominio Amazon correcto según el proveedor del producto."""
    if not url_proveedor:
        return "www.amazon.es"
    url_lower = str(url_proveedor).lower()
    for proveedor, dominio in _PROVEEDOR_AMAZON_DOMAIN.items():
        if proveedor in url_lower:
            return dominio
    return "www.amazon.es"

# Dominios donde el EAN/ISBN no está en el listing pero sí en la ficha individual.
# passion132 queda excluido: su EAN ya se extrae del slug de la URL en el listing.
# carrefour/mediamarkt/maxizoo/novoatalho: ya tienen extracción en listing, no necesitan fetch de ficha.
# decathlon.es/kuantokusta.pt: bloquean HTTP simple (403), no se puede hacer fetch.
# ligatu.pt: no tiene EAN en ningún sitio.
_DOMINIOS_ISBN_EN_FICHA = {
    # Solo dominios donde el EAN NO esta en el listado pero SI en la ficha y la
    # ficha responde a un GET simple. Revisado el 2026-10-01 auditando las 58
    # webs una por una: antes esta lista mandaba pedir ficha a webs que no
    # publican GTIN en ninguna parte (gasto inutil) y se dejaba fuera a webs que
    # si lo tienen.
    "perfumesclub.be",     # JSON-LD gtin13 en ficha (el listado no lo trae)
    "bauhaus.se",          # GTIN solo en la ficha; el listado trae data-id interno
    "kontrolsat.com",      # gtin13 solo en ficha; el listado solo tiene sku interno
    # Añadidos tras la auditoria (EAN verificado en ficha, GET simple suficiente):
    "berrybase.de",        # productEAN del dataLayer; es UPC-12 -> normalizar_ean lo pasa a 13
    "bresser.de",          # meta[itemprop=gtin13] en ficha
    "baur.de",             # gtin13 en ficha (el listado solo da articleNumber interno)
    "alternate.de",        # gtin8 en ficha
    "beautywelt.de",       # gtin12 en ficha
    "baumarkteu.de",       # gtin real solo en ficha
    "apohealth.de",        # EAN-13 en ficha (Shopify); ojo: responde 429 si se la aprieta
    #
    # FUERA, con motivo medido (no gastar un fetch por producto):
    #   abacus.coop      -> no expone EAN/GTIN/ISBN en ninguna parte (ni listado ni ficha)
    #   bygghemma.se     -> idem: solo sku interno
    #   sportfiskeprylar.se / sportfishtackle.com -> data-ls-gtin viene vacio
    #   bokus.com        -> el ISBN YA viene en el listado (data-product-id)
    #   elgiganten.se    -> GTIN ya en el listado (indice Algolia)
    #   multishop.pt     -> EAN ya en el listado (dentro del SKU de products.json)
    #   ligatu.pt        -> EAN ya en el listado (sku de WooCommerce, 78/100)
    #   novoatalho.pt / boomstore.de / pscstore.pt / ondisc.pt / krybuy.com /
    #   passion132.com   -> EAN ya en el listado (slug de la URL)
    #   aeg.de / mediamarkt.es / mediamarkt.be / banemo.de / onbit.pt /
    #   lojashampoo.pt / oportunidade24.pt / pharma24.pt / andrees-hsw.de /
    #   carrefour.es     -> EAN ya en el listado
    #   aponeo.de        -> su "gtin" es la PZN alemana de 8 digitos, no un GTIN
    #   babyone.de       -> el numero de 13 digitos empieza por 20 (uso interno)
    #   buecher.de       -> ISBN en ficha, pero Cloudflare da 403 al GET simple
    #   bricksdirect.de  -> EAN en ficha, pero el origen bloquea nuestra IP
    #   bergfreunde.de / bike-discount.de -> el GTIN de la ficha es POR TALLA;
    #                       asignarlo al producto del listado daria match a la
    #                       variante equivocada
    #   proshop.se / notino.pt -> la ficha devuelve HTTP 403 al GET simple (probado)
    #   maxizoo.be       -> su EAN ya viene del listado; la ficha da un codigo de
    #                       11 digitos que no es un GTIN valido
    #   pccomponentes.com / pccomponentes.pt / decathlon.es / babymarkt.com /
    #   alfastore.de / ars24.com / bellaffair.de / allesfuerzuhause.de /
    #   4gsm.com / 0815.eu / boc24.de / lekia.se / pressstart.pt / probems.be
    #                    -> no publican GTIN en ningun sitio
}

async def _fetch_isbn_from_product_page(url_proveedor: str) -> str | None:
    """Descarga la ficha de producto del proveedor y extrae el ISBN/EAN via JSON-LD."""
    try:
        import httpx
        from app.price_checker import _extract_ean_from_product_html
        headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
            "Accept-Language": "ca,es;q=0.9,en;q=0.8",
        }
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
            resp = await client.get(url_proveedor, headers=headers)
            if resp.status_code == 200:
                return _extract_ean_from_product_html(resp.text)
    except Exception:
        pass
    return None

from sqlalchemy.future import select
from sqlalchemy import insert, update, delete, func
from sqlalchemy.exc import IntegrityError
from datetime import timedelta

try:
    # Logger estructurado para que el panel de Logs (Settings) pueda explicar rechazos.
    from app.ks_logs import ks_log  # type: ignore
except Exception:
    ks_log = None

# Importar la función del modelo (OBLIGATORIO)
# El prefiltrado sigue existiendo, pero si un resultado pasa el prefiltrado,
# la decisión final SIEMPRE la toma el modelo de `pruebamodelo.py`.
import importlib.util

DEMO_MODE = os.getenv("KS_DEMO_MODE", "0") == "1"

if DEMO_MODE:
    # Modo demo: no se carga el modelo semántico (pesa ~1 GB y necesita torch).
    # Se usa una comparación ligera por similitud de texto para que el backend arranque.
    from difflib import SequenceMatcher
    import types

    def _comparar_demo(producto_base: str, producto_amazon: str) -> dict:
        score = SequenceMatcher(None, (producto_base or "").lower(), (producto_amazon or "").lower()).ratio()
        return {
            "son_mismo": score >= 0.8,
            "razon": "demo: similitud de texto (SequenceMatcher)",
            "score": round(score, 4),
            "score_embedding": 0.0,
            "score_jaccard": 0.0,
            "penalizacion": 0.0,
        }

    pruebamodelo = types.SimpleNamespace(comparar_productos=_comparar_demo, actualizar_umbrales=lambda cfg: None)
    comparar_productos = _comparar_demo
    logger.info("Modo demo: comparador semántico sustituido por SequenceMatcher")
else:
    try:
        pruebamodelo_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "modelo_matching", "pruebamodelo.py"
        )
        spec = importlib.util.spec_from_file_location("pruebamodelo", pruebamodelo_path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"No se pudo crear spec para pruebamodelo en: {pruebamodelo_path}")
        pruebamodelo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pruebamodelo)
        comparar_productos = pruebamodelo.comparar_productos
        logger.info("Modelo semántico (product-matcher-mpnet) cargado desde modelo_matching/pruebamodelo.py")
    except Exception as e:
        logger.exception("El modelo semántico es obligatorio y no pudo cargarse")
        raise RuntimeError(
            "El modelo semántico es obligatorio y no está disponible. "
            "Instala dependencias (sentence-transformers, torch, scikit-learn, numpy, scipy) "
            "y entrena o descarga el modelo en 'backend/modelo_matching/product-matcher-mpnet' "
            "(o arranca con KS_DEMO_MODE=1). "
            f"Detalle: {e}"
        )

logger.info("Calculador de rentabilidad cargado")

# =========================
# CONFIG (tests/seguridad)
# =========================
# Permite ejecutar el archivo entero en entorno real (Playwright + IA + flujo)
# sin tener que procesar toda la cola ni ensuciar la BD.
KS_MAX_PRODUCTOS = int(os.getenv("KS_MAX_PRODUCTOS", "0") or "0")
KS_MAX_AMAZON_RESULTS = int(os.getenv("KS_MAX_AMAZON_RESULTS", "0") or "0")
KS_DRY_RUN = os.getenv("KS_DRY_RUN", "0").strip().lower() in {"1", "true", "yes", "y"}
KS_PRODUCTO_FILTRO = os.getenv("KS_PRODUCTO_FILTRO", "").strip().lower()
# Filtra por proveedor exacto (dominio), p.ej. "mediamarkt.es"
KS_PROVEEDOR_FILTRO = os.getenv("KS_PROVEEDOR_FILTRO", "").strip()

# Modo de búsqueda: "ean" (solo EAN/ISBN), "nombre" (solo nombre), "ambos" (EAN primero, nombre si falla)
# Por defecto "ambos" para no romper el comportamiento anterior.
KS_BUSQUEDA_MODO = os.getenv("KS_BUSQUEDA_MODO", "ambos").strip().lower()
if KS_BUSQUEDA_MODO not in {"ean", "nombre", "ambos"}:
    logger.warning(f"KS_BUSQUEDA_MODO desconocido '{KS_BUSQUEDA_MODO}', usando 'ambos'")
    KS_BUSQUEDA_MODO = "ambos"
logger.info(f"Modo de búsqueda Amazon: {KS_BUSQUEDA_MODO}")

# Selectores de Amazon
SELECTOR_CONTENEDOR = "div.s-main-slot div[data-component-type='s-search-result']"
SELECTOR_NOMBRE = "h2.a-size-base-plus.a-spacing-none.a-color-base.a-text-normal > span"
SELECTOR_URL = "a.a-link-normal.s-no-outline"
SELECTOR_IMAGEN = "img.s-image"
SELECTOR_PRECIO = "span.a-offscreen"

# Umbral de pre-filtrado rápido (configurable)
UMBRAL_PREFILTRO = 0.50

_KS_PREFILTRO_ENV = os.getenv("KS_PREFILTRO", "").strip()
if _KS_PREFILTRO_ENV:
    try:
        UMBRAL_PREFILTRO = float(_KS_PREFILTRO_ENV)
        logger.warning(f"KS_PREFILTRO activo: prefiltro={UMBRAL_PREFILTRO}")
    except Exception:
        logger.warning(f"KS_PREFILTRO inválido: '{_KS_PREFILTRO_ENV}', se mantiene {UMBRAL_PREFILTRO}")

def actualizar_umbrales_ia(config: dict):
    """Actualiza los umbrales de la IA en caliente"""
    global UMBRAL_PREFILTRO
    UMBRAL_PREFILTRO = config.get("prefiltro", 0.50)
    logger.info(f"Umbrales IA actualizados: prefiltro={UMBRAL_PREFILTRO}")
    
    # Actualizar también en pruebamodelo si es posible
    try:
        pruebamodelo.actualizar_umbrales(config)
    except:
        pass


def similitud_rapida(texto_a: str, texto_b: str) -> float:
    """Pre-filtrado rápido usando SequenceMatcher. Retorna score 0-1"""
    return SequenceMatcher(None, texto_a.lower(), texto_b.lower()).ratio()


def _es_isbn(identificador: str) -> bool:
    """Detecta si un identificador es ISBN (ISBN-13 o ISBN-10)."""
    s = str(identificador).strip().replace("-", "").replace(" ", "")
    if len(s) == 13 and s[:3] in ("978", "979") and s.isdigit():
        return True
    if len(s) == 10 and s[:9].isdigit() and (s[9].isdigit() or s[9].upper() == "X"):
        return True
    return False


def _isbn13_a_isbn10(isbn13: str) -> str | None:
    """Convierte ISBN-13 con prefijo 978 a ISBN-10. Los 979 no tienen ISBN-10."""
    s = str(isbn13).strip().replace("-", "").replace(" ", "")
    if len(s) != 13 or not s.isdigit() or s[:3] != "978":
        return None
    base = s[3:12]
    total = sum((10 - i) * int(d) for i, d in enumerate(base))
    check = (11 - (total % 11)) % 11
    return base + ("X" if check == 10 else str(check))


async def buscar_asin_por_ean(ean: str, browser, amazon_domain: str = "www.amazon.es") -> str | None:
    """Busca un ASIN en Amazon usando el EAN/ISBN.

    Para ISBN detectados automáticamente, usa /dp/ISBN10 directamente.
    Para EAN normales, busca en /s?k=EAN y extrae el ASIN del primer resultado.
    Retorna el ASIN o None si no se encuentra.
    """
    ean_clean = str(ean).strip().replace("-", "").replace(" ", "")

    # Detección automática de ISBN → ir directo a /dp/ISBN10 (o buscar por ISBN-13 si es 979)
    if _es_isbn(ean_clean):
        isbn10 = None
        if len(ean_clean) == 13:
            isbn10 = _isbn13_a_isbn10(ean_clean)  # None si es prefijo 979
            if isbn10:
                logger.info(f"   ISBN-13/978 ({ean_clean}) → ISBN-10: {isbn10}")
            else:
                logger.info(f"   ISBN-13/979 detectado ({ean_clean}), buscando por ISBN-13")
        elif len(ean_clean) == 10:
            isbn10 = ean_clean
            logger.info(f"   ISBN-10 detectado: {isbn10}")

        # Si tenemos ISBN-10, ir directo a /dp/ISBN10
        if isbn10:
            dp_url = f"https://{amazon_domain}/dp/{isbn10}"
            logger.info(f"   Buscando libro directo: {dp_url}")
            context = await browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
            try:
                page = await context.new_page()
                try:
                    await page.goto(dp_url, timeout=30000)
                    await page.wait_for_load_state("domcontentloaded")
                    final_url = page.url
                    asin = extract_asin(final_url)
                    if asin:
                        logger.info(f"   ASIN por ISBN-10: {asin}")
                        return asin
                    return isbn10  # El ISBN-10 es el ASIN
                except Exception as e:
                    logger.debug(f"   Error accediendo a {dp_url}: {e}")
                    return isbn10
                finally:
                    await page.close()
            finally:
                try:
                    await context.close()
                except Exception:
                    pass
        # ISBN-979 sin ISBN-10 → caer a búsqueda por número

    # EAN normal (o ISBN-979) → buscar en /s?k=EAN y coger el primer resultado con data-asin
    search_url = f"https://{amazon_domain}/s?k={quote_plus(ean_clean)}"
    logger.info(f"   Buscando por EAN {ean_clean}: {search_url}")
    _ua = random.choice(_PW_USER_AGENTS)
    _lang = _lang_for_amazon(amazon_domain)
    context = await browser.new_context(user_agent=_ua, locale=_lang.split(",")[0].replace("-", "_"))
    try:
        page = await context.new_page()
        await page.set_extra_http_headers({"Accept-Language": _lang})
        try:
            await page.goto(search_url, timeout=45000)
            await page.wait_for_load_state("domcontentloaded")
            await asyncio.sleep(1.5)

            # Detección de captcha
            page_text = await page.inner_text("body") if await page.query_selector("body") else ""
            if "captcha" in page_text.lower() or "robot" in page_text.lower():
                logger.warning(f"   CAPTCHA detectado buscando EAN {ean_clean} en {amazon_domain}")
                return None

            # 1. Primer intento: data-asin en result containers (más rápido y fiable)
            asin = await page.evaluate(r"""
                () => {
                    // Los result divs tienen data-asin directamente
                    const results = Array.from(document.querySelectorAll(
                        'div[data-component-type="s-search-result"][data-asin]'
                    ));
                    // Ordenar por data-index para coger el primero orgánico
                    results.sort((a, b) => {
                        const ai = parseInt(a.getAttribute('data-index') || '9999');
                        const bi = parseInt(b.getAttribute('data-index') || '9999');
                        return ai - bi;
                    });
                    for (const el of results) {
                        const a = el.getAttribute('data-asin');
                        if (a && a.length === 10 && /^[A-Z0-9]{10}$/.test(a.toUpperCase()) && !a.toUpperCase().endsWith('KEYWORDS')) return a.toUpperCase();
                    }
                    // Fallback: buscar data-asin en cualquier elemento
                    const any = document.querySelector('[data-asin]');
                    if (any) {
                        const a = any.getAttribute('data-asin');
                        if (a && a.length === 10) return a.toUpperCase();
                    }
                    // Último recurso: extraer de href
                    const links = Array.from(document.querySelectorAll('a[href*="/dp/"]'));
                    for (const lnk of links) {
                        const m = lnk.href.match(/\/dp\/([A-Z0-9]{10})/i);
                        if (m) return m[1].toUpperCase();
                    }
                    return null;
                }
            """)
            if asin:
                logger.info(f"   ASIN por EAN (primer resultado): {asin}")
                return asin
            # Detectar si la página simplemente no tuvo resultados
            no_results = await page.query_selector(
                "span.a-size-medium.a-color-base, #noResultsTitle, .s-no-outline"
            )
            if no_results:
                logger.info(f"   ℹ️ Amazon sin resultados para EAN {ean_clean}")
            else:
                logger.warning(f"   Sin ASIN para EAN {ean_clean}")
            return None
        except Exception as e:
            logger.debug(f"   Error buscando EAN {ean_clean}: {e}")
            return None
        finally:
            await page.close()
    finally:
        await context.close()


async def buscar_en_amazon(nombre_producto: str, browser=None):
    """Busca producto en Amazon y retorna lista de resultados.

    Si se pasa un `browser` de Playwright, se reutiliza (1 browser, muchos contexts/pages).
    Si no se pasa, se crea un browser temporal (comportamiento compatible con el anterior).
    """
    if browser is not None:
        return await buscar_en_amazon_con_browser(nombre_producto, browser)

    async with async_playwright() as p:
        browser_local = await p.chromium.launch(headless=True)
        try:
            return await buscar_en_amazon_con_browser(nombre_producto, browser_local)
        finally:
            await browser_local.close()


async def buscar_en_amazon_con_browser(nombre_producto: str, browser):
    """Busca producto en Amazon usando un browser ya abierto (reutilizable)."""
    dominios = ["amazon.es", "amazon.de", "amazon.fr", "amazon.it", "amazon.co.uk",
                "amazon.nl", "amazon.pl", "amazon.se", "amazon.com.be", "amazon.com.tr"]

    async def _search_in_domain(domain):
        local_results = []
        url = f"https://www.{domain}/s?k={quote_plus(nombre_producto)}"
        _ua = random.choice(_PW_USER_AGENTS)
        _lang = _lang_for_amazon(domain)
        ctx = await browser.new_context(
            user_agent=_ua,
            locale=_lang.split(",")[0].replace("-", "_"),
        )
        page = await ctx.new_page()
        await page.set_extra_http_headers({"Accept-Language": _lang})
        try:
            await page.goto(url, timeout=45000)
            await page.wait_for_load_state("domcontentloaded")
            await page.mouse.wheel(0, 1500)
            await asyncio.sleep(1.5)

            # Detectar captcha antes de parsear
            try:
                body_txt = await page.inner_text("body")
                if "captcha" in body_txt.lower() or "robot" in body_txt.lower():
                    logger.warning(f"   CAPTCHA en {domain} para '{nombre_producto[:50]}'")
                    return []
            except Exception:
                pass

            items = await page.query_selector_all(SELECTOR_CONTENEDOR)
            for idx, item in enumerate(items, 1):
                try:
                    # ASIN: leer data-asin del container (más fiable que parsear href)
                    asin_val = await item.get_attribute("data-asin") or ""

                    h2 = await item.query_selector("h2.a-size-base-plus.a-spacing-none.a-color-base.a-text-normal")
                    if h2:
                        nombre = await h2.get_attribute("aria-label") or "Desconocido"
                    else:
                        span = await item.query_selector(SELECTOR_NOMBRE)
                        nombre = await span.inner_text() if span else "Desconocido"

                    marca_el = await item.query_selector("span.a-size-base-plus.a-color-base")
                    marca = await marca_el.inner_text() if marca_el else ""
                    nombre = f"{marca.strip()} {nombre.strip()}" if marca else nombre.strip()
                    if nombre.lower().startswith("anuncio patrocinado:"):
                        nombre = nombre[len("anuncio patrocinado:"):].strip()

                    # URL: construir desde ASIN si está disponible (siempre canónica)
                    # ASINs reales son [A-Z0-9]{10}; "26KEYWORDS" y similares son placeholders de Amazon
                    if asin_val and re.fullmatch(r'[A-Z0-9]{10}', asin_val.upper()) and not asin_val.upper().endswith('KEYWORDS'):
                        url_producto = f"https://www.{domain}/dp/{asin_val}"
                    else:
                        url_el = await item.query_selector(SELECTOR_URL)
                        url_producto = await url_el.get_attribute("href") if url_el else ""
                        if url_producto and not url_producto.startswith("http"):
                            url_producto = f"https://www.{domain}{url_producto}"

                    imagen_el = await item.query_selector(SELECTOR_IMAGEN)
                    imagen = await imagen_el.get_attribute("src") if imagen_el else ""

                    precio_el = await item.query_selector(SELECTOR_PRECIO)
                    if precio_el:
                        raw_precio = await precio_el.inner_text()
                        precio = raw_precio.replace("\xa0", "").replace("€", "").strip()
                    else:
                        precio = "No disponible"

                    local_results.append({
                        "nombre": nombre.strip(),
                        "url": url_producto.strip(),
                        "imagen": imagen.strip(),
                        "precio": precio.strip(),
                        "mercado": domain,
                        "_asin": asin_val.upper() if asin_val else "",
                    })

                except Exception:
                    continue
        except Exception as e:
            logger.warning(f"   Error buscando en {domain}: {type(e).__name__}: {str(e)[:200]}")
        finally:
            await page.close()
            try:
                await ctx.close()
            except Exception:
                pass
        return local_results

    logger.info(f"BÚSQUEDA MULTI-MERCADO EUROPA: {nombre_producto}")

    tasks = [_search_in_domain(d) for d in dominios]
    all_results = await asyncio.gather(*tasks)

    # Agregar todos los resultados y deduplicar por ASIN
    # Prioridad: conservar el del mercado con precio disponible y el de menor índice
    visto_asin: dict[str, dict] = {}
    sin_asin = []
    for res_list in all_results:
        for r in res_list:
            asin_r = r.get("_asin", "")
            if not asin_r:
                sin_asin.append(r)
                continue
            if asin_r not in visto_asin:
                visto_asin[asin_r] = r
            else:
                # Sustituir si el nuevo tiene precio y el anterior no
                prev = visto_asin[asin_r]
                if prev.get("precio") == "No disponible" and r.get("precio") != "No disponible":
                    visto_asin[asin_r] = r

    resultados = list(visto_asin.values()) + sin_asin
    logger.info(
        f"   Extracción completada: {len(resultados)} productos únicos "
        f"({sum(len(r) for r in all_results)} brutos, "
        f"{sum(len(r) for r in all_results) - len(resultados)} duplicados eliminados)"
    )
    return resultados


async def obtener_productos_para_comparar():
    """Obtiene productos desde BD para comparar con Amazon"""
    async with async_session_maker() as session:
        result = await session.execute(select(ProductoScrapeado.nombre))
        nombres = result.scalars().all()
        nombres_limpios = [n.strip() for n in nombres if n]
        logger.info(f"Productos en BD para comparar: {len(nombres_limpios)}")
        return nombres_limpios


async def claim_producto(session, producto_id: str) -> bool:
    """
    Intenta reclamar un producto para procesarlo.
    Retorna True si se pudo reclamar, False si ya está siendo procesado por otro scraper.
    """
    try:
        stmt = insert(ProductoEnProceso).values(
            producto_id=producto_id,
            scraper_id=SCRAPER_ID,
            estado="procesando"
        )
        await session.execute(stmt)
        await session.commit()
        logger.debug(f"   Producto {producto_id[:8]}... reclamado por scraper {SCRAPER_ID[:8]}")
        return True
    except IntegrityError:
        # Ya existe, otro scraper lo tiene
        await session.rollback()
        logger.debug(f"   ⏭️ Producto {producto_id[:8]}... ya está siendo procesado")
        return False
    except Exception as e:
        await session.rollback()
        logger.error(f"   Error reclamando producto: {e}")
        return False


async def release_producto(session, producto_id: str, estado: str = "completado"):
    """Libera un producto después de procesarlo"""
    try:
        stmt = delete(ProductoEnProceso).where(
            ProductoEnProceso.producto_id == producto_id,
            ProductoEnProceso.scraper_id == SCRAPER_ID
        )
        await session.execute(stmt)
        await session.commit()
        logger.debug(f"   Producto {producto_id[:8]}... liberado ({estado})")
    except Exception as e:
        logger.error(f"   Error liberando producto: {e}")


async def _run_price_check_for_comparacion(comp_id: int, url_amazon: str, url_proveedor: str) -> None:
    """
    Ejecuta el mismo proceso que el endpoint comprobar-precios:
    scrape en paralelo de los 5 mercados + proveedor, guarda PriceCheck,
    snapshot BSR, estimación de ventas y actualiza nombre/imagen.
    Se lanza justo tras guardar una comparación nueva.
    """
    asin = extract_asin(url_amazon)
    mercados = {
        "amazon.es":     f"https://www.amazon.es/dp/{asin}"     if asin else url_amazon,
        "amazon.de":     f"https://www.amazon.de/dp/{asin}"     if asin else None,
        "amazon.fr":     f"https://www.amazon.fr/dp/{asin}"     if asin else None,
        "amazon.it":     f"https://www.amazon.it/dp/{asin}"     if asin else None,
        "amazon.co.uk":  f"https://www.amazon.co.uk/dp/{asin}"  if asin else None,
        "amazon.nl":     f"https://www.amazon.nl/dp/{asin}"     if asin else None,
        "amazon.pl":     f"https://www.amazon.pl/dp/{asin}"     if asin else None,
        "amazon.se":     f"https://www.amazon.se/dp/{asin}"     if asin else None,
        "amazon.com.be": f"https://www.amazon.com.be/dp/{asin}" if asin else None,
        "amazon.com.tr": f"https://www.amazon.com.tr/dp/{asin}" if asin else None,
    }

    tareas_mercados = {
        mk: asyncio.create_task(scrape_price_amazon(url))
        for mk, url in mercados.items()
        if url is not None
    }
    tarea_prov = asyncio.create_task(scrape_price_provider(url_proveedor))
    await asyncio.wait_for(
        asyncio.gather(*tareas_mercados.values(), tarea_prov, return_exceptions=True),
        timeout=40.0
    )

    # El mercado principal es el de la URL del producto, no siempre amazon.es
    mercado_principal = get_amazon_domain(url_amazon) or "amazon.es"
    if mercado_principal not in tareas_mercados:
        mercado_principal = "amazon.es"

    _fallback_pr = PriceResult(price=0.0, available=True, raw_text="timeout")

    def _safe_result(task):
        if task is None:
            return _fallback_pr
        if task.done() and not task.cancelled():
            try:
                return task.result()
            except Exception:
                pass
        return _fallback_pr

    res_principal = _safe_result(tareas_mercados.get(mercado_principal))
    res_prov = _safe_result(tarea_prov)
    now = datetime.utcnow()

    async with async_session_maker() as session:
        try:
            comp = (await session.execute(
                select(ComparacionAmazon).where(ComparacionAmazon.id == comp_id)
            )).scalar_one_or_none()
            if not comp:
                return

            prod_base = (await session.execute(
                select(ProductoScrapeado).where(ProductoScrapeado.id == comp.producto_id)
            )).scalar_one_or_none()

            # Actualizar precio Amazon usando el mercado real de la URL
            precio_amazon_nuevo = None
            if res_principal.available and res_principal.price > 0:
                precio_amazon_nuevo = float(res_principal.price)
                comp.precio = precio_amazon_nuevo
            elif not res_principal.available:
                comp.precio = 0.0

            # Actualizar precio proveedor
            precio_prov_nuevo = None
            if res_prov.available and res_prov.price > 0 and prod_base:
                precio_prov_nuevo = float(res_prov.price)
                prod_base.precio_proveedor = precio_prov_nuevo
                prod_base.fecha_scraping = now
                comp.precio_proveedor = precio_prov_nuevo
            elif not res_prov.available and prod_base:
                prod_base.precio_proveedor = 0.0
                comp.precio_proveedor = 0.0

            # Recalcular rentabilidad con precios reales verificados
            _pa = precio_amazon_nuevo or float(comp.precio or 0.0)
            _pp = precio_prov_nuevo or float(comp.precio_proveedor or 0.0)
            if _pa > 0 and _pp > 0:
                _fba_fee = calcular_fba_fee(
                    peso_g=res_principal.peso_g or (getattr(prod_base, "peso_g", None) if prod_base else None),
                    largo_cm=res_principal.largo_cm,
                    ancho_cm=res_principal.ancho_cm,
                    alto_cm=res_principal.alto_cm,
                )
                _rent = calcular_rentabilidad(
                    precio_amazon=_pa,
                    precio_proveedor=_pp,
                    envio_cliente=0.0,
                    costo_envio_fbm=float(comp.costo_envio_fbm or 6.0),
                    fba_fee_fijo=_fba_fee,
                )
                comp.beneficio_fbm = _rent["beneficio_fbm"]
                comp.margen_fbm    = _rent["margen_fbm"]
                comp.beneficio_fba = _rent["beneficio_fba"]
                comp.margen_fba    = _rent["margen_fba"]
                comp.rentable      = _rent["rentable"]
                comp.razon_rechazo = _rent["razon_rechazo"]
                comp.fba_fee       = _fba_fee

            # Guardar EAN extraído de la ficha del proveedor si aún no lo tenemos
            if prod_base and res_prov.ean and not prod_base.ean:
                prod_base.ean = res_prov.ean

            # Actualizar nombre e imagen usando el mercado principal
            if res_principal.nombre:
                comp.nombre = res_principal.nombre
            if res_principal.imagen:
                comp.imagen = res_principal.imagen

            # Upsert ComparacionPriceCheck
            pc = (await session.execute(
                select(ComparacionPriceCheck).where(ComparacionPriceCheck.comparacion_id == comp_id)
            )).scalar_one_or_none()

            precio_principal_web = res_principal.price if res_principal.available else 0.0
            precio_prov_web = res_prov.price if res_prov.available else 0.0

            def _tp(task):
                if task is None: return None
                r = _safe_result(task)
                return float(r.price) if r.available and r.price > 0 else None

            def _ta(task):
                if task is None: return None
                r = _safe_result(task)
                if r.price <= 0 and r.available:
                    return False
                return bool(r.available)

            _MK_COLS_W = [
                ("amazon.de", "de"), ("amazon.fr", "fr"), ("amazon.it", "it"), ("amazon.co.uk", "uk"),
                ("amazon.nl", "nl"), ("amazon.pl", "pl"), ("amazon.se", "se"),
                ("amazon.com.be", "be"), ("amazon.com.tr", "tr"),
            ]

            if not pc:
                pc = ComparacionPriceCheck(
                    comparacion_id=comp_id,
                    last_checked_at=now,
                    last_amazon_price=float(precio_principal_web) if precio_principal_web > 0 else None,
                    last_supplier_price=float(precio_prov_web) if precio_prov_web > 0 else None,
                    amazon_available=res_principal.available,
                    proveedor_available=res_prov.available,
                    last_amazon_seller=res_principal.seller,
                    bsr=res_principal.bsr,
                    bsr_categoria=res_principal.bsr_categoria,
                    badge_compras=res_principal.badge_compras,
                    num_reseñas=res_principal.num_reseñas,
                    is_best_seller=res_principal.is_best_seller,
                    num_variaciones=res_principal.num_variaciones,
                    peso_g=res_principal.peso_g,
                    largo_cm=res_principal.largo_cm,
                    ancho_cm=res_principal.ancho_cm,
                    alto_cm=res_principal.alto_cm,
                    **{f"price_{col}": _tp(tareas_mercados.get(mk)) for mk, col in _MK_COLS_W},
                    **{f"available_{col}": _ta(tareas_mercados.get(mk)) for mk, col in _MK_COLS_W},
                )
                session.add(pc)
            else:
                pc.last_checked_at = now
                pc.last_amazon_price = float(precio_principal_web) if precio_principal_web > 0 else pc.last_amazon_price
                pc.last_supplier_price = float(precio_prov_web) if precio_prov_web > 0 else pc.last_supplier_price
                pc.amazon_available = res_principal.available
                pc.proveedor_available = res_prov.available
                pc.last_amazon_seller = res_principal.seller
                if res_principal.bsr:
                    pc.bsr = res_principal.bsr
                    pc.bsr_categoria = res_principal.bsr_categoria
                    pc.badge_compras = res_principal.badge_compras
                    pc.num_reseñas = res_principal.num_reseñas
                pc.is_best_seller = res_principal.is_best_seller
                if res_principal.num_variaciones is not None:
                    pc.num_variaciones = res_principal.num_variaciones
                if res_principal.peso_g:
                    pc.peso_g   = res_principal.peso_g
                    pc.largo_cm = res_principal.largo_cm
                    pc.ancho_cm = res_principal.ancho_cm
                    pc.alto_cm  = res_principal.alto_cm
                for _mk, _col in _MK_COLS_W:
                    _p = _tp(tareas_mercados.get(_mk))
                    _a = _ta(tareas_mercados.get(_mk))
                    if _p is not None or _a is not None:
                        setattr(pc, f"price_{_col}", _p)
                        setattr(pc, f"available_{_col}", _a)

            # Snapshot BSR
            if res_principal.bsr and asin:
                hoy = now.replace(hour=0, minute=0, second=0, microsecond=0)
                snap_hoy = (await session.execute(
                    select(BsrSnapshot).where(
                        BsrSnapshot.comparacion_id == comp_id,
                        BsrSnapshot.checked_at >= hoy,
                    )
                )).first()
                if not snap_hoy:
                    session.add(BsrSnapshot(
                        comparacion_id=comp_id,
                        asin=asin,
                        bsr=res_principal.bsr,
                        bsr_categoria=res_principal.bsr_categoria,
                        badge_compras=res_principal.badge_compras,
                        num_reseñas=res_principal.num_reseñas,
                        precio=float(precio_principal_web) if precio_principal_web > 0 else None,
                        checked_at=now,
                    ))

            # Badge → calibración automática
            if res_principal.badge_compras and res_principal.bsr and asin:
                from app.sales_estimation import BUCKET_RANGES
                rango = BUCKET_RANGES.get(res_principal.badge_compras, (res_principal.badge_compras, res_principal.badge_compras * 2))
                ventas_cal = round((rango[0] + rango[1]) / 2)
                hace_7d = now - timedelta(days=7)
                cal_existe = (await session.execute(
                    select(BsrCalibrationData).where(
                        BsrCalibrationData.asin == asin,
                        BsrCalibrationData.fuente == "badge_amazon",
                        BsrCalibrationData.checked_at >= hace_7d,
                    )
                )).first()
                if not cal_existe:
                    session.add(BsrCalibrationData(
                        comparacion_id=comp_id,
                        asin=asin,
                        bsr_en_el_momento=res_principal.bsr,
                        categoria=res_principal.bsr_categoria,
                        mercado=get_amazon_domain(url_amazon),
                        ventas_reales_mes=ventas_cal,
                        fuente="badge_amazon",
                        checked_at=now,
                    ))

            # Historial de precios
            session.add(ComparacionPriceHistory(
                comparacion_id=comp_id,
                checked_at=now,
                amazon_price=float(precio_principal_web) if precio_principal_web > 0 else None,
                supplier_price=float(precio_prov_web) if precio_prov_web > 0 else None,
                amazon_available=res_principal.available,
                proveedor_available=res_prov.available,
                **{
                    f"price_{col}": _tp(tareas_mercados.get(mk))
                    for mk, col in [
                        ("amazon.de", "de"), ("amazon.fr", "fr"), ("amazon.it", "it"),
                        ("amazon.co.uk", "uk"), ("amazon.nl", "nl"), ("amazon.pl", "pl"),
                        ("amazon.se", "se"), ("amazon.com.be", "be"), ("amazon.com.tr", "tr"),
                    ]
                },
                **{
                    f"available_{col}": _ta(tareas_mercados.get(mk))
                    for mk, col in [
                        ("amazon.de", "de"), ("amazon.fr", "fr"), ("amazon.it", "it"),
                        ("amazon.co.uk", "uk"), ("amazon.nl", "nl"), ("amazon.pl", "pl"),
                        ("amazon.se", "se"), ("amazon.com.be", "be"), ("amazon.com.tr", "tr"),
                    ]
                },
            ))

            # Estimación de ventas
            ventas_est = await estimar_ventas(
                session,
                comparacion_id=comp_id,
                bsr=res_principal.bsr,
                bsr_categoria=res_principal.bsr_categoria,
                badge_compras=res_principal.badge_compras,
                num_reseñas=res_principal.num_reseñas,
                mercado=get_amazon_domain(url_amazon),
                is_best_seller=res_principal.is_best_seller,
                num_variaciones=res_principal.num_variaciones,
            )

            await session.commit()
            logger.info(
                f"   Price check completo para comp {comp_id} [{mercado_principal}]: "
                f"precio={precio_principal_web:.2f}€ BSR={res_principal.bsr} ventas={ventas_est.get('ventas_estimadas') if ventas_est else 0}"
            )

            # Si tras actualizar precios el producto ya no es rentable en ningún mercado, eliminarlo
            if comp.rentable == "no":
                try:
                    async with async_session_maker() as del_session:
                        from sqlalchemy import delete as _del
                        for tbl in [BsrSnapshot, BsrCalibrationData, ComparacionPriceCheck, ComparacionPriceHistory]:
                            await del_session.execute(_del(tbl).where(tbl.comparacion_id == comp_id))
                        await del_session.execute(_del(ComparacionFBA).where(ComparacionFBA.comparacion_id == comp_id))
                        await del_session.execute(_del(ComparacionFBM).where(ComparacionFBM.comparacion_id == comp_id))
                        comp_del = (await del_session.execute(
                            select(ComparacionAmazon).where(ComparacionAmazon.id == comp_id)
                        )).scalar_one_or_none()
                        if comp_del:
                            await del_session.delete(comp_del)
                        await del_session.commit()
                    logger.info(f"   Comp {comp_id} eliminada automáticamente (ya no rentable)")
                except Exception as _del_exc:
                    logger.warning(f"   No se pudo eliminar comp {comp_id} no rentable: {_del_exc}")

        except Exception as e:
            await session.rollback()
            logger.warning(f"   Price check inicial falló para comp {comp_id}: {e}")


async def run():
    """Ejecuta el ciclo completo de búsqueda y comparación"""
    _t0_ciclo = datetime.utcnow()
    logger.info("=" * 80)
    logger.info(f"INICIANDO CICLO DE COMPARACIÓN AMAZON - Scraper {SCRAPER_ID[:8]}")
    logger.info("=" * 80)
    
    async with async_session_maker() as session:
        # Orden tipo cola: primero los productos con menor "actividad" reciente.
        # Esto evita que un producto que acabas de tocar (p.ej. eliminar manualmente) se reprocese inmediatamente.
        subq_last = (
            select(
                ComparacionEvento.producto_id.label('producto_id'),
                func.max(ComparacionEvento.fecha).label('last_event')
            )
            .where(ComparacionEvento.tipo.in_(['intentada', 'eliminada_manual']))
            .group_by(ComparacionEvento.producto_id)
            .subquery()
        )

        stmt = (
            select(ProductoScrapeado.id, ProductoScrapeado.nombre, ProductoScrapeado.ean, ProductoScrapeado.asin)
            .outerjoin(subq_last, ProductoScrapeado.id == subq_last.c.producto_id)
            .order_by(subq_last.c.last_event.asc().nullsfirst(), ProductoScrapeado.fecha_scraping.asc())
        )
        if KS_PROVEEDOR_FILTRO:
            stmt = stmt.where(ProductoScrapeado.proveedor == KS_PROVEEDOR_FILTRO)
            logger.info(f"KS_PROVEEDOR_FILTRO activo: solo productos de '{KS_PROVEEDOR_FILTRO}'")

        result = await session.execute(stmt)
        todos_productos = result.fetchall()

    if not todos_productos:
        logger.warning("No hay productos en BD para comparar")
        return

    if KS_PROVEEDOR_FILTRO:
        logger.info(f"Proveedor filtrado: '{KS_PROVEEDOR_FILTRO}' → {len(todos_productos)} productos")

    if KS_PRODUCTO_FILTRO:
        antes = len(todos_productos)
        todos_productos = [p for p in todos_productos if KS_PRODUCTO_FILTRO in (p[1] or "").lower()]
        logger.warning(
            f"KS_PRODUCTO_FILTRO activo ('{KS_PRODUCTO_FILTRO}'): {len(todos_productos)} productos (de {antes})"
        )
        if not todos_productos:
            logger.warning("KS_PRODUCTO_FILTRO no devolvió productos; no hay nada que procesar")
            return

    if KS_MAX_PRODUCTOS and KS_MAX_PRODUCTOS > 0:
        logger.warning(
            f"KS_MAX_PRODUCTOS activo: procesando solo {KS_MAX_PRODUCTOS} productos (de {len(todos_productos)})"
        )
        todos_productos = todos_productos[:KS_MAX_PRODUCTOS]

    if KS_DRY_RUN:
        logger.warning(
            "KS_DRY_RUN activo: no se guardarán comparaciones/eventos en BD (solo claim/release)"
        )

    logger.info(f"Intentando procesar {len(todos_productos)} productos...")

    async with async_session_maker() as session:
        productos_exitosos = 0
        productos_sin_coincidencias = 0
        productos_saltados = 0
        productos_procesados = 0

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                for idx_prod, (producto_id, nombre_producto, ean_producto, asin_producto) in enumerate(todos_productos, 1):
                    if _should_stop():
                        logger.info("Parada diferida solicitada; no se cogerán más productos.")
                        break
                    # INTENTAR RECLAMAR EL PRODUCTO
                    claimed = await claim_producto(session, producto_id)
                    if not claimed:
                        productos_saltados += 1
                        continue

                    productos_procesados += 1
                    logger.info(f"\n{'─' * 80}")
                    logger.info(f"[{productos_procesados}] PRODUCTO: {nombre_producto}")
                    logger.info(f"{'─' * 80}")
                    _t0_producto = datetime.utcnow()

                    try:
                        # Blacklist de resultados Amazon eliminados manualmente para este producto
                        try:
                            res_blk = await session.execute(
                                select(ComparacionEvento.amazon_url)
                                .where(
                                    ComparacionEvento.tipo == 'eliminada_manual',
                                    ComparacionEvento.producto_id == producto_id,
                                    ComparacionEvento.amazon_url.isnot(None)
                                )
                            )
                            blacklist_urls = {normalize_amazon_url(u) for u in res_blk.scalars().all() if u}
                        except Exception as e:
                            logger.debug(f"   No se pudo cargar blacklist para {producto_id[:8]}...: {e}")
                            blacklist_urls = set()

                        # 1. Cargar producto base ANTES de buscar en Amazon
                        #    (necesitamos url_proveedor para elegir el dominio Amazon correcto)
                        result_base = await session.execute(
                            select(ProductoScrapeado).where(ProductoScrapeado.id == producto_id)
                        )
                        row_base = result_base.first()
                        if not row_base:
                            logger.error(f"   Producto base no encontrado en BD (id={producto_id})")
                            continue

                        producto_base = row_base[0]
                        nombre_original = producto_base.nombre
                        amazon_domain = _amazon_domain_para_proveedor(producto_base.url_proveedor)
                        logger.info(f"   Producto base: {nombre_original} | dominio Amazon: {amazon_domain}")

                        # 2. Buscar en Amazon según KS_BUSQUEDA_MODO:
                        #    "ean"    → solo por EAN/ISBN (si no hay EAN, sin resultados)
                        #    "nombre" → solo por nombre (búsqueda multi-mercado + IA)
                        #    "ambos"  → EAN primero; si no hay EAN o falla, fallback a nombre
                        resultados = []
                        # Solo EAN con digito de control valido y prefijo real:
                        # un codigo invalido gasta una navegacion a Amazon condenada a fallar,
                        # y uno interno de tienda puede casar con un articulo ajeno.
                        ean_clean = normalizar_ean(ean_producto) or ""
                        if ean_producto and not ean_clean:
                            logger.info(f"   ⏭️ EAN descartado ({motivo_descarte(ean_producto)}): {ean_producto} → se buscara por nombre")
                        asin_directo = str(asin_producto).strip() if asin_producto else ""

                        busqueda_por_ean = False

                        # ASIN ya conocido: construir URL directamente sin buscar en Amazon
                        if asin_directo and KS_BUSQUEDA_MODO != "nombre":
                            url_encontrada = f"https://{amazon_domain}/dp/{asin_directo}"
                            resultados = [{"nombre": nombre_original, "url": url_encontrada, "imagen": "", "precio": "No disponible", "mercado": amazon_domain.replace("www.", ""), "_ean_directo": True}]
                            busqueda_por_ean = True
                            logger.info(f"   ASIN directo disponible: {asin_directo} → {url_encontrada}")

                        elif KS_BUSQUEDA_MODO == "nombre":
                            # Modo nombre: ignorar EAN, buscar siempre por nombre
                            logger.info(f"   Modo nombre: buscando '{nombre_original[:60]}' en Amazon")
                            resultados = await buscar_en_amazon_con_browser(nombre_original, browser)

                        elif KS_BUSQUEDA_MODO == "ean":
                            # Modo EAN estricto: solo buscar si hay EAN; sin EAN → sin resultados
                            if ean_clean:
                                asin = await buscar_asin_por_ean(ean_clean, browser, amazon_domain)
                                if asin:
                                    url_encontrada = f"https://{amazon_domain}/dp/{asin}"
                                    resultados = [{"nombre": nombre_original, "url": url_encontrada, "imagen": "", "precio": "No disponible", "mercado": amazon_domain.replace("www.", ""), "_ean_directo": True}]
                                    busqueda_por_ean = True
                                    logger.info(f"   [EAN] Encontrado por EAN → ASIN: {asin}")
                                else:
                                    logger.warning(f"   [EAN] EAN {ean_clean} no encontró ASIN — sin resultados (modo estricto)")
                            else:
                                logger.warning(f"   [EAN] Producto sin EAN — sin resultados (modo estricto)")

                        else:
                            # Modo ambos (por defecto): EAN primero, fallback a nombre
                            # Para proveedores donde el ISBN no está en el listing (ej: abacus.coop),
                            # intentar obtenerlo de la ficha de producto antes de buscar por nombre
                            if not ean_clean:
                                url_prov = producto_base.url_proveedor or ""
                                proveedor_key = next((k for k in _DOMINIOS_ISBN_EN_FICHA if k in url_prov.lower()), None)
                                if proveedor_key and url_prov:
                                    isbn_ficha = await _fetch_isbn_from_product_page(url_prov)
                                    if isbn_ficha:
                                        ean_clean = isbn_ficha
                                        logger.info(f"   [{proveedor_key}] ISBN extraído de ficha: {ean_clean}")

                            if ean_clean:
                                asin = await buscar_asin_por_ean(ean_clean, browser, amazon_domain)
                                if asin:
                                    url_encontrada = f"https://{amazon_domain}/dp/{asin}"
                                    resultados = [{"nombre": nombre_original, "url": url_encontrada, "imagen": "", "precio": "No disponible", "mercado": amazon_domain.replace("www.", ""), "_ean_directo": True}]
                                    busqueda_por_ean = True
                                    logger.info(f"   [AMBOS] Encontrado por EAN → ASIN: {asin}")
                                else:
                                    logger.warning(f"   [AMBOS] EAN {ean_clean} no encontró ASIN, usando búsqueda por nombre")
                                    resultados = await buscar_en_amazon_con_browser(nombre_original, browser)
                            else:
                                # Sin EAN: búsqueda por nombre
                                resultados = await buscar_en_amazon_con_browser(nombre_original, browser)

                        if not resultados:
                            logger.warning(f"   Sin resultados en Amazon")
                            productos_sin_coincidencias += 1
                            continue

                        logger.info(f"   {len(resultados)} resultados obtenidos de Amazon")

                        coincidencias = []
                        descartados_prefiltro = 0
                        evaluados_ia = 0
                        saltados_blacklist = 0
                        mejor_prefiltro: dict | None = None
                        mejor_rechazo_ia: dict | None = None
                        ejemplo_blacklist: dict | None = None

                        if KS_MAX_AMAZON_RESULTS and KS_MAX_AMAZON_RESULTS > 0 and len(resultados) > KS_MAX_AMAZON_RESULTS:
                            logger.info(
                                f"   KS_MAX_AMAZON_RESULTS activo: evaluando solo {KS_MAX_AMAZON_RESULTS} resultados (de {len(resultados)})"
                            )
                            resultados = resultados[:KS_MAX_AMAZON_RESULTS]

                        # 3. Procesar resultados
                        for r_idx, r in enumerate(resultados, 1):
                            nombre_amz = r["nombre"]

                            # Si el usuario eliminó manualmente este resultado, no volver a evaluarlo/guardarlo
                            url_amz = r.get("url")
                            url_amz_norm = normalize_amazon_url(url_amz)
                            if url_amz_norm and url_amz_norm in blacklist_urls:
                                logger.info(f"   ⏭️ Saltado (eliminado a mano): {nombre_amz[:60]}...")
                                saltados_blacklist += 1
                                if ejemplo_blacklist is None:
                                    ejemplo_blacklist = {
                                        "nombre_amazon": nombre_amz,
                                        "amazon_url": url_amz_norm,
                                    }
                                continue

                            # Si el resultado viene de búsqueda directa por EAN/ISBN, aceptar sin IA
                            if r.get("_ean_directo"):
                                logger.info(f"   [{r_idx}] COINCIDENCIA DIRECTA POR EAN/ISBN (sin IA)")
                                coincidencias.append((r, 1.0))
                                continue

                            # PRE-FILTRO RÁPIDO
                            score_rapido = similitud_rapida(nombre_original, nombre_amz)
                            logger.debug(f"   [{r_idx}/{len(resultados)}] Similitud rápida: {score_rapido:.2f}")

                            if mejor_prefiltro is None or score_rapido > float(mejor_prefiltro.get("score_rapido") or 0.0):
                                mejor_prefiltro = {
                                    "nombre_amazon": nombre_amz,
                                    "amazon_url": url_amz_norm,
                                    "score_rapido": float(score_rapido),
                                }

                            if score_rapido < UMBRAL_PREFILTRO:
                                logger.debug(f"      DESCARTADO por pre-filtro (score {score_rapido:.2f} < {UMBRAL_PREFILTRO})")
                                logger.debug(f"         '{nombre_amz[:70]}...'")
                                descartados_prefiltro += 1
                                continue

                            # EVALUACIÓN CON IA (costosa)
                            logger.info(f"   [{r_idx}] Pasó pre-filtro ({score_rapido:.2f}) → evaluando con IA")
                            logger.debug(f"         '{nombre_amz}'")

                            evaluados_ia += 1

                            # Registrar una comparación real de IA (cada evaluación cuenta 1)
                            if not KS_DRY_RUN:
                                try:
                                    session.add(
                                        ComparacionEvento(
                                            tipo='intentada',
                                            producto_id=producto_id,
                                            amazon_url=url_amz_norm,
                                            amazon_nombre=nombre_amz,
                                            razon=None,
                                        )
                                    )
                                except Exception as e:
                                    logger.debug(f"   No se pudo registrar evento intentada (IA): {e}")

                            resultado_comparacion = comparar_productos(nombre_original, nombre_amz)

                            if resultado_comparacion["son_mismo"]:
                                score = resultado_comparacion["score"]
                                razon = resultado_comparacion["razon"]
                                emb = resultado_comparacion["score_embedding"]
                                jac = resultado_comparacion["score_jaccard"]
                                pen = resultado_comparacion["penalizacion"]

                                logger.info(f"      COINCIDENCIA ACEPTADA")
                                logger.info(f"         Score: {score:.3f} | Embedding: {emb:.3f} | Jaccard: {jac:.3f} | Penalización: {pen:.2f}")
                                logger.debug(f"         {razon}")

                                coincidencias.append((r, score))
                            else:
                                score = resultado_comparacion["score"]
                                razon = resultado_comparacion["razon"]
                                logger.info(f"      Rechazado: {razon}")

                                # Guardar el mejor rechazo (para explicarlo en el panel de logs)
                                try:
                                    s = float(score)
                                except Exception:
                                    s = 0.0
                                if mejor_rechazo_ia is None or s > float(mejor_rechazo_ia.get("score") or 0.0):
                                    mejor_rechazo_ia = {
                                        "nombre_amazon": nombre_amz,
                                        "amazon_url": url_amz_norm,
                                        "score_rapido": float(score_rapido),
                                        "score": s,
                                        "razon": str(razon) if razon is not None else "",
                                    }

                        # Resumen por producto
                        logger.info(f"\n   RESUMEN DEL PRODUCTO:")
                        logger.info(f"   • Resultados Amazon: {len(resultados)}")
                        logger.info(f"   • Descartados pre-filtro: {descartados_prefiltro}")
                        logger.info(f"   • Evaluados con IA: {evaluados_ia}")
                        logger.info(f"   • Coincidencias finales: {len(coincidencias)}")

                        if not coincidencias:
                            logger.warning(f"   Sin coincidencias encontradas")
                            productos_sin_coincidencias += 1

                            # Log explicativo para UI: "X vs Y no son el mismo" + motivo exacto.
                            if ks_log is not None:
                                motivo = "desconocido"
                                resumen = {
                                    "resultados_amazon": int(len(resultados) if resultados else 0),
                                    "saltados_blacklist": int(saltados_blacklist),
                                    "descartados_prefiltro": int(descartados_prefiltro),
                                    "evaluados_ia": int(evaluados_ia),
                                    "umbral_prefiltro": float(UMBRAL_PREFILTRO),
                                }

                                # 1) Caso: todo saltado por blacklist
                                if resultados and saltados_blacklist >= len(resultados):
                                    motivo = "blacklist"
                                    razon_ui = "Todos los resultados se omitieron por estar eliminados manualmente (blacklist)."
                                    cand = ejemplo_blacklist
                                # 2) Caso: nada llegó a IA → prefiltro
                                elif evaluados_ia == 0:
                                    motivo = "prefiltro"
                                    if mejor_prefiltro is not None:
                                        razon_ui = (
                                            f"Pre-filtro: el mejor candidato tuvo score_rapido={mejor_prefiltro.get('score_rapido'):.2f} "
                                            f"< umbral={UMBRAL_PREFILTRO:.2f}."
                                        )
                                        cand = mejor_prefiltro
                                    else:
                                        razon_ui = f"Pre-filtro: ningún candidato pasó (umbral={UMBRAL_PREFILTRO:.2f})."
                                        cand = None
                                # 3) Caso: IA evaluó pero rechazó todo
                                else:
                                    motivo = "ia"
                                    if mejor_rechazo_ia is not None:
                                        razon_ui = f"IA rechazó el mejor candidato: {mejor_rechazo_ia.get('razon') or 'sin razón'}"
                                        cand = mejor_rechazo_ia
                                    else:
                                        razon_ui = "IA rechazó todas las comparaciones (sin detalle de mejor candidato)."
                                        cand = None

                                payload = {
                                    "son_mismo": False,
                                    "motivo": motivo,
                                    "razon": razon_ui,
                                    "scraper_id": SCRAPER_ID,
                                    "producto_id": producto_id,
                                    "nombre_proveedor": nombre_original,
                                    **resumen,
                                }
                                if cand:
                                    payload.update({
                                        "nombre_amazon": cand.get("nombre_amazon"),
                                        "amazon_url": cand.get("amazon_url"),
                                        "score_rapido": cand.get("score_rapido"),
                                        "score": cand.get("score"),
                                    })

                                ks_log(
                                    "comparaciones",
                                    f"No son el mismo producto: {nombre_original[:80]}...",
                                    level="INFO",
                                    **payload,
                                )
                            continue

                        # 4. Guardar en BD (con análisis de rentabilidad)
                        guardadas = 0
                        rechazadas_rentabilidad = 0

                        for r, similitud in coincidencias:
                            try:
                                precio_amazon = float(r["precio"].replace(".", "").replace(",", ".")) if r["precio"] != "No disponible" else None
                            except ValueError:
                                logger.warning(f"   [PARSE] Precio malformado '{r['precio']}' → None")
                                precio_amazon = None

                            if precio_amazon is None and r.get("_ean_directo"):
                                # Resultado EAN directo sin precio: intentar scrape rápido
                                # También actualiza nombre e imagen con los datos reales de Amazon
                                try:
                                    pr = await scrape_price_amazon(r["url"])
                                    if pr.available and pr.price and pr.price > 0:
                                        precio_amazon = float(pr.price)
                                        logger.info(f"   Precio obtenido por scrape: {precio_amazon}€")
                                    if pr.nombre:
                                        r["nombre"] = pr.nombre
                                        logger.info(f"   Nombre Amazon real: {pr.nombre[:70]}")
                                    if pr.imagen:
                                        r["imagen"] = pr.imagen
                                except Exception as _pe:
                                    logger.debug(f"   No se pudo obtener precio por scrape: {_pe}")

                            if precio_amazon is None:
                                logger.warning(f"   DESCARTADO: Precio no disponible: {r['nombre'][:60]}...")
                                rechazadas_rentabilidad += 1
                                continue

                            # 🆕 CALCULAR RENTABILIDAD
                            _fba_fee = calcular_fba_fee(
                                peso_g=getattr(producto_base, "peso_g", None),
                                largo_cm=getattr(producto_base, "largo_cm", None),
                                ancho_cm=getattr(producto_base, "ancho_cm", None),
                                alto_cm=getattr(producto_base, "alto_cm", None),
                            )
                            resultado_rentabilidad = calcular_rentabilidad(
                                precio_amazon=precio_amazon,
                                precio_proveedor=producto_base.precio_proveedor,
                                envio_cliente=0.0,
                                costo_envio_fbm=6.0,
                                fba_fee_fijo=_fba_fee,
                            )

                            # Log de rentabilidad
                            log_rentabilidad(r["nombre"], precio_amazon, producto_base.precio_proveedor, resultado_rentabilidad)

                            # FILTRO AUTOMÁTICO: Si no es rentable, descartar
                            if not resultado_rentabilidad["son_rentables"]:
                                logger.warning(f"   DESCARTADO POR RENTABILIDAD: {resultado_rentabilidad['razon_rechazo']}")
                                rechazadas_rentabilidad += 1
                                continue

                            # ES RENTABLE: GUARDAR
                            try:
                                if KS_DRY_RUN:
                                    logger.info(f"   DRY_RUN: se habría guardado: {r['nombre'][:60]}...")
                                    continue

                                # Dedupe por ASIN (mismo producto Amazon puede venir con URLs diferentes)
                                url_amz_raw = r.get("url")
                                asin = extract_asin(url_amz_raw)
                                if asin:
                                    existing = await session.execute(
                                        select(ComparacionAmazon.id)
                                        .where(
                                            ComparacionAmazon.producto_id == producto_base.id,
                                            ComparacionAmazon.url.ilike(f"%/dp/{asin}%")
                                        )
                                        .limit(1)
                                    )
                                    if existing.scalar_one_or_none() is not None:
                                        logger.info(f"   ⏭️ Duplicado por ASIN ({asin}) ya guardado, se ignora")
                                        continue

                                dominio_proveedor = _amazon_domain_para_proveedor(producto_base.url_proveedor)
                                url_canon = normalize_amazon_url(url_amz_raw, force_domain=dominio_proveedor) or url_amz_raw

                                stmt = insert(ComparacionAmazon).values(
                                    producto_id=producto_base.id,
                                    nombre=r["nombre"],
                                    url=url_canon,
                                    imagen=r["imagen"],
                                    precio=precio_amazon,
                                    similitud=similitud,
                                    # 🆕 CAMPOS DE RENTABILIDAD
                                    precio_proveedor=producto_base.precio_proveedor,
                                    costo_envio_fbm=6.0,
                                    fba_fee=_fba_fee,
                                    beneficio_fbm=resultado_rentabilidad["beneficio_fbm"],
                                    margen_fbm=resultado_rentabilidad["margen_fbm"],
                                    beneficio_fba=resultado_rentabilidad["beneficio_fba"],
                                    margen_fba=resultado_rentabilidad["margen_fba"],
                                    rentable=resultado_rentabilidad["rentable"],
                                    razon_rechazo=resultado_rentabilidad["razon_rechazo"]
                                ).returning(ComparacionAmazon.id)
                                result_insert = await session.execute(stmt)
                                new_comp_id = result_insert.scalar_one()

                                # Registrar entrada inicial en historial de precios
                                session.add(ComparacionPriceHistory(
                                    comparacion_id=new_comp_id,
                                    checked_at=datetime.utcnow(),
                                    amazon_price=precio_amazon,
                                    supplier_price=float(producto_base.precio_proveedor) if producto_base.precio_proveedor else None,
                                    amazon_available=True,
                                    proveedor_available=True,
                                ))

                                await session.commit()
                                logger.info(f"   GUARDADO RENTABLE + HISTORIAL: {r['nombre'][:60]}...")
                                logger.debug(f"      Similitud: {similitud:.3f} | Precio: {precio_amazon}€ | FBM: {resultado_rentabilidad['margen_fbm']:.1f}% | FBA: {resultado_rentabilidad['margen_fba']:.1f}%")
                                guardadas += 1

                                # Lanzar price check completo (5 mercados + ventas) en background
                                _t = asyncio.create_task(_run_price_check_for_comparacion(
                                    new_comp_id,
                                    url_canon,
                                    producto_base.url_proveedor,
                                ))
                                _price_check_tasks.add(_t)
                                _t.add_done_callback(_price_check_tasks.discard)
                            except Exception as e:
                                if "unique constraint" in str(e).lower():
                                    logger.warning(f"   Ya existe en BD: {r['nombre'][:60]}... (ignorado)")
                                else:
                                    logger.error(f"   Error guardando: {e}")

                        if guardadas > 0:
                            productos_exitosos += 1

                        _t_producto = (datetime.utcnow() - _t0_producto).total_seconds()
                        _modo_tag = f"[{KS_BUSQUEDA_MODO.upper()}]"

                        # Resumen por producto con rentabilidad y tiempo
                        logger.info(f"\n   RESUMEN DEL PRODUCTO {_modo_tag}:")
                        logger.info(f"   • Tiempo total: {_t_producto:.1f}s")
                        logger.info(f"   • Resultados Amazon: {len(resultados)}")
                        logger.info(f"   • Descartados pre-filtro: {descartados_prefiltro}")
                        logger.info(f"   • Evaluados con IA: {evaluados_ia}")
                        logger.info(f"   • Coincidencias similitud: {len(coincidencias)}")
                        logger.info(f"   • Rechazadas por rentabilidad: {rechazadas_rentabilidad}")
                        logger.info(f"   • Guardadas (rentables): {guardadas}")

                    finally:
                        # Persistir eventos acumulados (y cualquier cambio pendiente) sin bloquear el flujo principal
                        try:
                            if KS_DRY_RUN:
                                await session.rollback()
                            else:
                                await session.commit()
                        except Exception as e:
                            await session.rollback()
                            logger.debug(f"   No se pudo hacer commit de eventos: {e}")

                        # SIEMPRE LIBERAR EL PRODUCTO AL TERMINAR
                        await release_producto(session, producto_id, "completado")
                    if _should_stop():
                        logger.info("Producto actual finalizado; deteniendo comparador de forma elegante.")
                        break
            finally:
                await browser.close()

        # Resumen global
        logger.info(f"\n{'=' * 80}")
        logger.info(f"CICLO COMPLETADO - Scraper {SCRAPER_ID[:8]}")
        logger.info(f"{'=' * 80}")
        _t_ciclo = (datetime.utcnow() - _t0_ciclo).total_seconds()
        _media = (_t_ciclo / productos_procesados) if productos_procesados else 0
        logger.info(f"ESTADÍSTICAS FINALES [{KS_BUSQUEDA_MODO.upper()}]:")
        logger.info(f"   • Tiempo total ciclo: {_t_ciclo:.1f}s")
        logger.info(f"   • Tiempo medio/producto: {_media:.1f}s")
        logger.info(f"   • Productos totales: {len(todos_productos)}")
        logger.info(f"   • Productos procesados: {productos_procesados}")
        logger.info(f"   • Productos saltados (otro scraper): {productos_saltados}")
        logger.info(f"   • Productos con coincidencias: {productos_exitosos}")
        logger.info(f"   • Productos sin coincidencias: {productos_sin_coincidencias}")
        logger.info(f"{'=' * 80}\n")

        # Esperar a que los price-checks pendientes terminen (máx 120s)
        if _price_check_tasks:
            pending = list(_price_check_tasks)
            logger.info(f"⏳ Esperando {len(pending)} price-checks pendientes…")
            try:
                await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=120.0)
            except asyncio.TimeoutError:
                logger.warning("Algunos price-checks no terminaron a tiempo, se perderán")


if __name__ == "__main__":
    import os
    os.nice(10)
    asyncio.run(run())