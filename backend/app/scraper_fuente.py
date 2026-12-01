"""Fuente de scraping por dominio, configurable desde el panel.

Hay dos fuentes posibles para scrapear una web:

  - "script": el Python de `domain_configs.scrape_script`. Son los scripts
    verificados uno a uno (524 el 04/10/2026): cada uno sabe de su web, usa
    httpx o Playwright segun lo que haga falta y emite nombre, precio, imagen,
    link y EAN validado.
  - "plan": los selectores de `static_scraping_plans.json` (35 dominios). Es el
    mecanismo antiguo; varios de sus planes llevan selectores de plantilla
    (`.product`, `.product-title`) que no casan con nada, y notas obsoletas.

Hasta ahora el worker remoto usaba los scripts y el scraper del servidor solo
los planes, asi que una misma web se scrapeaba distinto segun quien la cogiera y
500 webs no las podia tocar el servidor. Con esto cualquiera de los dos sirve
para cualquier web.

El ajuste vive en data/logs/scraper_settings.json y se edita desde el panel.
"""
from __future__ import annotations

import json
import os
from typing import Any

_FICHERO = os.path.join(os.path.dirname(__file__), "..", "data", "logs", "scraper_settings.json")

# auto  -> script si el dominio tiene uno; si no, plan estatico (recomendado)
# script-> solo scripts; si el dominio no tiene, no se scrapea
# plan  -> solo planes estaticos (comportamiento anterior)
FUENTES = ("auto", "script", "plan")

DEFECTO: dict[str, Any] = {
    "fuente": "auto",
    "por_dominio": {},      # {"carrefour.es": "plan"} para forzar uno concreto
    "timeout_script": 120,  # segundos que se le dan a un script antes de abortar
}


def _ruta() -> str:
    return os.path.abspath(_FICHERO)


def cargar() -> dict[str, Any]:
    datos = dict(DEFECTO)
    try:
        ruta = _ruta()
        if os.path.exists(ruta):
            with open(ruta, "r", encoding="utf-8") as f:
                crudo = json.load(f)
            if isinstance(crudo, dict):
                datos.update(crudo)
    except Exception:
        pass
    if datos.get("fuente") not in FUENTES:
        datos["fuente"] = "auto"
    if not isinstance(datos.get("por_dominio"), dict):
        datos["por_dominio"] = {}
    try:
        datos["timeout_script"] = max(15, min(600, int(datos.get("timeout_script", 120))))
    except Exception:
        datos["timeout_script"] = 120
    return datos


def guardar(nuevos: dict[str, Any]) -> dict[str, Any]:
    datos = cargar()
    if "fuente" in nuevos and str(nuevos["fuente"]).strip() in FUENTES:
        datos["fuente"] = str(nuevos["fuente"]).strip()
    if isinstance(nuevos.get("por_dominio"), dict):
        limpio = {}
        for dom, f in nuevos["por_dominio"].items():
            d = str(dom or "").strip().lower().replace("www.", "", 1)
            if d and str(f).strip() in FUENTES:
                limpio[d] = str(f).strip()
        datos["por_dominio"] = limpio
    if "timeout_script" in nuevos:
        try:
            datos["timeout_script"] = max(15, min(600, int(nuevos["timeout_script"])))
        except Exception:
            pass
    ruta = _ruta()
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)
    os.replace(tmp, ruta)
    return datos


def fuente_para(dominio: str) -> str:
    """Fuente que toca usar en este dominio: lo especifico manda sobre lo global."""
    d = str(dominio or "").strip().lower().replace("www.", "", 1)
    cfg = cargar()
    especifica = cfg["por_dominio"].get(d)
    return especifica if especifica in FUENTES else cfg["fuente"]
