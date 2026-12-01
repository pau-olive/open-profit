"""
Scrapling fase 0 para Amazon — reemplaza curl_cffi como primera pasada.

Usa AsyncStealthySession (API async, compatible con el event loop del backend)
para extraer precio, nombre, BSR y devolver un PriceResult.

Selectores iguales que Playwright, con #buybox span.a-offscreen excluido
(demasiado genérico — mezcla precio real con RRP y otros sellers).

Devuelve None si Scrapling falla o no extrae precio, para que price_checker.py
continúe con Playwright.
"""
from __future__ import annotations

import logging
import re
import time

log = logging.getLogger(__name__)

_PRICE_SELECTORS = [
    ".priceToPay span.a-offscreen",
    ".apex-pricetopay-value span.a-offscreen",
    "#corePriceDisplay_desktop_feature_div .priceToPay span.a-offscreen",
    "#apex_offerDisplay_desktop .priceToPay span.a-offscreen",
    "#corePrice_feature_div .priceToPay span.a-offscreen",
    "#twister-plus-hero-quick-promotions .priceToPay span.a-offscreen",
    "#price_feature_div .priceToPay span.a-offscreen",
    "#apex_offerDisplay_desktop span.a-offscreen",
    # "#buybox span.a-offscreen" ← excluido: mezcla precio real con RRP y otros sellers
    "#corePrice_feature_div span.a-offscreen",
    "#priceblock_ourprice",
    "#priceblock_dealprice",
]

_AMAZON_NOT_FOUND = [
    "buscas algo", "no corresponde a una página válida",
    "szukasz czegoś", "suchen sie etwas", "vous cherchez quelque chose",
    "zoekt u iets", "letar du efter något", "looking for something",
    "the web address you entered",
]

_UNAVAILABLE = [
    "no disponible", "currently unavailable", "not available",
    "agotado", "out of stock", "nicht verfügbar",
    "pas disponible", "niet beschikbaar", "niedostępny", "inte tillgänglig",
]


def _scrapling_ok() -> bool:
    try:
        import scrapling  # noqa: F401
        return True
    except ImportError:
        return False


def _parse_price(text: str | None) -> float:
    if not text:
        return 0.0
    raw = re.sub(r"[€£$zł]|EUR|GBP|PLN|SEK|TRY|kr\b", "", str(text).replace("\xa0", " ")).strip()
    m = re.search(r"(\d[\d\s\.,]*\d|\d)", raw)
    if not m:
        return 0.0
    num = m.group(0).replace(" ", "")
    lc, ld = num.rfind(","), num.rfind(".")
    if lc > 0 and ld > 0:
        num = num.replace(".", "").replace(",", ".") if lc > ld else num.replace(",", "")
    elif lc > 0 and ld < 0:
        num = num.replace(",", ".")
    num = "".join(c for c in num if c.isdigit() or c == ".")
    if num.count(".") > 1:
        p = num.split(".")
        num = ".".join(p[:-1]) + "." + p[-1]
    try:
        v = float(num)
        return v if v > 0 else 0.0
    except Exception:
        return 0.0


def _parse_bsr(text: str) -> int | None:
    m = re.search(r"[\d][\d\.\,\s]*", text.replace("\xa0", " "))
    if not m:
        return None
    raw = m.group(0).strip().replace(".", "").replace(",", "").replace(" ", "")
    try:
        v = int(raw)
        return v if v > 0 else None
    except Exception:
        return None


def _parse_bsr_cat(text: str) -> str | None:
    m = re.search(
        r"(?:N[º.°]+|nº|#)\s*[\d][\d.,\s]*\s+(?:en|in)\s+([^(\n#]+)",
        text, re.IGNORECASE,
    )
    if m:
        cat = re.split(r"[\(\n\r]", m.group(1).strip())[0].strip()
        return cat[:200] if cat else None
    return None


def _extract(page) -> dict:
    precio = 0.0

    for sel in _PRICE_SELECTORS:
        try:
            for el in page.css(sel)[:3]:
                v = _parse_price(el.text)
                if v > 0:
                    precio = v
                    break
        except Exception:
            pass
        if precio > 0:
            break

    # Fallback whole/fraction
    if precio == 0.0:
        try:
            whole = page.css(".priceToPay span.a-price-whole")
            frac = page.css(".priceToPay span.a-price-fraction")
            if whole:
                wd = re.sub(r"\D", "", whole[0].text or "")
                fd = re.sub(r"\D", "", frac[0].text or "")[:2] if frac else "00"
                if wd:
                    precio = _parse_price(f"{wd}.{fd or '00'}")
        except Exception:
            pass

    # Fallback regex HTML
    if precio == 0.0:
        try:
            html = page.html_content or ""
            # Formato normal: 16,99€ o 16.99 EUR
            matches = re.findall(r"(\d{1,6}[.,]\d{2})\s*(?:€|EUR)", html)
            # Formato con 1 decimal o sin decimales: €16.0 o €16 (en JSON embebido)
            matches += re.findall(r"(?:€|EUR)\s*(\d{1,6}(?:[.,]\d{1,2})?)\b", html)
            valid = [_parse_price(m) for m in matches if _parse_price(m) >= 2.0]
            if valid:
                from collections import Counter
                precio = Counter(valid).most_common(1)[0][0]
        except Exception:
            pass

    nombre = ""
    try:
        for sel in ["#productTitle", "#title span"]:
            els = page.css(sel)
            if els:
                nombre = (els[0].text or "").strip()
                if nombre:
                    break
    except Exception:
        pass

    html = ""
    try:
        html = page.html_content or ""
    except Exception:
        html = ""

    # BSR: recopilar TODAS las clasificaciones (DOM + regex HTML) y quedarse con la
    # categoría RAÍZ (mayor rank). Coger la primera (subcategoría hoja) sobreestimaba
    # las ventas porque el BSR no es comparable entre categorías.
    bsr = None
    bsr_cat = None
    _entries: list[tuple[int, str]] = []
    try:
        for sel in [
            "#detailBulletsWrapper_feature_div li", "#detailBullets_feature_div li",
            "#productDetails_detailBullets_sections1 tr", "#SalesRank", ".a-list-item",
        ]:
            for el in page.css(sel):
                txt = el.text or ""
                if re.search(r"N[º.°]\s*[\d]|#\s*[\d]|Best Sellers|Clasificaci|Rang|più venduti|meistverkauft", txt, re.IGNORECASE):
                    for parte in re.split(r"#|\n", txt):
                        b = _parse_bsr(parte)
                        c = _parse_bsr_cat(parte)
                        if b and c:
                            _entries.append((b, c))
    except Exception:
        pass
    # Regex sobre HTML crudo: la sección BSR se carga al hacer scroll y el motor css
    # de Scrapling queda obsoleto tras el page_action, pero html_content sí la tiene.
    # La categoría suele ir DENTRO de un <a> ("nº1.031 en <a>Fundas...</a>").
    try:
        for raw_num, raw_cat in re.findall(
            r'(?:n[º°]\.?|n\.º|#|nr\.?|rang)\s*([\d][\d.,\s]*?)\s+(?:en|in)\s+(?:<a\b[^>]*>)?\s*([^<(\n]{2,80})',
            html, re.IGNORECASE,
        ):
            try:
                b = int(raw_num.replace(".", "").replace(",", "").replace("\xa0", "").replace(" ", "").strip())
                cat = re.sub(r"\s+", " ", raw_cat).strip()
                if b > 0 and cat:
                    _entries.append((b, cat[:200]))
            except Exception:
                pass
    except Exception:
        pass
    if _entries:
        # Mayor rank = categoría con más productos = raíz.
        bsr, bsr_cat = max(_entries, key=lambda e: e[0])

    # Badge "X+ comprado el mes pasado" — la señal MÁS fiable (dato real Amazon).
    # Antes Scrapling NO lo extraía → solo 0,4% de productos lo tenían.
    badge = None
    try:
        for el in page.css(
            "#social-proofing-faceout-title-tk_bought, [id*='bought'], .social-proofing-faceout-title"
        ):
            txt = (el.text or "").strip()
            if re.search(r"comprad|bought", txt, re.IGNORECASE):
                m = re.search(r"([\d]+)\s*([kKmM])?\+", txt)
                if m:
                    n = int(m.group(1)); suf = (m.group(2) or "").lower()
                    badge = n * 1000 if suf == "k" else (n * 1000000 if suf == "m" else n)
                    break
        if badge is None:
            mb = re.search(r"([\d]+)\s*([kKmM])?\+?\s*(?:comprad[oa]s?|bought)", html, re.IGNORECASE)
            if mb:
                n = int(mb.group(1)); suf = (mb.group(2) or "").lower()
                badge = n * 1000 if suf == "k" else (n * 1000000 if suf == "m" else n)
    except Exception:
        pass

    # Nº de reseñas
    reseñas = None
    try:
        for sel in ["#acrCustomerReviewText", "[data-hook='total-review-count']"]:
            els = page.css(sel)
            if els:
                m = re.search(r"([\d][\d.,\s]*)", els[0].text or "")
                if m:
                    reseñas = int(m.group(1).replace(".", "").replace(",", "").replace(" ", ""))
                    break
    except Exception:
        pass

    # Badge "#1 más vendido"
    is_bs = False
    try:
        is_bs = bool(re.search(r"[Ee]l\s+n[.º°]+\s*1\s+más vendido|#1\s+best\s*seller", html, re.IGNORECASE))
    except Exception:
        pass

    # Variaciones del listado padre (el BSR agrega ventas de todas las variantes).
    num_variaciones = None
    try:
        mdv = re.search(r'"dimensionValuesDisplayData"\s*:\s*\{(.*?)\}', html, re.DOTALL)
        if mdv:
            n = len(re.findall(r'"[A-Z0-9]{10}"\s*:', mdv.group(1)))
            if n > 1:
                num_variaciones = n
    except Exception:
        pass

    available = True
    try:
        body_low = html[:3000].lower()
        if any(ph in body_low for ph in _UNAVAILABLE):
            available = False
    except Exception:
        pass

    return {
        "precio": precio, "nombre": nombre, "bsr": bsr, "bsr_cat": bsr_cat,
        "available": available, "badge": badge, "reseñas": reseñas,
        "is_best_seller": is_bs, "num_variaciones": num_variaciones,
    }


async def intentar_scrapling_amazon(url: str):
    """
    Intenta extraer precio de Amazon con Scrapling AsyncStealthySession.

    Devuelve PriceResult si obtiene precio > 0, None en caso contrario
    para que price_checker.py continúe con Playwright.
    """
    if not _scrapling_ok():
        log.debug("[scrapling_amazon] scrapling no instalado — saltando")
        return None

    try:
        from scrapling.engines._browsers._stealth import AsyncStealthySession
        from app.price_checker import PriceResult

        t0 = time.perf_counter()

        # Detectar ruta de Chromium — Scrapling usa playwright internamente pero
        # puede estar instalado con una versión diferente de chromium que la del sistema
        import glob as _glob
        _chrome_candidates = sorted(_glob.glob(
            "/root/.cache/ms-playwright/chromium-*/chrome-linux*/chrome"
        ), reverse=True)
        _chrome_path = _chrome_candidates[0] if _chrome_candidates else None

        session_kwargs: dict = {"headless": True}
        if _chrome_path:
            session_kwargs["executable_path"] = _chrome_path
        # Forzar español: Amazon servía la página en inglés al fetcher, lo que rompía
        # los parsers y los nombres de categoría.
        session_kwargs["locale"] = "es-ES"
        session_kwargs["extra_headers"] = {"Accept-Language": "es-ES,es;q=0.9"}

        # La sección "Clasificación en los más vendidos" (BSR) se carga al hacer
        # scroll. Sin esto solo el ~25% de productos tenía BSR. Coste ~2s/fetch.
        async def _scroll_para_bsr(_page):
            try:
                for _frac in (0.4, 0.7, 1.0):
                    await _page.evaluate(f"window.scrollTo(0, document.body.scrollHeight*{_frac})")
                    await _page.wait_for_timeout(550)
                try:
                    await _page.wait_for_selector(
                        "#detailBullets_feature_div, #productDetails_detailBullets_sections1, #prodDetails",
                        timeout=3500,
                    )
                except Exception:
                    pass
            except Exception:
                pass
            return _page

        async with AsyncStealthySession(**session_kwargs) as session:
            try:
                # Sin network_idle: Amazon nunca queda "idle" (ads/tracking) y solo
                # añadía latencia. El scroll basta para cargar la sección BSR.
                page = await session.fetch(
                    url, timeout=38000, page_action=_scroll_para_bsr,
                )
            except Exception:
                # Si el page_action no está soportado, fetch simple.
                page = await session.fetch(url, timeout=35000)

            status = getattr(page, "status", None)
            if status and int(status) == 404:
                log.info("[scrapling_amazon] HTTP 404 — producto no existe: %s", url)
                return PriceResult(price=0.0, available=True, raw_text="NOT_FOUND")

            try:
                body_low = (page.html_content or "")[:800].lower()
                if any(ph in body_low for ph in _AMAZON_NOT_FOUND):
                    log.info("[scrapling_amazon] NOT_FOUND por contenido: %s", url)
                    return PriceResult(price=0.0, available=True, raw_text="NOT_FOUND")
            except Exception:
                pass

            data = _extract(page)
            ms = round((time.perf_counter() - t0) * 1000)
            html_len = len(page.html_content or "")

            if data["precio"] > 0:
                log.info("[scrapling_amazon] %s → %.2f€  bsr=%s  %.0fms",
                         url, data["precio"], data["bsr"], ms)
                return PriceResult(
                    price=data["precio"],
                    available=data["available"],
                    raw_text="scrapling",
                    nombre=data["nombre"],
                    bsr=data["bsr"],
                    bsr_categoria=data["bsr_cat"],
                    badge_compras=data.get("badge"),
                    num_reseñas=data.get("reseñas"),
                    is_best_seller=data.get("is_best_seller", False),
                    num_variaciones=data.get("num_variaciones"),
                )
            elif not data["available"]:
                # Producto marcado explícitamente como no disponible
                log.info("[scrapling_amazon] No disponible en %s (%.0fms)", url, ms)
                return PriceResult(price=0.0, available=False, raw_text="scrapling_unavailable")
            elif html_len > 150_000:
                # HTML completo descargado (~150KB+) pero sin precio → el producto
                # no tiene precio visible en este marketplace. Playwright tampoco lo
                # encontrará — devolvemos resultado final para evitar ~15s extra.
                log.info("[scrapling_amazon] Sin precio en %s — HTML completo (%d KB), saltando Playwright",
                         url, html_len // 1024)
                return PriceResult(price=0.0, available=True, raw_text="scrapling_no_price")
            else:
                log.info("[scrapling_amazon] Sin precio en %s (%.0fms, %d KB) — pasando a Playwright",
                         url, ms, html_len // 1024)
                return None

    except Exception as exc:
        log.warning("[scrapling_amazon] Error en %s: %s", url, exc)
        return None
