import argparse
import asyncio
import csv
import json
import os
import re
from dataclasses import dataclass
from typing import Iterable, Optional
from urllib.parse import urljoin, urlparse, urlunparse, parse_qsl, urlencode

from playwright.async_api import async_playwright, Page

from app.links_manager import guardar_urls


DEFAULT_START_URL = "https://www.carrefour.es/supermercado/"
DEFAULT_STATE_PATH = os.path.join(os.path.dirname(__file__), "..", "urls", "carrefour_discovery_state.json")
DEFAULT_URLS_CSV = os.path.join(os.path.dirname(__file__), "..", "urls", "urls.csv")
DEFAULT_STORAGE_STATE = os.path.join(os.path.dirname(__file__), "..", "urls", "carrefour_storage_state.json")
DEFAULT_JSON_CAPTURE_PATH = os.path.join(os.path.dirname(__file__), "..", "urls", "discovery_json_endpoints.txt")
DEFAULT_HARVEST_PATH = os.path.join(os.path.dirname(__file__), "..", "urls", "discovery_harvest_urls.txt")


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)


ASSET_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".ico",
    ".css", ".js", ".map",
    ".pdf", ".zip", ".rar",
}


_URL_IN_TEXT_RE = re.compile(
    r"(https?://[^\s'\"<>]+|/[^\s'\"<>]+)",
    re.IGNORECASE,
)


def _normalize_url(raw_url: str, *, canonical_host: Optional[str] = None) -> Optional[str]:
    if not raw_url:
        return None

    raw_url = raw_url.strip()
    if raw_url.startswith("javascript:") or raw_url.startswith("mailto:") or raw_url.startswith("tel:"):
        return None

    parsed = urlparse(raw_url)
    if not parsed.scheme or not parsed.netloc:
        return None

    # Drop fragment
    parsed = parsed._replace(fragment="")

    # Filter tracking/pagination query params. Keep minimal stable URL.
    query_items = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=True):
        key = k.lower()
        if key.startswith("utm_"):
            continue
        if key in {"gclid", "fbclid"}:
            continue
        # Carrefour pagination/filters can explode; we explicitly drop common ones.
        if key in {"offset", "page", "pageindex", "p", "q", "sort"}:
            continue
        if key.startswith("ref"):
            continue
        query_items.append((k, v))

    parsed = parsed._replace(query=urlencode(query_items, doseq=True))

    # Normalize host (keep www, but optionally canonicalize to a chosen host)
    netloc = parsed.netloc.lower()
    if canonical_host:
        parsed = parsed._replace(netloc=canonical_host.lower())
    else:
        parsed = parsed._replace(netloc=netloc)

    # Remove trailing slash except root
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    parsed = parsed._replace(path=path)

    return urlunparse(parsed)


def _is_asset_url(url: str) -> bool:
    lower = url.lower()
    for ext in ASSET_EXTENSIONS:
        if lower.endswith(ext):
            return True
    return False


def _base_domain(host: str) -> str:
    host = (host or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _is_same_domain(url: str, allowed_domain: str) -> bool:
    try:
        host = _base_domain(urlparse(url).netloc)
        return host == _base_domain(allowed_domain)
    except Exception:
        return False


_PRODUCT_DETAIL_RE = re.compile(r"/R-[A-Za-z0-9_-]+")

# Generic product URL hints (best-effort, not site-specific).
_GENERIC_PRODUCT_PATH_HINTS = (
    "/product/",
    "/products/",
    "/producto/",
    "/productos/",
    "/p/",
    "/dp/",
    "/gp/",
    "/item/",
)


def _looks_like_product_detail(url: str) -> bool:
    # Carrefour supermarket product URLs frequently include /R-<id>
    path = urlparse(url).path
    if _PRODUCT_DETAIL_RE.search(path):
        return True
    # Generic fallback
    lower = path.lower()
    if any(h in lower for h in _GENERIC_PRODUCT_PATH_HINTS):
        return True
    return False


def _looks_like_section_url(url: str) -> bool:
    try:
        p = urlparse(url)
        path = (p.path or "").lower()

        # Only supermarket area
        if not path.startswith("/supermercado/"):
            return False

        # Ignore non-product informational areas
        if any(seg in path for seg in [
            "/supermercado/condiciones/",
            "/supermercado/servicios/",
            "/supermercado/ajax/",
            "/supermercado/mis-productos",
        ]):
            return False

        # Strong indicators of category/listing identifiers used by Carrefour
        if "/n-" in path or "/cat" in path or "/f-" in path:
            return True

        # Listing pages commonly end with /c or /g
        if path.endswith("/c") or path.endswith("/g"):
            return True

        return False
    except Exception:
        return False


async def _accept_cookies_if_present(page: Page) -> None:
    try:
        btn = await page.query_selector("button#onetrust-accept-btn-handler")
        if btn:
            await btn.click(timeout=1500)
            await page.wait_for_timeout(500)
    except Exception:
        return


async def _extract_links(page: Page) -> list[str]:
    hrefs: list[str] = await page.eval_on_selector_all(
        "a[href]",
        "els => els.map(e => e.getAttribute('href')).filter(Boolean)",
    )

    abs_urls: list[str] = []
    base = page.url
    for href in hrefs:
        try:
            abs_urls.append(urljoin(base, href))
        except Exception:
            continue
    return abs_urls


async def _extract_urls_from_html_text(page: Page) -> list[str]:
    """Extract URLs from raw HTML (scripts/JSON often contain navigation URLs)."""
    try:
        html = await page.content()
        if not html:
            return []
        matches = _URL_IN_TEXT_RE.findall(html)
        if not matches:
            return []

        base = page.url
        out: list[str] = []
        for m in matches:
            if not m:
                continue
            if m.startswith("/"):
                out.append(urljoin(base, m))
            elif m.startswith("http://") or m.startswith("https://"):
                out.append(m)
        return out
    except Exception:
        return []


def _extract_urls_from_text_blob(text: str, base_url: str) -> list[str]:
    if not text:
        return []
    matches = _URL_IN_TEXT_RE.findall(text)
    if not matches:
        return []
    out: list[str] = []
    for m in matches:
        if not m:
            continue
        if m.startswith("/"):
            out.append(urljoin(base_url, m))
        elif m.startswith("http://") or m.startswith("https://"):
            out.append(m)
    return out


async def _expand_menus(page: Page, verbose: bool) -> None:
    """Best-effort clicks to reveal hidden category links without intentionally navigating away."""
    candidates = [
        "button:has-text('Ver todas')",
        "a:has-text('Ver todas')",
        "button:has-text('Ver todo')",
        "button:has-text('Categor')",
        "button[aria-expanded='false']",
    ]

    for sel in candidates:
        try:
            loc = page.locator(sel)
            count = await loc.count()
        except Exception:
            continue

        # Limit how many we poke.
        for i in range(min(count, 8)):
            try:
                before = page.url
                await loc.nth(i).click(timeout=1200)
                await page.wait_for_timeout(400)
                after = page.url
                if verbose and after != before:
                    print(f"[DISCOVERY] Click navegó ({before} -> {after}); intentando volver")
                if after != before:
                    try:
                        await page.go_back(timeout=8000, wait_until="domcontentloaded")
                        await page.wait_for_timeout(300)
                    except Exception:
                        pass
            except Exception:
                continue


async def _is_listing_page(page: Page, listing_selectors: list[str]) -> bool:
    try:
        for sel in listing_selectors:
            if not sel:
                continue
            els = await page.query_selector_all(sel)
            if els and len(els) > 0:
                return True
        return False
    except Exception:
        return False


async def _count_productish_links(page: Page) -> int:
    """Heuristic: count links that look like product detail pages."""
    try:
        hrefs: list[str] = await page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => e.getAttribute('href')).filter(Boolean)",
        )
        if not hrefs:
            return 0

        base = page.url
        count = 0
        for href in hrefs:
            try:
                abs_url = urljoin(base, href)
            except Exception:
                continue
            if _looks_like_product_detail(abs_url):
                count += 1
        return count
    except Exception:
        return 0


async def _has_jsonld_product_or_itemlist(page: Page) -> bool:
    """Detect Product/ItemList in JSON-LD (very common on ecommerce)."""
    try:
        blobs: list[str] = await page.eval_on_selector_all(
            "script[type='application/ld+json']",
            "els => els.map(e => e.textContent || '').filter(Boolean)",
        )
        if not blobs:
            return False
        for b in blobs[:20]:
            low = b.lower()
            if '"@type"' in low and ('product' in low or 'itemlist' in low):
                return True
        return False
    except Exception:
        return False


def _looks_like_blocked(page_title: str, page_url: str, body_snippet: str) -> bool:
    blob = f"{page_title}\n{page_url}\n{body_snippet}".lower()
    needles = [
        "access denied",
        "pardon our interruption",
        "are you a robot",
        "captcha",
        "incapsula",
        "cloudflare",
        "attention required",
        "blocked",
    ]
    return any(n in blob for n in needles)


@dataclass
class CrawlState:
    queue: list[tuple[str, int]]
    visited: set[str]
    listing_pages: set[str]


def _load_state(path: str) -> Optional[CrawlState]:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        queue = [(u, int(d)) for u, d in data.get("queue", [])]
        visited = set(data.get("visited", []))
        listing = set(data.get("listing_pages", []))
        return CrawlState(queue=queue, visited=visited, listing_pages=listing)
    except Exception:
        return None


def _save_state(path: str, state: CrawlState) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    data = {
        "queue": state.queue,
        "visited": sorted(state.visited),
        "listing_pages": sorted(state.listing_pages),
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _iter_new_links(
    links: Iterable[str],
    *,
    allowed_domain: str,
    canonical_host: str,
) -> list[str]:
    out: list[str] = []
    for raw in links:
        normalized = _normalize_url(raw, canonical_host=canonical_host)
        if not normalized:
            continue
        if _is_asset_url(normalized):
            continue
        if not _is_same_domain(normalized, allowed_domain):
            continue
        if _looks_like_product_detail(normalized):
            continue
        out.append(normalized)
    return out


async def discover_carrefour_sections(
    *,
    start_url: str = DEFAULT_START_URL,
    max_visits: int = 300,
    max_depth: int = 5,
    state_path: str = DEFAULT_STATE_PATH,
    resume: bool = True,
    headless: bool = False,
    slow_ms: int = 100,
    save_every: int = 10,
    verbose: bool = False,
    listing_selectors: Optional[list[str]] = None,
    storage_state_path: Optional[str] = None,
    pause_on_block: bool = False,
    seed_home: bool = False,
    capture_json_endpoints: bool = False,
    json_capture_path: str = DEFAULT_JSON_CAPTURE_PATH,
    harvest_network_urls: bool = True,
    harvest_output_path: str = DEFAULT_HARVEST_PATH,
    expand_menus: bool = True,
    settle_ms: int = 2000,
    seed_urls: Optional[list[str]] = None,
    visit_section_urls: bool = False,
) -> set[str]:
    # Canonicalize to www.<base_domain> to avoid Cloudflare differences between hostnames.
    tmp = _normalize_url(start_url)
    if not tmp:
        raise ValueError(f"start_url inválida: {start_url}")
    base = _base_domain(urlparse(tmp).netloc)
    canonical_host = f"www.{base}" if base else urlparse(tmp).netloc

    start_norm = _normalize_url(start_url, canonical_host=canonical_host)
    if not start_norm:
        raise ValueError(f"start_url inválida: {start_url}")

    allowed_domain = urlparse(start_norm).netloc.lower()

    # Prefer selectors from static plan (carrefour: .product-card). Add a few safe fallbacks.
    selectors = listing_selectors or [
        ".product-card",
        ".product",
        ".product-item",
        ".product-list__item",
        "[data-testid*='product']",
        "[class*='product-card']",
        "article:has(a[href*='/R-'])",
    ]

    state = _load_state(state_path) if resume else None
    if state is None:
        # Seed the requested start URL (optionally also the home page).
        seeds: list[str] = [start_norm]

        # Additional seeds provided by user.
        if seed_urls:
            for su in seed_urls:
                nu = _normalize_url(su, canonical_host=canonical_host)
                if nu and nu not in seeds:
                    seeds.append(nu)

        if seed_home:
            home = _normalize_url(f"https://{canonical_host}/", canonical_host=canonical_host)
            if home and home not in seeds:
                seeds.append(home)
        state = CrawlState(queue=[(u, 0) for u in seeds], visited=set(), listing_pages=set())

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless, slow_mo=slow_ms)

        state_path = storage_state_path
        if state_path and os.path.exists(state_path):
            if verbose:
                print(f"[DISCOVERY] Cargando storage_state: {state_path}")

        context = await browser.new_context(
            locale="es-ES",
            user_agent=DEFAULT_USER_AGENT,
            viewport={"width": 1365, "height": 900},
            extra_http_headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
                "Upgrade-Insecure-Requests": "1",
            },
            storage_state=state_path if (state_path and os.path.exists(state_path)) else None,
        )

                # Match the scraper's stealth-ish tweaks as closely as possible.
        await context.add_init_script(
            """
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                        Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
                        Object.defineProperty(navigator, 'languages', { get: () => ['es-ES', 'es'] });
                        Object.defineProperty(navigator, 'platform', { get: () => 'Win32' });
                        Object.defineProperty(navigator, 'vendor', { get: () => 'Google Inc.' });
                        window.chrome = { runtime: {} };

                        // WebGL fingerprint similar to the existing scraper
                        const getParameter = WebGLRenderingContext.prototype.getParameter;
                        WebGLRenderingContext.prototype.getParameter = function(parameter) {
                            if (parameter === 37445) return 'Intel Inc.';
                            if (parameter === 37446) return 'Intel Iris OpenGL Engine';
                            return getParameter.call(this, parameter);
                        };

                        // AudioContext touch (optional)
                        try {
                            const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
                            const oscillator = audioCtx.createOscillator();
                            oscillator.frequency.value = 440;
                            oscillator.start(0);
                        } catch (e) {}
            """
        )

        page = await context.new_page()

        captured_json_urls: set[str] = set()
        harvested_urls: set[str] = set()

        def _harvest_text(text: str, base: str) -> None:
            if not text:
                return
            for u in _extract_urls_from_text_blob(text, base):
                nu = _normalize_url(u, canonical_host=canonical_host)
                if not nu:
                    continue
                if _is_asset_url(nu):
                    continue
                if not _is_same_domain(nu, allowed_domain):
                    continue
                harvested_urls.add(nu)

                # If it looks like a Carrefour supermarket section, store it directly.
                if _base_domain(allowed_domain) == "carrefour.es" and _looks_like_section_url(nu):
                    state.listing_pages.add(nu)
        if capture_json_endpoints or harvest_network_urls:
            async def _on_response(resp):
                try:
                    if resp.status != 200:
                        return

                    url = resp.url
                    if not url:
                        return

                    ct = (resp.headers.get("content-type") or "").lower()

                    if capture_json_endpoints and ("application/json" in ct or "+json" in ct):
                        captured_json_urls.add(url)

                    if harvest_network_urls:
                        # Only harvest same-site textual responses; avoid huge binaries.
                        if any(x in ct for x in ["text/html", "application/json", "+json", "javascript", "text/plain"]):
                            try:
                                body = await resp.body()
                                if body and len(body) <= 2_000_000:
                                    text = body.decode("utf-8", errors="ignore")
                                    _harvest_text(text, base=page.url)
                            except Exception:
                                pass
                except Exception:
                    return

            page.on("response", _on_response)

        visits = 0
        unlimited_visits = max_visits is None or int(max_visits) <= 0
        unlimited_depth = max_depth is None or int(max_depth) <= 0

        while state.queue and (unlimited_visits or visits < max_visits):
            current_url, depth = state.queue.pop(0)
            if current_url in state.visited:
                continue
            if (not unlimited_depth) and depth > max_depth:
                continue

            state.visited.add(current_url)
            visits += 1

            # Carrefour shortcut: many category/listing URLs are Cloudflare-blocked when loaded directly.
            # If the URL already *looks* like a supermarket section, record it but avoid navigating to it.
            if (not visit_section_urls) and _base_domain(allowed_domain) == "carrefour.es" and _looks_like_section_url(current_url):
                state.listing_pages.add(current_url)
                if verbose:
                    print(f"[DISCOVERY] Skip navegar (sección detectada por URL): {current_url}")
                if visits % save_every == 0:
                    _save_state(state_path, state)
                continue

            if verbose:
                print(f"[DISCOVERY] Visit {visits}/{max_visits} depth={depth}: {current_url}")

            try:
                resp = await page.goto(current_url, timeout=60000, wait_until="domcontentloaded")
                try:
                    await page.wait_for_load_state("networkidle", timeout=5000)
                except Exception:
                    pass
                await _accept_cookies_if_present(page)
                await page.wait_for_timeout(900)

                if expand_menus:
                    await _expand_menus(page, verbose=verbose)

                # Similar to the product scraper: a bit of irregular scrolling can help dynamic pages.
                try:
                    loops = 6 if harvest_network_urls else 4
                    for i in range(loops):
                        scroll_y = 250 + (i * 140)
                        await page.mouse.wheel(0, scroll_y)
                        await page.wait_for_timeout(250)
                except Exception:
                    pass

                # Give time for late XHRs to arrive (helps harvesting category data).
                if settle_ms and settle_ms > 0:
                    await page.wait_for_timeout(int(settle_ms))

                # After interaction/scroll, harvest again from HTML.
                try:
                    _harvest_text(await page.content(), base=page.url)
                except Exception:
                    pass

                if verbose:
                    status = resp.status if resp else None
                    print(f"[DISCOVERY] Loaded status={status} url={page.url}")
            except Exception:
                if visits % save_every == 0:
                    _save_state(state_path, state)
                continue

            try:
                # If blocked, don't trust link extraction too much; still continue crawl.
                try:
                    title = await page.title()
                    body = (await page.text_content("body")) or ""
                    if _looks_like_blocked(title, page.url, body[:2000]):
                        if verbose:
                            print(f"[DISCOVERY] Posible bloqueo/CAPTCHA en: {page.url} (title={title!r})")

                        if pause_on_block:
                            if headless:
                                print("[DISCOVERY] Bloqueo detectado, pero estás en headless. Usa --headful --pause-on-block para resolverlo.")
                            else:
                                print("[DISCOVERY] Resuelve el challenge/captcha en el navegador y pulsa ENTER para continuar...")
                                await asyncio.to_thread(input, "")
                                # Re-check after user interaction
                                try:
                                    await page.wait_for_load_state("networkidle", timeout=10000)
                                except Exception:
                                    pass
                except Exception:
                    pass

                is_listing = await _is_listing_page(page, selectors)
                if not is_listing:
                    productish = await _count_productish_links(page)
                    if productish >= 12:
                        is_listing = True
                if not is_listing:
                    if await _has_jsonld_product_or_itemlist(page):
                        is_listing = True

                if is_listing:
                    state.listing_pages.add(_normalize_url(page.url, canonical_host=canonical_host) or current_url)
            except Exception:
                pass

            try:
                links = await _extract_links(page)
                # Also harvest URLs embedded in scripts/JSON.
                links.extend(await _extract_urls_from_html_text(page))
                new_links = _iter_new_links(
                    links,
                    allowed_domain=allowed_domain,
                    canonical_host=canonical_host,
                )

                if verbose:
                    try:
                        total_links = len(new_links)
                        section_matches = sum(1 for u in new_links if _looks_like_section_url(u))
                        print(f"[DISCOVERY] Links internos={total_links} secciones_por_url={section_matches}")
                    except Exception:
                        pass

                # Site-specific shortcut: on Carrefour, many sections can be discovered by URL shape.
                # This avoids needing to load each category page (which may be Cloudflare-blocked).
                if _base_domain(allowed_domain) == "carrefour.es":
                    for u in new_links:
                        if _looks_like_section_url(u):
                            state.listing_pages.add(u)

                for u in new_links:
                    if u not in state.visited:
                        if (not visit_section_urls) and _base_domain(allowed_domain) == "carrefour.es" and _looks_like_section_url(u):
                            # Don't enqueue: keep the crawler on accessible hub pages.
                            continue
                        state.queue.append((u, depth + 1))
            except Exception:
                pass

            if visits % save_every == 0:
                _save_state(state_path, state)

        # Persist cookies/session so next runs can be headless and still pass anti-bot.
        if state_path:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(state_path)), exist_ok=True)
                await context.storage_state(path=state_path)
                if verbose:
                    print(f"[DISCOVERY] Guardado storage_state: {state_path}")
            except Exception:
                pass

        await browser.close()

    if capture_json_endpoints and captured_json_urls:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(json_capture_path)), exist_ok=True)
            with open(json_capture_path, "w", encoding="utf-8") as f:
                for u in sorted(captured_json_urls):
                    f.write(u + "\n")
            if verbose:
                print(f"[DISCOVERY] Capturados {len(captured_json_urls)} endpoints JSON en: {json_capture_path}")
        except Exception:
            pass

    if harvest_network_urls and harvested_urls:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(harvest_output_path)), exist_ok=True)
            with open(harvest_output_path, "w", encoding="utf-8") as f:
                for u in sorted(harvested_urls):
                    f.write(u + "\n")
            if verbose:
                print(f"[DISCOVERY] Harvest URLs={len(harvested_urls)} en: {harvest_output_path}")
        except Exception:
            pass

    _save_state(state_path, state)
    return state.listing_pages


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Descubre secciones/listados (páginas donde hay productos) en una web y guarda sus URLs en app/urls/urls.csv. "
            "No pagina dentro de cada sección: solo añade la URL base detectada."
        )
    )
    parser.add_argument("--start-url", default=DEFAULT_START_URL)
    parser.add_argument("--max-visits", type=int, default=300, help="0 = sin límite práctico (usa estado+resume).")
    parser.add_argument("--max-depth", type=int, default=5, help="0 = sin límite de profundidad.")
    parser.add_argument("--state", default=DEFAULT_STATE_PATH)
    parser.add_argument("--no-resume", action="store_true")
    # Default is headful to reduce Cloudflare blocks (matches existing Carrefour scraper behavior).
    parser.add_argument("--headless", action="store_true", help="Run headless (may trigger Cloudflare).")
    parser.add_argument("--headful", action="store_true", help="Force headful (default).")
    parser.add_argument("--slow-ms", type=int, default=100)
    parser.add_argument("--save-every", type=int, default=10)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--descripcion", default="Carrefour: sección detectada (sin paginar)")
    parser.add_argument("--urls-csv", default=DEFAULT_URLS_CSV)
    parser.add_argument("--storage-state", default=DEFAULT_STORAGE_STATE)
    parser.add_argument(
        "--pause-on-block",
        action="store_true",
        help="If Cloudflare/CAPTCHA is detected (headful), pause to let you solve it and then continue crawling.",
    )
    parser.add_argument(
        "--seed-home",
        action="store_true",
        help="Also crawl the homepage (may trigger Cloudflare; off by default).",
    )
    parser.add_argument("--capture-json", action="store_true", help="Captura endpoints JSON (XHR) y los guarda en app/urls/discovery_json_endpoints.txt")
    parser.add_argument("--json-capture-path", default=DEFAULT_JSON_CAPTURE_PATH)
    parser.add_argument("--harvest-network", action="store_true", help="Escanea respuestas XHR/HTML/JSON para encontrar URLs adicionales")
    parser.add_argument("--harvest-output", default=DEFAULT_HARVEST_PATH)
    parser.add_argument("--no-expand-menus", action="store_true", help="No clicar/expandir menús en la página")
    parser.add_argument("--settle-ms", type=int, default=2000, help="Espera extra tras scroll/clicks para que lleguen XHRs")
    parser.add_argument("--seed-url", action="append", default=None, help="Añade URL(s) semilla extra (puede repetirse)")
    parser.add_argument(
        "--visit-section-urls",
        action="store_true",
        help="En Carrefour: visita también las URLs de sección detectadas por patrón (puede disparar Cloudflare; por defecto NO se visitan).",
    )
    parser.add_argument(
        "--seed-from-urls-csv",
        action="store_true",
        help="Usa también como semillas todas las URLs existentes en urls.csv (filtradas por dominio del start-url)",
    )
    parser.add_argument(
        "--seed-csv-limit",
        type=int,
        default=0,
        help="Límite de seeds leídas desde urls.csv (0 = sin límite)",
    )
    parser.add_argument(
        "--listing-selector",
        action="append",
        default=None,
        help="CSS selector(s) to detect listing pages. Can be passed multiple times.",
    )

    args = parser.parse_args()

    # Compute canonical host used by this run (must match crawler canonicalization)
    tmp = _normalize_url(args.start_url)
    canonical_host = None
    if tmp:
        base = _base_domain(urlparse(tmp).netloc)
        canonical_host = f"www.{base}" if base else urlparse(tmp).netloc

    seed_urls: list[str] = []
    seed_seen: set[str] = set()

    # If start URL is not the site root, restrict CSV seeds to the same first path segment.
    # This avoids seeding unrelated (and often Cloudflare-blocked) verticals when starting at /supermercado.
    seed_path_prefix: str = "/"
    if tmp:
        start_path = (urlparse(tmp).path or "/").strip()
        if start_path and start_path != "/":
            parts = [p for p in start_path.split("/") if p]
            if parts:
                seed_path_prefix = f"/{parts[0]}"

    # Manual seeds
    if args.seed_url:
        for u in args.seed_url:
            nu = _normalize_url(u, canonical_host=canonical_host) if canonical_host else _normalize_url(u)
            if not nu:
                continue
            if nu in seed_seen:
                continue
            seed_seen.add(nu)
            seed_urls.append(nu)

    # Seeds from urls.csv
    if args.seed_from_urls_csv:
        try:
            if os.path.exists(args.urls_csv):
                with open(args.urls_csv, "r", encoding="utf-8", newline="") as f:
                    reader = csv.reader(f)
                    for row in reader:
                        if not row:
                            continue
                        u = (row[0] or "").strip()
                        if not u:
                            continue
                        nu = _normalize_url(u, canonical_host=canonical_host) if canonical_host else _normalize_url(u)
                        if not nu:
                            continue
                        # only same site
                        if tmp and not _is_same_domain(nu, urlparse(tmp).netloc):
                            continue
                        # Restrict to same first path segment when start-url isn't root.
                        if seed_path_prefix != "/":
                            p = urlparse(nu).path or ""
                            if p != seed_path_prefix and not p.startswith(seed_path_prefix + "/"):
                                continue
                        if nu in seed_seen:
                            continue
                        seed_seen.add(nu)
                        seed_urls.append(nu)
                        if args.seed_csv_limit and args.seed_csv_limit > 0 and len(seed_urls) >= args.seed_csv_limit:
                            break
        except Exception:
            pass

    listing_pages = asyncio.run(
        discover_carrefour_sections(
            start_url=args.start_url,
            max_visits=args.max_visits,
            max_depth=args.max_depth,
            state_path=args.state,
            resume=not args.no_resume,
            headless=(False if args.headful else args.headless),
            slow_ms=args.slow_ms,
            save_every=args.save_every,
            verbose=args.verbose,
            listing_selectors=args.listing_selector,
            storage_state_path=args.storage_state,
            pause_on_block=args.pause_on_block,
            seed_home=args.seed_home,
            capture_json_endpoints=args.capture_json,
            json_capture_path=args.json_capture_path,
            harvest_network_urls=bool(args.harvest_network),
            harvest_output_path=args.harvest_output,
            expand_menus=not bool(args.no_expand_menus),
            settle_ms=args.settle_ms,
            seed_urls=seed_urls if seed_urls else None,
            visit_section_urls=bool(args.visit_section_urls),
        )
    )

    urls_sorted = sorted(listing_pages)
    print(f"[DISCOVERY] Se detectaron {len(urls_sorted)} secciones con productos")

    if args.dry_run:
        for u in urls_sorted[:50]:
            print(u)
        if len(urls_sorted) > 50:
            print(f"... ({len(urls_sorted) - 50} más)")
        return

    if urls_sorted:
        existing: set[str] = set()
        try:
            if os.path.exists(args.urls_csv):
                with open(args.urls_csv, "r", encoding="utf-8", newline="") as f:
                    reader = csv.reader(f)
                    for row in reader:
                        if not row:
                            continue
                        url = (row[0] or "").strip()
                        norm = _normalize_url(url, canonical_host=canonical_host) if canonical_host else _normalize_url(url)
                        if norm:
                            existing.add(norm)
        except Exception:
            existing = set()

        to_add = [u for u in urls_sorted if u not in existing]
        print(f"[DISCOVERY] Nuevas (no repetidas): {len(to_add)}")
        if to_add:
            n = guardar_urls(to_add, descripcion=args.descripcion)
            print(f"[DISCOVERY] Guardadas {n} URLs en urls.csv")


if __name__ == "__main__":
    main()
