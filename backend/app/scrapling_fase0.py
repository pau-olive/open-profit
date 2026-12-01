"""
Scrapling Fase 0 — intento rápido de scraping antes de usar Playwright.

Proveedores confirmados que funcionan con Scrapling (testados con 5 URLs cada uno):
  - mediamarkt.es   → StealthyFetcher (HTTP stealth, sin navegador)
  - pccomponentes.com → DynamicFetcher (Playwright, más ligero que el sistema actual)

Para el resto de dominios esta función devuelve None y el worker continúa
con su flujo normal (Playwright + planes estáticos).

El criterio de aceptación es: al menos 3 productos con los 4 atributos completos.
"""

from __future__ import annotations

import json
import logging
import re as _re
import time
from typing import Any
from urllib.parse import urljoin, urlparse

_EAN_URL_RE = _re.compile(r'/(\d{8}|\d{12,14})(?:/|\.|$|\?)')
_EAN_RE = _re.compile(r'^\d{8}$|^\d{12,14}$')


def _extract_ean_from_url(url: str) -> str:
    m = _EAN_URL_RE.search(url or "")
    return m.group(1) if m else ""


def _extract_ean_from_jsonld(data: Any) -> str:
    if isinstance(data, list):
        for item in data:
            r = _extract_ean_from_jsonld(item)
            if r:
                return r
        return ""
    if not isinstance(data, dict):
        return ""
    for key in ("gtin14", "gtin13", "gtin12", "gtin8", "gtin", "ean", "isbn"):
        val = str(data.get(key) or "").strip()
        if val and _EAN_RE.fullmatch(val):
            return val
    offers = data.get("offers") or []
    if isinstance(offers, dict):
        offers = [offers]
    for offer in (offers if isinstance(offers, list) else []):
        r = _extract_ean_from_jsonld(offer)
        if r:
            return r
    return ""


def _extract_ean_from_page(page: Any) -> str:
    try:
        scripts = page.css('script[type="application/ld+json"]')
        for s in scripts:
            try:
                data = json.loads(s.text or "")
                ean = _extract_ean_from_jsonld(data)
                if ean:
                    return ean
            except Exception:
                continue
    except Exception:
        pass
    return ""

import psutil

log = logging.getLogger(__name__)


def _mem_mb() -> float:
    try:
        return psutil.Process().memory_info().rss / 1024 / 1024
    except Exception:
        return 0.0

# Dominios donde Scrapling ha demostrado funcionar correctamente
SCRAPLING_DOMINIOS_OK: set[str] = {
    "mediamarkt.es",
    "pccomponentes.com",
}

# Configuración de extracción por dominio
_CONFIGS: dict[str, dict] = {
    "mediamarkt.es": {
        "fetcher": "stealth",
        "modo": "contenedor",
        "contenedor": "div.sc-ee634e24-0",
        "nombre": "p[data-test*=title], p",
        "precio_auto": True,  # busca span con dígito+€
        "imagen": "img",
        "url_sel": "a[href]",
        "url_attr": "href",
    },
    "pccomponentes.com": {
        "fetcher": "dynamic",
        "modo": "anchor",   # <a href> que contiene <h3>
        "anchor": "a[href]",
        "nombre": "h3",
        "precio": "span[class*=price]",
        "imagen": "img",
    },
}


def _dominio(url: str) -> str:
    return urlparse(url).netloc.replace("www.", "").strip().lower()


def _scrapling_disponible() -> bool:
    try:
        import scrapling  # noqa: F401
        return True
    except ImportError:
        return False


def _texto(el: Any) -> str:
    return (el.text or "").strip() if el else ""


def _extraer_precio_auto(cont: Any) -> str:
    """Extrae precio buscando el primer elemento con dígitos y símbolo €."""
    for sel in ["[class*=jci]", "[class*=price]", "[class*=Price]", "span", "strong"]:
        try:
            r = cont.css(sel)
            for el in r:
                t = _texto(el)
                if t and any(ch.isdigit() for ch in t) and ("€" in t or "," in t):
                    return t
        except Exception:
            continue
    return ""


def _extraer_productos(page: Any, cfg: dict, base_url: str) -> list[dict]:
    productos: list[dict] = []

    if cfg.get("modo") == "anchor":
        # Busca <a href> que contengan el selector de nombre
        nombre_sel = cfg["nombre"]
        try:
            anchors = page.css(cfg["anchor"])
        except Exception:
            return []
        for a in anchors:
            try:
                nombre_r = a.css(nombre_sel)
                if not nombre_r:
                    continue
                nombre = _texto(nombre_r[0])
                if not nombre or len(nombre) < 5:
                    continue

                precio_r = a.css(cfg.get("precio", ""))
                precio = _texto(precio_r[0]) if precio_r else ""

                img_r = a.css(cfg.get("imagen", "img"))
                imagen = ""
                if img_r:
                    imagen = (
                        img_r[0].attrib.get("src") or
                        img_r[0].attrib.get("data-src") or ""
                    )
                    if imagen.startswith("//"):
                        imagen = "https:" + imagen

                href = a.attrib.get("href", "")
                if href and not href.startswith("http"):
                    href = urljoin(base_url, href)

                if href and href != base_url:
                    productos.append({
                        "nombre": nombre,
                        "precio": precio,
                        "imagen": imagen,
                        "url": href,
                        "ean": _extract_ean_from_url(href),
                    })
            except Exception:
                continue

    else:
        # Modo contenedor clásico
        try:
            contenedores = page.css(cfg["contenedor"])
        except Exception:
            return []
        for cont in contenedores:
            try:
                nombre_r = cont.css(cfg["nombre"])
                nombre = _texto(nombre_r[0]) if nombre_r else ""

                if cfg.get("precio_auto"):
                    precio = _extraer_precio_auto(cont)
                else:
                    precio_r = cont.css(cfg.get("precio", ""))
                    precio = _texto(precio_r[0]) if precio_r else ""

                img_r = cont.css(cfg.get("imagen", "img"))
                imagen = ""
                if img_r:
                    imagen = (
                        img_r[0].attrib.get("src") or
                        img_r[0].attrib.get("data-src") or ""
                    )
                    if imagen.startswith("//"):
                        imagen = "https:" + imagen

                url_r = cont.css(cfg.get("url_sel", "a[href]"))
                href = ""
                if url_r:
                    href = url_r[0].attrib.get(cfg.get("url_attr", "href"), "")
                    if href and not href.startswith("http"):
                        href = urljoin(base_url, href)

                if nombre:
                    productos.append({
                        "nombre": nombre,
                        "precio": precio,
                        "imagen": imagen,
                        "url": href,
                        "ean": _extract_ean_from_url(href),
                    })
            except Exception:
                continue

    return productos


def _producto_valido(p: dict) -> bool:
    for key in ("nombre", "precio", "imagen", "url"):
        if not p.get(key):
            return False
    return True


def intentar_scrapling(url: str) -> list[dict] | None:
    """
    Intenta scraping con Scrapling (fase 0).

    Devuelve lista de productos si ≥3 productos válidos fueron extraídos,
    o None si Scrapling no aplica, falla, o el resultado es insuficiente.
    El caller debe tratar None como "continuar con flujo normal".
    """
    dominio = _dominio(url)
    if dominio not in SCRAPLING_DOMINIOS_OK:
        return None

    if not _scrapling_disponible():
        log.warning("[scrapling_fase0] Scrapling no está instalado — saltando fase 0")
        return None

    cfg = _CONFIGS.get(dominio)
    if not cfg:
        return None

    try:
        from scrapling.fetchers import DynamicFetcher, Fetcher, StealthyFetcher

        fetcher_tipo = cfg.get("fetcher", "stealth")
        log.info("[scrapling_fase0] Probando %s con %s", url, fetcher_tipo)

        _t0 = time.perf_counter()
        _mem0 = _mem_mb()

        if fetcher_tipo == "stealth":
            page = StealthyFetcher.fetch(url, timeout=25000)
        elif fetcher_tipo == "dynamic":
            page = DynamicFetcher.fetch(url, timeout=30000)
        else:
            page = Fetcher.get(url, timeout=20000)

        _elapsed_ms = (time.perf_counter() - _t0) * 1000
        _delta_mem = _mem_mb() - _mem0

        status = getattr(page, "status", None)
        if status and status not in (200, "200"):
            log.warning("[scrapling_fase0] HTTP %s para %s — abortando (%.0f ms)", status, url, _elapsed_ms)
            return None

        productos = _extraer_productos(page, cfg, url)
        validos = [p for p in productos if _producto_valido(p)]

        if len(validos) >= 3:
            # Enriquecer con EAN desde JSON-LD de la página
            page_ean = _extract_ean_from_page(page)
            for p in validos:
                if not p.get("ean"):
                    p["ean"] = page_ean or _extract_ean_from_url(p.get("url", ""))
            log.info(
                "[scrapling_fase0] %d productos válidos en %s — %.0f ms, +%.1f MB RSS",
                len(validos), url, _elapsed_ms, _delta_mem,
            )
            return validos
        else:
            log.info(
                "[scrapling_fase0] Solo %d/%d válidos en %s (%.0f ms) — pasando a flujo normal",
                len(validos), len(productos), url, _elapsed_ms,
            )
            return None

    except Exception as exc:
        log.warning("[scrapling_fase0] Error en %s: %s", url, exc)
        return None
