"""Deteccion de moneda y conversion a euros.

Por que existe: el sistema calcula rentabilidad en euros, pero el parseo de
precios borra el simbolo (`price_checker` hace .replace("SEK","") y
`scrapling_fase0_amazon` elimina €£$ EUR GBP PLN SEK TRY kr), asi que un precio
en otra divisa entraba como si fuera en euros. Medido el 2026-10-01: 15 de 270
tiendas configuradas no facturan en euros -- 7 suecas, 5 britanicas, 2 hungaras
y 1 checa -- y sus comparaciones con Amazon eran falsas en ambos sentidos:
1.000 kr (87 €) entraba como 1.000 € y no se detectaba nunca como rentable,
mientras £100 (119 €) entraba como 100 € e inflaba el margen un 19%.

Las tasas viven en `data/tipos_cambio.json` (origen: Banco Central Europeo) y se
refrescan con `python -m app.moneda_utils --actualizar`.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, datetime

logger = logging.getLogger(__name__)

# Junto al modulo, como ia_config.json y static_scraping_plans.json
# (data/ pertenece a root y el backend no escribe ahi).
RUTA_TASAS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tipos_cambio.json")
DIAS_CADUCIDAD = 30

# Símbolos y códigos tal como aparecen en los listados que scrapeamos.
# Orden importante: lo más específico primero ("Kč" antes que "kr").
_PISTAS = [
    ("CZK", (r"\bK[čc]\b", r"\bCZK\b")),
    ("HUF", (r"\bFt\b", r"\bHUF\b")),
    ("GBP", (r"£", r"\bGBP\b")),
    ("PLN", (r"\bz[łl]\b", r"\bPLN\b")),
    ("DKK", (r"\bDKK\b", r"\bkr\.\b")),
    ("NOK", (r"\bNOK\b",)),
    ("SEK", (r"\bSEK\b", r"\bkr\b", r"\bkr/")),
    ("CHF", (r"\bCHF\b", r"\bFr\.\b")),
    ("TRY", (r"\bTRY\b", r"₺")),
    ("USD", (r"\$", r"\bUSD\b")),
    ("EUR", (r"€", r"\bEUR\b")),
]

# Dominios cuya moneda NO se puede deducir del texto (p.ej. emiten el numero
# pelado). Medido web a web el 2026-10-01.
MONEDA_POR_DOMINIO = {
    "bauhaus.se": "SEK", "bygghemma.se": "SEK", "elgiganten.se": "SEK",
    "hornbach.se": "SEK", "lekia.se": "SEK", "proshop.se": "SEK",
    "sportfiskeprylar.se": "SEK", "bokus.com": "SEK", "lyko.com": "SEK",
    "notino.cz": "CZK", "notino.hu": "HUF", "mediamarkt.hu": "HUF",
    "currys.co.uk": "GBP", "cclonline.com": "GBP", "canon.co.uk": "GBP",
    "carethy.co.uk": "GBP", "hogiesonline.co.uk": "GBP", "slrhut.co.uk": "GBP",
    "hmv.com": "GBP", "hamleys.com": "GBP", "therange.co.uk": "GBP",
    "nda-toys.com": "GBP", "coolshop.co.uk": "GBP",
    # Facturan en libras con dominio .com/.uk: por TLD se habrian tomado por euros
    "directcosmetics.com": "GBP", "chemistconnect.com": "GBP",
    "toytownstores.com": "GBP", "quzo.net": "GBP", "bloomling.uk": "GBP",
    "cclonline.com": "GBP", "maqio.com": "GBP", "justmylook.com": "GBP",
    "gadcet.com": "GBP", "staractionfigures.co.uk": "GBP", "buysbest.co.uk": "GBP",
    "petplanet.co.uk": "GBP", "beaniegames.co.uk": "GBP", "babys-mart.co.uk": "GBP",
    "gibsonsgames.co.uk": "GBP", "escentual.com": "GBP", "poundfun.com": "GBP",
    "hogiesonline.co.uk": "GBP", "prcdirect.co.uk": "GBP", "box.co.uk": "GBP",
    "samsonite.co.uk": "GBP", "zooplus.co.uk": "GBP", "weldricks.co.uk": "GBP",
    "notino.co.uk": "GBP", "easypara.co.uk": "GBP", "diy.com": "GBP",
    "cramptonandmoore.co.uk": "GBP", "howleys.co.uk": "GBP", "esupply.co.uk": "GBP",
    "thefragranceshop.co.uk": "GBP", "perfumeprice.co.uk": "GBP",
}

# Respaldo final por TLD, cuando ni el texto ni la tabla resuelven.
MONEDA_POR_TLD = {
    "co.uk": "GBP", "uk": "GBP", "se": "SEK", "cz": "CZK", "hu": "HUF",
    "pl": "PLN", "dk": "DKK", "no": "NOK", "ch": "CHF", "tr": "TRY",
}


def _cargar() -> dict:
    try:
        with open(RUTA_TASAS, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        logger.warning("No se pudieron leer los tipos de cambio (%s): se asume EUR", exc)
        return {"tasas": {}, "fecha": ""}


def tasas() -> dict:
    return _cargar().get("tasas") or {}


def fecha_tasas() -> str:
    return _cargar().get("fecha") or ""


def tasas_caducadas() -> bool:
    f = fecha_tasas()
    if not f:
        return True
    try:
        return (date.today() - datetime.strptime(f, "%Y-%m-%d").date()).days > DIAS_CADUCIDAD
    except Exception:
        return True


def detectar_moneda(texto_precio: object, dominio: str = "") -> str:
    """Moneda del precio. El texto manda; el dominio es el respaldo."""
    t = str(texto_precio or "")
    for codigo, patrones in _PISTAS:
        for p in patrones:
            if re.search(p, t, re.IGNORECASE):
                return codigo
    d = str(dominio or "").lower().replace("www.", "")
    if d in MONEDA_POR_DOMINIO:
        return MONEDA_POR_DOMINIO[d]
    for sufijo, codigo in MONEDA_POR_TLD.items():
        if d.endswith("." + sufijo):
            return codigo
    return "EUR"


def a_euros(importe: float, moneda: str) -> float | None:
    """Convierte a euros. None si no hay tasa (mejor sin dato que un dato falso)."""
    try:
        valor = float(importe)
    except (TypeError, ValueError):
        return None
    m = (moneda or "EUR").upper()
    if m == "EUR":
        return round(valor, 2)
    tasa = tasas().get(m)
    if not tasa:
        logger.warning("Sin tipo de cambio para %s: no se convierte el importe %.2f", m, valor)
        return None
    if tasas_caducadas():
        logger.warning("Tipos de cambio del %s (mas de %d dias): revisa data/tipos_cambio.json",
                       fecha_tasas(), DIAS_CADUCIDAD)
    return round(valor / float(tasa), 2)


def actualizar_tasas() -> dict:
    """Refresca las tasas desde el BCE. Devuelve el documento guardado."""
    import httpx
    r = httpx.get("https://api.frankfurter.app/latest?from=EUR", timeout=20)
    r.raise_for_status()
    d = r.json()
    doc = {"fuente": "Banco Central Europeo (api.frankfurter.app)", "base": "EUR",
           "fecha": d["date"], "actualizado": d["date"], "tasas": d["rates"],
           "nota": "Unidades de divisa por 1 EUR. Para pasar a EUR: importe / tasa."}
    with open(RUTA_TASAS, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return doc


if __name__ == "__main__":
    import sys
    if "--actualizar" in sys.argv:
        doc = actualizar_tasas()
        print(f"tipos de cambio actualizados a {doc['fecha']}: {len(doc['tasas'])} divisas")
    else:
        print(f"tipos del {fecha_tasas()} (caducados: {tasas_caducadas()})")
        for m in ("SEK", "GBP", "HUF", "CZK", "PLN", "DKK"):
            print(f"  1 EUR = {tasas().get(m)} {m}   |   100 {m} = {a_euros(100, m)} EUR")
