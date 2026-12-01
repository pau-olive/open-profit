from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse, urljoin

import psutil
from playwright.async_api import async_playwright

from app.worker_browser import open_browser_session


def _mem_mb() -> float:
    """Memoria RSS del proceso actual en MB."""
    try:
        return psutil.Process().memory_info().rss / 1024 / 1024
    except Exception:
        return 0.0


STATIC_PLAN_PATH = os.path.join(os.path.dirname(__file__), "static_scraping_plans.json")

# Limita Playwright simultáneos para no agotar memoria del sistema.
# Por defecto: configurable con KS_MAX_CONCURRENT_PLAYWRIGHT.
# Si no está definido, se calcula en tiempo de ejecución a partir de RAM libre.
_playwright_semaphore: "asyncio.Semaphore | None" = None
_playwright_semaphore_size: int = 0


def _compute_playwright_limit() -> int:
    """Calcula cuántos Playwright simultáneos caben según RAM libre."""
    env_val = (os.getenv("KS_MAX_CONCURRENT_PLAYWRIGHT") or "").strip()
    if env_val:
        try:
            return max(4, int(env_val))
        except Exception:
            pass
    try:
        import psutil as _ps
        free_mb = int(_ps.virtual_memory().available / 1024 / 1024)
        # ~400MB por proceso Node.js de Playwright, reservar 2GB para el sistema
        limit = max(4, (free_mb - 2048) // 400)
        return min(limit, 150)  # techo absoluto
    except Exception:
        return 30


def _get_playwright_semaphore() -> "asyncio.Semaphore":
    global _playwright_semaphore, _playwright_semaphore_size
    needed = _compute_playwright_limit()
    if _playwright_semaphore is None or _playwright_semaphore_size != needed:
        import asyncio as _asyncio
        _playwright_semaphore = _asyncio.Semaphore(needed)
        _playwright_semaphore_size = needed
    return _playwright_semaphore

import re as _re

# Patrón EAN: 8-14 dígitos con checksum básico (empieza por dígito, no todo ceros)
_EAN_RE = _re.compile(r'\b(\d{8}|\d{12,14})\b')
_EAN_URL_RE = _re.compile(r'/(\d{8}|\d{12,14})(?:/|\.|$|\?)')


def _extract_ean_from_url(url: str) -> str:
    """Extrae EAN de la URL si el patrón lo contiene (ej: carrefour.es/.../8710103968214/p)."""
    m = _EAN_URL_RE.search(url or "")
    return m.group(1) if m else ""


def _extract_ean_from_jsonld(data: Any) -> str:
    """Extrae gtin/ean/mpn de un objeto JSON-LD o lista de objetos."""
    if isinstance(data, list):
        for item in data:
            r = _extract_ean_from_jsonld(item)
            if r:
                return r
        return ""
    if not isinstance(data, dict):
        return ""
    # Campos directos en orden de prioridad
    for key in ("gtin14", "gtin13", "gtin12", "gtin8", "gtin", "ean", "isbn"):
        val = str(data.get(key) or "").strip()
        if val and _EAN_RE.fullmatch(val):
            return val
    # Buscar en offers
    offers = data.get("offers") or data.get("Offer") or []
    if isinstance(offers, dict):
        offers = [offers]
    for offer in (offers if isinstance(offers, list) else []):
        r = _extract_ean_from_jsonld(offer)
        if r:
            return r
    return ""


async def _extract_ean_from_page(page: Any) -> dict[str, str]:
    """
    Extrae EANs de la página actual via JSON-LD.
    Devuelve {url_producto: ean} para páginas de listado,
    o {"__page__": ean} para páginas de producto individual.
    """
    result: dict[str, str] = {}
    try:
        scripts = await page.evaluate("""() => {
            const tags = document.querySelectorAll('script[type="application/ld+json"]');
            return Array.from(tags).map(t => t.textContent || '');
        }""")
        for raw in (scripts or []):
            try:
                data = json.loads(raw)
            except Exception:
                continue
            ean = _extract_ean_from_jsonld(data)
            if ean:
                result["__page__"] = ean
                break
    except Exception:
        pass
    return result


@dataclass
class ScrapeResult:
    productos: list[dict[str, Any]]
    fuente: str
    error: str | None = None
    tiempo_ms: float = 0.0
    memoria_mb: float = 0.0


GENERIC_FALLBACK_PLAN = {
    "selectores": {
        "nombre": ["[class*='product-name']", "[class*='productName']", "h2", "h3", "a[href]"],
        "precio": ["[class*='price']", "[data-price]", "[itemprop='price']", ".price", "span.amount"],
        "imagen": ["img[src]", "img[data-src]", "img[data-lazy-src]"],
        "url": ["a[href*='/product/']", "a[href]"],
    },
    "apartados": [
        "[data-test='mms-product-card']",
        "[data-testid='mms-product-card']",
        "[class*='product-card']",
        "[class*='ProductCard']",
        "[class*='product-item']",
        "[class*='ProductItem']",
        "article[class*='product']",
        "li[class*='product']",
        "[data-product-id]",
        ".product",
    ],
    "scroll": True,
    "click_mas": None,
}


def _server_candidates() -> list[str]:
    base = (os.getenv("SERVER_URL") or os.getenv("KS_SERVER_URL") or "").strip().rstrip("/")
    if not base:
        return []
    candidates = [base]
    if base.endswith("/api"):
        candidates.append(base[: -len("/api")])
    else:
        candidates.append(base + "/api")
    seen: list[str] = []
    for candidate in candidates:
        if candidate and candidate not in seen:
            seen.append(candidate)
    return seen


def _device_key() -> str:
    key = (os.getenv("DEVICE_KEY") or os.getenv("KS_DEVICE_KEY") or "").strip()
    if not key:
        key_file = (os.getenv("DEVICE_KEY_FILE") or os.getenv("KS_DEVICE_KEY_FILE") or "").strip()
        if key_file:
            try:
                from pathlib import Path
                key = Path(key_file).read_text(encoding="utf-8").strip()
            except Exception:
                key = ""
    return key


def _fetch_remote_plan_for_url(url: str) -> tuple[str | None, dict | None, str, str]:
    key = _device_key()
    if not key:
        return None, None, "", "{}"

    for base in _server_candidates():
        req = urllib.request.Request(
            f"{base}/worker/normal/plan?url={urllib.parse.quote(url, safe='')}",
            headers={"Accept": "application/json", "X-Worker-Key": key},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read() or b"{}")
            plan = payload.get("plan") or None
            provider = payload.get("provider") or None
            python_script = payload.get("python_script") or ""
            normalize_json = payload.get("normalize_json") or "{}"
            
            return provider, plan if isinstance(plan, dict) else None, python_script, normalize_json
        except urllib.error.HTTPError:
            continue
        except Exception:
            continue
    return None, None, "", "{}"


def _load_static_plan_for_url(url: str) -> dict | None:
    try:
        dominio = urlparse(url).netloc.replace("www.", "").strip().lower()
        if not dominio:
            return None
        if not os.path.exists(STATIC_PLAN_PATH):
            return None
        with open(STATIC_PLAN_PATH, "r", encoding="utf-8") as f:
            planes = json.load(f) or {}
        return planes.get(dominio)
    except Exception:
        return None


def _as_selector_list(selector: Any) -> list[str]:
    if isinstance(selector, list):
        return [str(s).strip() for s in selector if str(s).strip()]
    if selector:
        return [str(selector).strip()]
    return []


async def _extract_text(item, selector: Any) -> str:
    for sel in _as_selector_list(selector):
        try:
            loc = item.locator(sel)
            if await loc.count() <= 0:
                continue
            return (await loc.first.inner_text(timeout=4000)).strip()
        except Exception:
            continue
    return ""


async def _extract_attr(item, selector: Any, attr: str) -> str:
    for sel in _as_selector_list(selector):
        try:
            loc = item.locator(sel)
            if await loc.count() <= 0:
                continue
            v = await loc.first.get_attribute(attr)
            if v:
                return v.strip()
        except Exception:
            continue
    return ""


async def _classify_listing_page(page) -> dict[str, Any]:
    script = """
    () => {
        const cardSelectors = [
            '[data-test="mms-product-card"]', '[data-testid="mms-product-card"]', '[class*="mms-product"]',
            '[class*="product-card"]', '[class*="ProductCard"]', '[class*="product-item"]', '[class*="ProductItem"]',
            'article[class*="product"]', 'li[class*="product"]', '[data-product-id]', '.product'
        ];
        const priceSelectors = ['[class*="price"]','[class*="Price"]','[class*="precio"]','[itemprop="price"]','[data-price]','.price','span.amount'];
        const imageSelectors = ['img[src]','img[data-src]','img[data-lazy-src]'];
        const productLinkSelectors = ['a[href*="/product/"]', 'a[href*="/products/"]', 'a[href*="/producto/"]', 'a[href*="-p"]'];
        const serviceNeedles = ['factura','facturas','garantia','garantía','devolucion','devolución','servicio','ayuda','soporte','pedido','recogida','usuario registrado','invitado'];

        let best = 0;
        let bestEls = [];
        for (const selector of cardSelectors) {
            try {
                const els = document.querySelectorAll(selector);
                if (els.length > best) { best = els.length; bestEls = Array.from(els); }
            } catch (e) {}
        }

        let hasPrice = false;
        let hasImage = false;
        for (const el of bestEls.slice(0, 20)) {
            for (const selector of priceSelectors) {
                try {
                    const node = el.querySelector(selector);
                    if (node && (node.textContent || '').trim()) { hasPrice = true; break; }
                } catch (e) {}
            }
            for (const selector of imageSelectors) {
                try {
                    const node = el.querySelector(selector);
                    if (node) { hasImage = true; break; }
                } catch (e) {}
            }
            if (hasPrice && hasImage) break;
        }

        let productLinks = 0;
        for (const selector of productLinkSelectors) {
            try {
                productLinks = Math.max(productLinks, document.querySelectorAll(selector).length);
            } catch (e) {}
        }

        const bodyText = ((document.body && (document.body.innerText || document.body.textContent)) || '').toLowerCase().slice(0, 12000);
        const serviceHits = serviceNeedles.filter((needle) => bodyText.includes(needle));

        let score = 0;
        if (best >= 8) score += 5;
        else if (best >= 4) score += 3;
        else if (best >= 1) score += 1;
        if (hasPrice) score += 2;
        if (hasImage) score += 2;
        if (productLinks >= 8) score += 4;
        else if (productLinks >= 4) score += 2;
        else if (productLinks >= 1) score += 1;
        let servicePenalty = Math.min(6, serviceHits.length * 2);
        if (productLinks >= 8 || best >= 4) servicePenalty = Math.max(0, servicePenalty - 4);
        else if (productLinks >= 4 || best >= 1) servicePenalty = Math.max(0, servicePenalty - 2);
        score -= servicePenalty;

        let classification = 'unknown';
        if (score >= 6 && (best >= 1 || productLinks >= 4)) classification = 'listing';
        else if (serviceHits.length >= 2 && score <= 2 && best === 0 && productLinks < 4) classification = 'service';

        return { score, classification, card_count: best, has_price: hasPrice, has_image: hasImage, product_links: productLinks, service_hits: serviceHits.slice(0, 8) };
    }
    """
    try:
        result = await page.evaluate(script)
        return result if isinstance(result, dict) else {}
    except Exception:
        return {}


async def _harvest_product_candidates(page, base_url: str, max_items: int) -> list[dict[str, Any]]:
    script = """
    (limit) => {
        const priceSelectors = ['[class*="price"]','[class*="Price"]','[class*="precio"]','[itemprop="price"]','[data-price]','.price','span.amount'];
        const imageSelectors = ['img[src]','img[data-src]','img[data-lazy-src]'];
        const linkSelectors = ['a[href*="/product/"]', 'a[href*="/products/"]', 'a[href*="/producto/"]', 'a[href*="-p"]'];
        const links = [];
        for (const selector of linkSelectors) {
            for (const el of Array.from(document.querySelectorAll(selector))) {
                links.push(el);
            }
        }
        const seen = new Set();
        const rows = [];
        for (const link of links) {
            const href = link.href || link.getAttribute('href') || '';
            if (!href || seen.has(href)) continue;
            seen.add(href);
            const container = link.closest('[data-test="mms-product-card"], [data-testid="mms-product-card"], [class*="mms-product"], [class*="product-card"], article[class*="product"], li[class*="product"], [data-product-id], .product') || link.parentElement || link;
            const name = (link.innerText || link.textContent || container.innerText || '').trim().split('\n').map((s) => s.trim()).filter(Boolean)[0] || '';
            let price = '';
            for (const selector of priceSelectors) {
                try {
                    const node = container.querySelector(selector);
                    if (node && (node.textContent || '').trim()) { price = (node.textContent || '').trim(); break; }
                } catch (e) {}
            }
            let image = '';
            for (const selector of imageSelectors) {
                try {
                    const node = container.querySelector(selector);
                    if (node) {
                        image = node.getAttribute('src') || node.getAttribute('data-src') || node.getAttribute('data-lazy-src') || '';
                        if (image) break;
                    }
                } catch (e) {}
            }
            rows.push({ name, price, image, href });
            if (rows.length >= limit) break;
        }
        return rows;
    }
    """
    try:
        rows = await page.evaluate(script, max_items)
    except Exception:
        rows = []
    productos: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        href = str(row.get("href") or "").strip()
        if href and not href.startswith("http"):
            href = urljoin(base_url, href)
        nombre = str(row.get("name") or "").strip()
        if not nombre or not href:
            continue
        productos.append(
            {
                "nombre": nombre,
                "precio": str(row.get("price") or "No disponible").strip() or "No disponible",
                "imagen": str(row.get("image") or "").strip(),
                "url": href,
            }
        )
    return productos


async def _locate_items(page, apartados: list[str]):
    fallback_apartados = [
        "[data-test='mms-product-card']",
        "[data-testid='mms-product-card']",
        "[class*='mms-product']",
        "[class*='product-card']",
        "[class*='ProductCard']",
        "article[class*='product']",
        "li[class*='product']",
        "[data-product-id]",
        ".product",
    ]
    selectors = [str(a).strip() for a in apartados if str(a).strip()]
    for fallback in fallback_apartados:
        if fallback not in selectors:
            selectors.append(fallback)

    for attempt in range(8):
        for apartado in selectors:
            try:
                items = page.locator(str(apartado))
                count = await items.count()
                if count > 0:
                    return items, count
            except Exception:
                continue
        try:
            await page.mouse.wheel(0, 1800)
            await page.wait_for_timeout(700)
        except Exception:
            pass
    return None, 0


async def _dismiss_common_cookies(page) -> None:
    labels = [
        "rechazar cookies", "rechazar todo", "rechazar todas", "denegar todo", "denegar",
        "solo necesarias", "solo las necesarias", "guardar preferencias",
        "aceptar cookies", "aceptar todo", "aceptar todas", "permitir todas",
        "reject all", "accept all", "allow all", "consentir", "entendido", "de acuerdo", "ok",
    ]
    script = """
    (labels) => {
        const nodes = Array.from(document.querySelectorAll('button, a, [role="button"], input[type="button"], input[type="submit"], [aria-label]'));
        for (const label of labels) {
            const found = nodes.find((node) => {
                const text = (node.innerText || node.textContent || node.value || node.getAttribute('aria-label') || '').trim().toLowerCase();
                return text && (text === label || text.includes(label));
            });
            if (found) {
                try { found.scrollIntoView({behavior: 'instant', block: 'center'}); } catch (e) {}
                found.click();
                return label;
            }
        }

        const overlays = Array.from(document.querySelectorAll('[id*="cookie" i], [class*="cookie" i], [id*="consent" i], [class*="consent" i], #onetrust-banner-sdk, .ot-sdk-container'));
        for (const overlay of overlays) {
            const action = overlay.querySelector('button, a, [role="button"], input[type="button"], input[type="submit"]');
            if (action) {
                action.click();
                return 'overlay-cookie-action';
            }
        }
        return null;
    }
    """
    try:
        clicked = await page.evaluate(script, labels)
        if clicked:
            await page.wait_for_timeout(1500)
    except Exception:
        pass


async def _click_load_more(page, selector: str | None) -> None:
    if not selector:
        return
    try:
        locator = page.locator(selector)
        for _ in range(8):
            if await locator.count() <= 0:
                break
            await locator.first.click(timeout=4000)
            await page.wait_for_timeout(1200)
    except Exception:
        pass


import subprocess
import re
import tempfile
import sys


def _ean_ok(valor: str) -> str:
    """Filtra EAN que no identifican el producto. Vacio si no sirve."""
    try:
        from app.ean_utils import normalizar_ean
    except Exception:
        try:
            from ean_utils import normalizar_ean
        except Exception:
            return str(valor or "").strip()
    return normalizar_ean(valor) or ""


def _primer_precio(texto: str) -> str:
    """Primer importe del texto, en formato canonico con punto decimal.

    El separador de MILES puede ser punto, coma o espacio segun el pais, asi que
    un grupo final de 3 digitos se trata como miles y no como decimales:
    "1.299 EUR" son mil doscientos noventa y nueve, no 1,299.
    (La version anterior hacia value.split()[0], que con "20 499,00 kr"
    devolvia "20".)
    """
    m = _re.search(r"\d[\d.,\s\u00a0]*\d|\d", str(texto or ""))
    if not m:
        return ""
    raw = _re.sub(r"[\s\u00a0]", "", m.group(0))
    ult_punto, ult_coma = raw.rfind("."), raw.rfind(",")
    corte = max(ult_punto, ult_coma)
    if corte == -1:
        return _re.sub(r"\D", "", raw)
    entero = _re.sub(r"\D", "", raw[:corte])
    decimal = _re.sub(r"\D", "", raw[corte + 1:])
    if len(decimal) == 3:          # separador de miles, no decimal
        return entero + decimal
    if not decimal:
        return entero
    return f"{entero}.{decimal}" if entero else decimal

def _apply_normalize_json(item: dict[str, Any], rules: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(rules, dict) or not rules:
        return item
        
    result = dict(item)
    for field, ops in rules.items():
        if field not in result:
            continue
        # La guia de KSD admite forma corta: "precio": "take_first_price" y
        # "nombre": ["strip", "collapse_spaces"]. Antes se ignoraban en silencio.
        ops_list = ops if isinstance(ops, list) else [ops]

        value = str(result[field] or "")
        for op_def in ops_list:
            if isinstance(op_def, str):
                op_def = {"op": op_def.strip().lower()}
            if not isinstance(op_def, dict):
                continue
            op = op_def.get("op")
            if op == "strip":
                value = value.strip()
            elif op == "collapse_spaces":
                value = re.sub(r"\s+", " ", value).strip()
            elif op == "remove_chars":
                chars = op_def.get("chars", "")
                for c in chars:
                    value = value.replace(c, "")
            elif op == "take_first_price":
                value = _primer_precio(value)
            elif op == "truncate":
                length = int(op_def.get("length", 255))
                if len(value) > length:
                    value = value[:length]
        
        result[field] = value
    return result

async def _execute_python_script(script_code: str, url: str) -> list[dict[str, Any]]:
    # Buscamos dependencias en la cabecera
    req_match = re.search(r"^#\s*requirements:\s*(.+)$", script_code, re.IGNORECASE | re.MULTILINE)
    if req_match:
        reqs = [r.strip() for r in req_match.group(1).split(",") if r.strip()]
        if reqs and os.getenv("KS_WORKER_PORTABLE") != "1":
            try:
                subprocess.check_call([sys.executable, "-m", "pip", "install"] + reqs)
            except Exception as e:
                print(f"[Worker] Error instalando dependencias {reqs}: {e}")
                
    # Guardamos en un temporal
    fd, path = tempfile.mkstemp(suffix=".py", prefix="ks_scraper_")
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(script_code)
            
        # Ejecutamos con timeout para que no se cuelgue si Playwright intenta descargar browsers
        import asyncio
        proc = await asyncio.create_subprocess_exec(
            sys.executable, path, url,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120.0)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            raise Exception("Script superó el timeout de 120s (posiblemente esperando descarga de navegador)")

        if proc.returncode != 0:
            stderr_text = stderr.decode('utf-8', errors='ignore')
            # Si Playwright no tiene el browser instalado, instalarlo y reintentar una vez
            if "Executable doesn't exist" in stderr_text and os.getenv("KS_WORKER_PORTABLE") == "1":
                print("[Worker] Playwright sin navegador, instalando Chromium (puede tardar unos minutos)...", flush=True)
                try:
                    async def _stream_install(module: str) -> None:
                        p = await asyncio.create_subprocess_exec(
                            sys.executable, "-m", module, "install", "chromium",
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.STDOUT,
                        )
                        while True:
                            line = await p.stdout.readline()
                            if not line:
                                break
                            print(f"[{module}] {line.decode('utf-8', errors='ignore').rstrip()}", flush=True)
                        await p.wait()

                    await asyncio.wait_for(_stream_install("playwright"), timeout=300.0)
                    try:
                        await asyncio.wait_for(_stream_install("patchright"), timeout=300.0)
                    except Exception:
                        pass
                    print("[Worker] Chromium instalado, reintentando scraping...", flush=True)
                    proc2 = await asyncio.create_subprocess_exec(
                        sys.executable, path, url,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE
                    )
                    stdout, stderr = await asyncio.wait_for(proc2.communicate(), timeout=120.0)
                    if proc2.returncode != 0:
                        raise Exception(f"Script falló con código {proc2.returncode}. Stderr: {stderr.decode('utf-8', errors='ignore')}")
                except asyncio.TimeoutError:
                    raise Exception("Timeout instalando o ejecutando Playwright tras instalar navegador")
            else:
                raise Exception(f"Script falló con código {proc.returncode}. Stderr: {stderr_text}")
            
        out_str = stdout.decode('utf-8', errors='ignore').strip()
        # Parse output as JSON
        try:
            # En caso de que el script imprima logs antes del JSON, buscamos el último array
            if "[\n" in out_str or "[{" in out_str:
                start_idx = out_str.find('[')
                if start_idx != -1:
                    out_str = out_str[start_idx:]
            
            data = json.loads(out_str)
            if not isinstance(data, list):
                return []
            return data
        except json.JSONDecodeError as je:
            raise Exception(f"La salida del script no es un JSON válido. Salida parcial: {out_str[:200]}...")
            
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


async def scrape_products_from_url(url: str) -> ScrapeResult:
    provider, plan, python_script, normalize_json_str = _fetch_remote_plan_for_url(url)

    dominio = (provider or urlparse(url).netloc.replace("www.", "")).strip()

    try:
        norm_rules = json.loads(normalize_json_str) if normalize_json_str.strip() else {}
    except Exception:
        norm_rules = {}

    # 0. Fase 0 — Scrapling (rápido, sin Playwright completo)
    # Scrapling usa Playwright síncrono internamente — debe correr en un thread
    # separado para no bloquear ni colisionar con el loop asyncio activo.
    try:
        import asyncio as _asyncio
        import concurrent.futures as _cf
        from app.scrapling_fase0 import intentar_scrapling
        _t0 = time.perf_counter()
        _mem0 = _mem_mb()
        loop = _asyncio.get_event_loop()
        with _cf.ThreadPoolExecutor(max_workers=1) as _pool:
            scrapling_result = await loop.run_in_executor(_pool, intentar_scrapling, url)
        _scrapling_ms = (time.perf_counter() - _t0) * 1000
        _scrapling_mem = _mem_mb() - _mem0
        if scrapling_result is not None:
            for p in scrapling_result:
                p.setdefault("proveedor", dominio)
            return ScrapeResult(
                productos=scrapling_result,
                fuente="scrapling_fase0",
                error=None,
                tiempo_ms=round(_scrapling_ms, 1),
                memoria_mb=round(_scrapling_mem, 2),
            )
    except Exception as _e:
        pass  # Scrapling no disponible o error inesperado → continuar

    # 1. Si hay un script de Python, ejecutarlo prioritariamente
    if python_script.strip():
        _t0 = time.perf_counter()
        _mem0 = _mem_mb()
        try:
            raw_productos = await _execute_python_script(python_script, url)
            _script_ms = (time.perf_counter() - _t0) * 1000
            _script_mem = _mem_mb() - _mem0
            productos_normalizados = []
            for p in raw_productos:
                p["proveedor"] = dominio
                productos_normalizados.append(_apply_normalize_json(p, norm_rules))
            return ScrapeResult(
                productos=productos_normalizados,
                fuente="python_script_custom",
                error=None,
                tiempo_ms=round(_script_ms, 1),
                memoria_mb=round(_script_mem, 2),
            )
        except Exception as e:
            _script_ms = (time.perf_counter() - _t0) * 1000
            return ScrapeResult(
                productos=[],
                fuente="python_script_custom",
                error=f"Error script Python: {e}",
                tiempo_ms=round(_script_ms, 1),
            )

    # 2. Flujo normal (Playwright + JSON selectors)
    _pw_t0 = time.perf_counter()
    _pw_mem0 = _mem_mb()
    plan_source = "playwright_plan_remote"
    if not plan:
        plan = _load_static_plan_for_url(url)
        plan_source = "playwright_plan_local"
    if not plan:
        plan = GENERIC_FALLBACK_PLAN
        plan_source = "playwright_plan_generic"

    selectores = plan.get("selectores") or {}
    apartados = plan.get("apartados") or []
    if isinstance(apartados, str):
        apartados = [apartados]

    nombre_sel = selectores.get("nombre")
    precio_sel = selectores.get("precio")
    imagen_sel = selectores.get("imagen")
    url_sel = selectores.get("url")
    click_mas = plan.get("click_mas")

    if not apartados or not nombre_sel or not precio_sel:
        return ScrapeResult(productos=[], fuente="playwright_plan", error="Plan incompleto (faltan apartados/nombre/precio)", tiempo_ms=round((time.perf_counter()-_pw_t0)*1000,1))

    precio_sels = _as_selector_list(precio_sel)

    async with _get_playwright_semaphore(), async_playwright() as p:
        session = await open_browser_session(p)
        page = session.page
        try:
            await page.goto(url, timeout=60000, wait_until="domcontentloaded")
            await _dismiss_common_cookies(page)
            await page.wait_for_timeout(1500)

            if bool(plan.get("scroll")):
                for _ in range(6):
                    await page.mouse.wheel(0, 2500)
                    await page.wait_for_timeout(800)

            await _click_load_more(page, str(click_mas) if click_mas else None)

            items, count = await _locate_items(page, [str(a) for a in apartados if a])
            
            raw_productos: list[dict[str, Any]] = []
            
            if count <= 0:
                page_info = await _classify_listing_page(page)
                harvested = await _harvest_product_candidates(page, url, int(os.getenv("KS_WORKER_MAX_ITEMS_PER_PAGE", "200") or "200"))
                if harvested:
                    page_eans = await _extract_ean_from_page(page)
                    page_ean_global = page_eans.get("__page__", "")
                    for item in harvested:
                        item["proveedor"] = dominio
                        if not item.get("ean"):
                            # El EAN del JSON-LD de pagina solo vale si la pagina
                            # describe UN producto. En un listado, repartirlo entre
                            # todos daba el mismo EAN a productos distintos (medido:
                            # 2.171 EAN compartidos por 4.515 productos; un EAN de
                            # pccomponentes.com estaba en 16 articulos diferentes).
                            _propio = _extract_ean_from_url(item.get("url", ""))
                            item["ean"] = _ean_ok(_propio or (page_ean_global if len(harvested) == 1 else ""))
                        raw_productos.append(item)
                    productos_normalizados = [_apply_normalize_json(rp, norm_rules) for rp in raw_productos]
                    return ScrapeResult(productos=productos_normalizados, fuente=f"{plan_source}_link_fallback", tiempo_ms=round((time.perf_counter()-_pw_t0)*1000,1), memoria_mb=round(_mem_mb()-_pw_mem0,2))

                classification = str(page_info.get("classification") or "unknown")
                service_hits = page_info.get("service_hits") or []
                if classification == "service":
                    return ScrapeResult(productos=[], fuente="playwright_plan", error=f"Pagina clasificada como servicio/no-listado: {', '.join(service_hits[:3])}", tiempo_ms=round((time.perf_counter()-_pw_t0)*1000,1))
                return ScrapeResult(productos=[], fuente="playwright_plan", error="No se detectaron apartados en la pagina", tiempo_ms=round((time.perf_counter()-_pw_t0)*1000,1))

            # Extraer EANs de JSON-LD de la página de listado (una sola vez)
            page_eans = await _extract_ean_from_page(page)
            page_ean_global = page_eans.get("__page__", "")

            max_items = int(os.getenv("KS_WORKER_MAX_ITEMS_PER_PAGE", "200") or "200")
            for i in range(min(count, max_items)):
                item = items.nth(i)

                nombre = await _extract_text(item, nombre_sel)
                if not nombre:
                    continue

                precio = ""
                for ps in precio_sels:
                    precio = await _extract_text(item, ps)
                    if precio:
                        break
                if not precio:
                    precio = "No disponible"

                imagen = ""
                if imagen_sel:
                    imagen = await _extract_attr(item, imagen_sel, "src")
                    if not imagen:
                        imagen = await _extract_attr(item, imagen_sel, "data-src")
                    if not imagen:
                        imagen = await _extract_attr(item, imagen_sel, "data-lazy-src")

                url_prod = ""
                if url_sel:
                    url_prod = await _extract_attr(item, url_sel, "href")

                if url_prod and not url_prod.startswith("http"):
                    url_prod = urljoin(url, url_prod)

                # EAN: primero el del propio producto (su URL); el del JSON-LD de
                # pagina solo si la pagina describe un unico producto (ver _ean_ok).
                _propio = _extract_ean_from_url(url_prod or "")
                ean = _ean_ok(_propio or (page_ean_global if count == 1 else ""))

                raw_productos.append(
                    {
                        "nombre": nombre,
                        "precio": precio,
                        "imagen": imagen,
                        "url": url_prod or url,
                        "ean": ean,
                        "proveedor": dominio,
                    }
                )

            productos_normalizados = [_apply_normalize_json(rp, norm_rules) for rp in raw_productos]
            return ScrapeResult(productos=productos_normalizados, fuente=plan_source, error=None, tiempo_ms=round((time.perf_counter()-_pw_t0)*1000,1), memoria_mb=round(_mem_mb()-_pw_mem0,2))
        except Exception as e:
            return ScrapeResult(productos=[], fuente=plan_source, error=str(e), tiempo_ms=round((time.perf_counter()-_pw_t0)*1000,1))
        finally:
            await session.close()
