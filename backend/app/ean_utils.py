"""Validacion y normalizacion de EAN/GTIN.

Un EAN solo sirve si identifica el producto en Amazon. Este modulo es la unica
puerta por la que debe entrar un EAN al sistema: valida el digito de control,
normaliza UPC-12 a GTIN-13 y descarta los codigos que no identifican nada.

Motivo (medido en productos_scrapeados el 2026-10-01 sobre 116.019 EAN):
  - 43.607 (37,6%) tenian el digito de control incorrecto. 42.881 eran ids de
    producto de 8 digitos sacados de la URL de hornbach.se y guardados como EAN-8.
    Cada uno provocaba una busqueda en Amazon condenada a fallar.
  - 407 tenian prefijo de circulacion restringida (02, 04, 20-29): codigos
    internos de tienda (balanza, peso variable). No identifican el producto
    fuera de esa tienda, pero SI pueden casar con otro articulo ajeno.
"""
from __future__ import annotations

# Prefijos GS1 de circulacion restringida (uso interno de tienda).
# 02 y 20-29: peso variable / balanza. 04: uso interno del fabricante.
_PREFIJOS_RESTRINGIDOS = ("02", "04", "20", "21", "22", "23", "24",
                          "25", "26", "27", "28", "29",
                          # 98-99: cupones y vales GS1. Pasan el digito de control
                          # pero no identifican ningun producto. Visto en
                          # spar-toys.de (9999902222706) en articulos "ohne
                          # Verkaufsverpackung".
                          "98", "99")

LONGITUDES_VALIDAS = (8, 12, 13, 14)


def solo_digitos(valor: object) -> str:
    return "".join(c for c in str(valor or "") if c.isdigit())


def checksum_valido(codigo: str) -> bool:
    """Digito de control GS1 (GTIN-8/12/13/14)."""
    c = solo_digitos(codigo)
    if len(c) not in LONGITUDES_VALIDAS:
        return False
    digitos = [int(x) for x in c]
    control = digitos[-1]
    cuerpo = digitos[:-1][::-1]
    suma = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(cuerpo))
    return (10 - suma % 10) % 10 == control


def es_restringido(codigo: str) -> bool:
    """True si es un codigo interno de tienda: no identifica el producto fuera."""
    c = solo_digitos(codigo)
    return len(c) >= 2 and c[:2] in _PREFIJOS_RESTRINGIDOS

# NOTA sobre codigos fabricados que pasan el checksum:
# radiopopular.pt construye su `meta[itemprop=gtin13]` a partir del sku interno
# (sku 1336013 -> 1336013000003) y el digito de control cuadra, asi que ningun
# control de FORMA puede detectarlo. Filtrarlo exigiria la tabla oficial de
# prefijos GS1 por emisor; no se incluye aqui porque una tabla aproximada
# descarta EAN legitimos (un primer intento tumbaba el prefijo 733 de Suecia,
# los 86 EAN de aeg.de, y el 694 de China, los 20 de ligatu.pt).
# Donde SI se ataja es en el script de esa web, que exige prefijo de emisor real.

def normalizar_ean(valor: object) -> str | None:
    """Devuelve el GTIN-13/14 utilizable, o None si el codigo no sirve.

    - UPC-12 se normaliza a GTIN-13 anteponiendo un cero (es el mismo producto).
    - EAN-8 valido se conserva tal cual (existe, aunque sea raro en retail).
    - Checksum incorrecto, longitud invalida o prefijo restringido -> None.
    """
    c = solo_digitos(valor)
    if not c or len(c) not in LONGITUDES_VALIDAS:
        return None
    if set(c) == {"0"}:
        return None
    if not checksum_valido(c):
        return None
    if len(c) == 12:
        c = "0" + c
    if es_restringido(c):
        return None
    return c


def motivo_descarte(valor: object) -> str:
    """Explica por que se descarta un codigo. Para logs y diagnostico."""
    c = solo_digitos(valor)
    if not c:
        return "sin digitos"
    if len(c) not in LONGITUDES_VALIDAS:
        return f"longitud {len(c)} no valida"
    if set(c) == {"0"}:
        return "todo ceros"
    if not checksum_valido(c):
        return "digito de control incorrecto"
    if es_restringido("0" + c if len(c) == 12 else c):
        return f"prefijo restringido {c[:2]} (codigo interno de tienda)"
    return "valido"
