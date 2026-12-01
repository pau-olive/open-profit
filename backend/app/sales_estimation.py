"""Motor de estimación de ventas por BSR para Open-Profit.

Cascada de niveles de confianza (orden de evaluación):
  Nivel 4b — Calibración global + badge   (verde,   Alta)        — badge + BSR disponibles
  Nivel 4  — Calibración global BD        (verde,   Alta)        — requiere BSR + datos calibración
  Nivel 1  — Badge Amazon                 (verde,   Alta)        — funciona SIN BSR
  Nivel 2  — Historial de drops           (naranja, Media-Alta)  — requiere BSR + ≥20 snapshots
  Nivel 3b — Badge + tabla BSR combinados (naranja, Media-Alta)  — badge + BSR, sin calibración BD
  Nivel 3  — Lookup table + interp        (naranja/rojo, Media/Baja) — requiere BSR
  Nivel 5  — Basado en reseñas            (rojo,    Baja)        — último recurso sin BSR ni badge

Referencia: amazon.es = 1.0. Los multiplicadores de otros mercados son relativos a ES.
Tablas lookup calibradas para amazon.es con puntos de referencia reales:
  BSR 1→~400/mes, BSR 100→~200/mes, BSR 500→~80/mes, BSR 1000→~40/mes,
  BSR 5000→~15/mes, BSR 10000→~8/mes, BSR 50000→~3/mes, BSR 100000→~2/mes.
"""
from __future__ import annotations

import logging
import math
import statistics
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)

# ── Multiplicadores de mercado (amazon.es = 1.0 base) ────────────────────────
MARKET_MULTIPLIERS: dict[str, float] = {
    "amazon.es":     1.00,
    "amazon.de":     1.83,
    "amazon.fr":     1.33,
    "amazon.it":     1.17,
    "amazon.co.uk":  2.17,
    "amazon.nl":     0.67,
    "amazon.pl":     0.60,
    "amazon.se":     0.50,
    "amazon.com.be": 0.40,
    "amazon.com.tr": 0.33,
}

# ── Lookup tables calibradas para amazon.es ───────────────────────────────────
# Puntos de referencia reales amazon.es:
#   BSR 1      → ~400 ventas/mes
#   BSR 100    → ~200 ventas/mes
#   BSR 500    → ~80  ventas/mes
#   BSR 1000   → ~40  ventas/mes
#   BSR 5000   → ~15  ventas/mes
#   BSR 10000  → ~8   ventas/mes
#   BSR 50000  → ~3   ventas/mes
#   BSR 100000 → ~2   ventas/mes
#   BSR 500000 → <1/mes
#
# Multiplicadores por categoría amazon.es aplicados sobre la base genérica:
#   Electrónica ×0.7, Libros ×1.4, Hogar y cocina ×1.1, Juguetes ×1.2,
#   Deportes ×0.9,   Belleza ×1.0, Ropa ×0.8, Herramientas ×0.85,
#   Alimentación ×1.3, resto ×1.0
#
# Formato: [[bsr, ventas_mes_amazon_es], ...]
LOOKUP: dict[str, list[list[int]]] = {
    # base ×1.1
    "Hogar y cocina":        [[1,440],[100,220],[500,88],[1000,44],[5000,17],[10000,9],[50000,3],[100000,2],[500000,1]],
    # base ×0.9
    "Deportes y aire libre": [[1,360],[100,180],[500,72],[1000,36],[5000,14],[10000,7],[50000,3],[100000,2],[500000,1]],
    # Electrónica ≈ curva neutra: en amazon.es la electrónica es alta rotación;
    # el ×0.7 anterior infraestimaba (validado con ventas reales de badge).
    "Electrónica":           [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    # base ×1.2
    "Juguetes y juegos":     [[1,480],[100,240],[500,96],[1000,48],[5000,18],[10000,10],[50000,4],[100000,2],[500000,1]],
    # base ×1.0
    "Belleza":               [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    # base ×1.0 (sin multiplicador específico pero volumen similar a belleza)
    "Mascotas":              [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    # base ×1.0
    "Salud y hogar":         [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    # base ×0.85
    "Herramientas":          [[1,340],[100,170],[500,68],[1000,34],[5000,13],[10000,7],[50000,3],[100000,2],[500000,1]],
    # base ×1.0 (jardín no especificado, usamos base)
    "Jardín":                [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    # base ×0.8
    "Ropa":                  [[1,320],[100,160],[500,64],[1000,32],[5000,12],[10000,6],[50000,2],[100000,1],[500000,1]],
    # base ×1.3
    "Alimentación":          [[1,520],[100,260],[500,104],[1000,52],[5000,20],[10000,10],[50000,4],[100000,2],[500000,1]],
    # base ×1.0
    "Oficina":               [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    # Libros: ranking propio muy competido, volúmenes más bajos; base ×1.4 pero escala diferente
    "Libros":                [[1,560],[100,280],[500,112],[1000,56],[5000,21],[10000,11],[50000,4],[100000,2],[500000,1]],
    # default: base sin multiplicador
    "default":               [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
}

BUCKET_RANGES: dict[int, tuple[int, int]] = {
    50:    (50,   99),
    100:   (100,  199),
    200:   (200,  499),
    500:   (500,  999),
    1000:  (1000, 1999),
    2000:  (2000, 4999),
    5000:  (5000, 9999),
    10000: (10000, 19999),
    20000: (20000, 49999),
    50000: (50000, 99999),
}

CATEGORY_MAP: dict[str, str] = {
    "hogar y cocina": "Hogar y cocina",
    "hogar & cocina": "Hogar y cocina",
    "hogar, cocina y menaje": "Hogar y cocina",
    "hogar, cocina, menaje": "Hogar y cocina",
    "deportes y aire libre": "Deportes y aire libre",
    "deporte y aire libre": "Deportes y aire libre",
    "deportes": "Deportes y aire libre",
    "electrónica": "Electrónica",
    "electronica": "Electrónica",
    "juguetes y juegos": "Juguetes y juegos",
    "juguetes": "Juguetes y juegos",
    "belleza": "Belleza",
    "belleza y cuidado personal": "Belleza",
    "mascotas": "Mascotas",
    "productos para mascotas": "Mascotas",
    "salud y hogar": "Salud y hogar",
    "salud, hogar y bebe": "Salud y hogar",
    "herramientas y mejoras del hogar": "Herramientas",
    "herramientas": "Herramientas",
    "bricolaje y herramientas": "Herramientas",
    "jardín": "Jardín",
    "jardin": "Jardín",
    "jardín y exteriores": "Jardín",
    "jardín, exteriores y terraza": "Jardín",
    "ropa": "Ropa",
    "ropa y accesorios": "Ropa",
    "moda": "Ropa",
    "ropa, zapatos y joyería": "Ropa",
    "alimentación": "Alimentación",
    "alimentación y bebidas": "Alimentación",
    "alimentacion": "Alimentación",
    "oficina": "Oficina",
    "oficina y papelería": "Oficina",
    "papelería": "Oficina",
    "suministros de oficina": "Oficina",
    "libros": "Libros",
    "libros en catalán": "Libros",
    "libros en catalan": "Libros",
    "literatura": "Libros",
    "literatura española": "Libros",
    "novela": "Libros",
    "infantil y juvenil": "Libros",
    "comics": "Libros",
    "cómics": "Libros",
    "libros de texto": "Libros",
    "libros universitarios": "Libros",
}


# Categorías de otros mercados (DE/FR/IT/UK/NL…) → canónico español. El catálogo
# mezcla mercados ("Elettronica", "Electronics"…) y antes contaban como categorías
# distintas, fragmentando la calibración.
_CATEGORY_MAP_MULTILANG: dict[str, str] = {
    # Electrónica
    "electronics": "Electrónica", "elettronica": "Electrónica", "elektronik": "Electrónica",
    "électronique": "Electrónica", "informatica": "Electrónica", "informatica e ufficio": "Electrónica",
    "computer & accessories": "Electrónica", "computers": "Electrónica", "computer": "Electrónica",
    # Hogar y cocina
    "home & kitchen": "Hogar y cocina", "casa e cucina": "Hogar y cocina",
    "küche, haushalt & wohnen": "Hogar y cocina", "cuisine & maison": "Hogar y cocina",
    # Deportes
    "sports & outdoors": "Deportes y aire libre", "sport e tempo libero": "Deportes y aire libre",
    "sport & freizeit": "Deportes y aire libre", "sports et loisirs": "Deportes y aire libre",
    # Juguetes
    "toys & games": "Juguetes y juegos", "giochi e giocattoli": "Juguetes y juegos",
    "spielzeug": "Juguetes y juegos", "jeux et jouets": "Juguetes y juegos",
    # Belleza / Salud
    "beauty": "Belleza", "bellezza": "Belleza", "beauté et parfum": "Belleza",
    "health & household": "Salud y hogar", "salute e cura della persona": "Salud y hogar",
    # Hogar/herramientas/jardín
    "tools & home improvement": "Herramientas", "fai da te": "Herramientas",
    "garden & outdoors": "Jardín", "giardino e giardinaggio": "Jardín",
    # Libros / Oficina / Mascotas / Alimentación / Ropa
    "books": "Libros", "libri": "Libros", "bücher": "Libros", "livres": "Libros",
    "office products": "Oficina", "cancelleria e prodotti per ufficio": "Oficina",
    "pet supplies": "Mascotas", "prodotti per animali domestici": "Mascotas",
    "grocery": "Alimentación", "alimentari e cura della casa": "Alimentación",
    "clothing": "Ropa", "abbigliamento": "Ropa", "bekleidung": "Ropa", "vêtements": "Ropa",
}


def _strip_accents(s: str) -> str:
    """Quita tildes/diacríticos para comparar (Informática == Informatica)."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


# Versión sin tildes de CATEGORY_MAP para casar entradas como "Informatica".
_CATEGORY_MAP_NOACCENT: dict[str, str] = {
    _strip_accents(k): v for k, v in {**CATEGORY_MAP, **_CATEGORY_MAP_MULTILANG}.items()
}


def normalizar_categoria(raw: str) -> str:
    """Devuelve el nombre canónico si está mapeado, si no devuelve el raw.

    Casa de forma robusta: exacto → multi-idioma → sin tildes. Así "Informática",
    "Informatica", "Elettronica" y "Electronics" colapsan en una sola categoría.
    """
    if not raw:
        return "default"
    key = raw.lower().strip()
    if key in CATEGORY_MAP:
        return CATEGORY_MAP[key]
    if key in _CATEGORY_MAP_MULTILANG:
        return _CATEGORY_MAP_MULTILANG[key]
    noacc = _strip_accents(key)
    if noacc in _CATEGORY_MAP_NOACCENT:
        return _CATEGORY_MAP_NOACCENT[noacc]
    return raw.strip()


# Palabras clave → categoría de LOOKUP. Enruta subcategorías raras de Amazon
# (que no están en CATEGORY_MAP) a una curva conocida, sin aprender nada.
_KEYWORD_ROUTES: list[tuple[tuple[str, ...], str]] = [
    (("inform", "ordenador", "portátil", "portatil", "cable", "usb", "ratón", "raton",
      "teclado", "monitor", "pantalla", "auricular", "altavoz", "mando", "consola",
      "videojuego", "televisor", "tv", "cámara", "camara", "móvil", "movil", "tablet",
      "electrón", "electron", "router", "disco", "memoria", "cargador"), "Electrónica"),
    (("cocina", "hogar", "menaje", "baño", "bano", "mueble", "decora"), "Hogar y cocina"),
    (("deporte", "fitness", "gimnasio", "bici", "camping", "aire libre"), "Deportes y aire libre"),
    (("jugu", "juego de mesa", "lego", "muñeca", "muneca", "puzzle"), "Juguetes y juegos"),
    (("belleza", "maquillaje", "cosmétic", "cosmetic", "perfume", "cuidado personal"), "Belleza"),
    (("mascota", "perro", "gato", "acuario"), "Mascotas"),
    (("salud", "farmacia", "parafarmacia", "ortope"), "Salud y hogar"),
    (("herramient", "bricolaje", "taladro", "tornill"), "Herramientas"),
    (("jardín", "jardin", "exterior", "terraza", "piscina"), "Jardín"),
    (("ropa", "moda", "zapato", "calzado", "camiseta", "pantalón", "pantalon", "joyer"), "Ropa"),
    (("aliment", "bebida", "café", "cafe", "snack", "gourmet"), "Alimentación"),
    (("oficina", "papeler", "bolígrafo", "boligrafo", "impresora"), "Oficina"),
    (("libro", "novela", "cómic", "comic", "literatura"), "Libros"),
]


def _route_categoria(raw: str) -> str:
    """Enruta una categoría a una de LOOKUP. Primero el mapa exacto; si no está,
    busca por palabras clave; si nada encaja, usa la curva genérica 'default'."""
    cat = normalizar_categoria(raw or "")
    if cat in LOOKUP:
        return cat
    low = (raw or "").lower()
    for claves, destino in _KEYWORD_ROUTES:
        if any(k in low for k in claves):
            return destino
    return "default"


def _get_seasonality_factor() -> float:
    """Ajuste de mercado según el mes del año (estacionalidad Europa)."""
    mes = datetime.utcnow().month
    # Q4: Octubre, Noviembre, Diciembre (Navidad + Black Friday)
    if mes in [10, 11, 12]:
        return 1.45
    # Rebajas Verano / Prime Day: Julio
    elif mes == 7:
        return 1.25
    # Enero/Febrero suele bajar un poco tras Navidad
    elif mes in [1, 2]:
        return 0.90
    return 1.0


# ── Estacionalidad por categoría (índice mensual, 12 valores ene→dic) ─────────
# Cada lista son los multiplicadores relativos de cada mes para esa categoría.
# Se usan tanto para PROYECTAR (multiplicar la estimación del mes actual) como
# para DESESTACIONALIZAR los datos de calibración al ajustar la curva.
SEASONALITY_BY_CATEGORY: dict[str, list[float]] = {
    #                          ene   feb   mar   abr   may   jun   jul   ago   sep   oct   nov   dic
    "Juguetes y juegos":     [0.55, 0.55, 0.60, 0.65, 0.70, 0.70, 0.85, 0.85, 0.95, 1.20, 1.90, 2.50],
    "Electrónica":           [0.80, 0.80, 0.90, 0.90, 0.95, 0.95, 1.25, 1.00, 1.00, 1.10, 1.45, 1.50],
    "Libros":                [1.05, 0.95, 0.95, 0.95, 0.95, 0.90, 0.95, 0.95, 1.15, 1.05, 1.15, 1.10],
    "Ropa":                  [1.20, 1.00, 0.90, 0.90, 0.95, 0.95, 1.25, 0.95, 0.95, 0.95, 1.05, 1.15],
    "Jardín":                [0.70, 0.75, 1.00, 1.30, 1.45, 1.35, 1.15, 1.00, 0.90, 0.80, 0.75, 0.85],
    "Deportes y aire libre": [0.95, 0.95, 1.05, 1.15, 1.20, 1.15, 1.05, 0.95, 0.95, 0.90, 0.90, 0.95],
    "Alimentación":          [0.95, 0.95, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.05, 1.10],
}
# default reproduce la lógica del factor global histórico (Q4 alto, julio, ene/feb bajos)
SEASONALITY_DEFAULT: list[float] = [0.90, 0.90, 1.0, 1.0, 1.0, 1.0, 1.25, 1.0, 1.0, 1.45, 1.45, 1.45]


def seasonality_index(categoria: str | None, mes: int | None = None) -> float:
    """Índice estacional para una categoría y mes (1-12). Default = mes actual."""
    if mes is None:
        mes = datetime.utcnow().month
    cat = normalizar_categoria(categoria or "")
    tabla = SEASONALITY_BY_CATEGORY.get(cat, SEASONALITY_DEFAULT)
    idx = mes - 1
    if 0 <= idx < len(tabla):
        return tabla[idx]
    return 1.0


# ── Regresión potencial BSR→ventas calibrada con datos reales ────────────────
# Peso relativo de cada fuente de verdad al ajustar la curva. Las ventas
# reportadas por el usuario valen mucho más que el punto medio de un badge.
CALIB_SOURCE_WEIGHTS: dict[str, float] = {
    "usuario_manual": 5.0,
    "badge_amazon":   1.0,
}
# Mínimo de peso acumulado para fiarse de la regresión por categoría.
CALIB_MIN_WEIGHT = 6.0
# Mínimo de puntos crudos para que la pendiente sea estable.
CALIB_MIN_POINTS = 4

# Reseñas → ventas/mes: cuántas ventas representa, de media, 1 reseña nueva/mes.
# (~2-4% de compradores dejan reseña ⇒ 1 reseña ≈ 25-50 ventas). Calibrable.
REVIEW_TO_SALES = 35.0

# Banda válida para el multiplicador auto-aprendido por categoría. Fuera de esto
# es casi seguro ruido de pocos datos: una categoría real rara vez vende <20% o
# >5× de lo que dice la curva genérica para su BSR.
CATEGORY_MULT_CLAMP = (0.2, 5.0)


def _fit_powerlaw(puntos: list[tuple[float, float, float]]) -> tuple[float, float, int, float] | None:
    """Ajusta ln(v) = ln(a) - b·ln(bsr) por mínimos cuadrados ponderados.

    puntos: lista de (bsr, ventas, peso). Devuelve (a, b, n, r2) o None si no
    hay suficiente dispersión en BSR para una pendiente estable.
    """
    datos = [(math.log(b), math.log(max(v, 0.5)), w)
             for b, v, w in puntos if b and b > 0 and v and v > 0 and w > 0]
    if len(datos) < CALIB_MIN_POINTS:
        return None

    sw = sum(w for _, _, w in datos)
    if sw < CALIB_MIN_WEIGHT:
        return None
    mx  = sum(x * w for x, _, w in datos) / sw
    my  = sum(y * w for _, y, w in datos) / sw
    sxx = sum(w * (x - mx) ** 2 for x, _, w in datos)
    sxy = sum(w * (x - mx) * (y - my) for x, y, w in datos)
    if sxx <= 1e-9:
        return None  # todos los BSR casi iguales → pendiente no fiable

    pendiente = sxy / sxx                 # = -b
    intercepto = my - pendiente * mx      # = ln(a)
    b = -pendiente
    if not (0.05 < b < 1.5):
        return None  # pendiente absurda → no fiable
    a = math.exp(intercepto)

    ss_tot = sum(w * (y - my) ** 2 for _, y, w in datos)
    ss_res = sum(w * (y - (intercepto + pendiente * x)) ** 2 for x, y, w in datos)
    r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 1e-9 else 0.0
    return a, b, len(datos), r2


def _powerlaw_sales(a: float, b: float, bsr: int) -> float:
    return a * (max(bsr, 1) ** (-b))


def log_interp(bsr: int, puntos: list[list[int]], mult_mercado: float) -> float:
    """Interpolación logarítmica entre puntos BSR→ventas."""
    if not puntos or bsr <= 0:
        return 0.0

    # Extrapolación izquierda (BSR mejor que el primer punto de la tabla)
    if bsr <= puntos[0][0]:
        if len(puntos) > 1:
            ratio = puntos[0][1] / puntos[1][1]
            extra = puntos[0][1] * (ratio ** (math.log(puntos[0][0] / max(bsr, 1)) / math.log(puntos[0][0] / puntos[1][0])))
        else:
            extra = puntos[0][1]
        return extra * mult_mercado

    # Extrapolación derecha (BSR peor que el último punto)
    if bsr >= puntos[-1][0]:
        return puntos[-1][1] * mult_mercado * 0.5

    # Interpolación entre los dos puntos que contienen bsr
    for i in range(len(puntos) - 1):
        b0, s0 = puntos[i]
        b1, s1 = puntos[i + 1]
        if b0 <= bsr <= b1:
            if b0 == b1:
                return s0 * mult_mercado
            t = (math.log(bsr) - math.log(b0)) / (math.log(b1) - math.log(b0))
            ventas = math.exp(math.log(s0) + t * (math.log(max(s1, 0.1)) - math.log(s0)))
            return ventas * mult_mercado

    return 0.0


def _factor_reseñas(num_reseñas: int | None) -> float:
    """Factor de corrección menor basado en reseñas (aplica solo en nivel 3)."""
    if num_reseñas is None:
        return 1.0
    if num_reseñas == 0:
        return 0.40
    if num_reseñas <= 10:
        return 0.65
    if num_reseñas <= 50:
        return 0.85
    if num_reseñas <= 200:
        return 1.00
    if num_reseñas <= 500:
        return 1.10
    if num_reseñas <= 1000:
        return 1.18
    return 1.25


def _nivel1_badge(badge_compras: int) -> dict:
    """Nivel 1: badge Amazon 'X comprado el mes pasado' — dato real."""
    rango = BUCKET_RANGES.get(badge_compras, (badge_compras, badge_compras * 2))
    rango_bajo, rango_alto = rango
    ventas = round((rango_bajo + rango_alto) / 2)
    return {
        "ventas_estimadas": ventas,
        "rango_bajo": rango_bajo,
        "rango_alto": rango_alto,
        "nivel": 1,
        "confianza": "Alta — dato real de Amazon",
        "color": "green",
        "snapshots_count": 0,
        "snapshots_needed": 0,
        "fuente": "Badge Amazon 'comprado el mes pasado'",
        "calibrado_usuario": False,
        "desglose": [
            {"señal": "Badge Amazon (dato real)", "valor": f"{badge_compras}+ comprado el mes pasado", "peso": "fuente única"},
            {"señal": "Rango del bucket", "valor": f"{rango_bajo}–{rango_alto}", "peso": "punto medio"},
        ],
    }


def _nivel_reviews_fallback(num_reseñas: int | None, is_best_seller: bool = False) -> dict:
    """Nivel 5 (último recurso): estimación por reseñas calibrada para amazon.es.

    Sin BSR no es posible una estimación fiable. Solo da un orden de magnitud.
    Usa bandas escalonadas basadas en el volumen acumulado de reseñas.
    Confianza siempre BAJA — se muestra en rojo con aviso explícito en UI.
    """
    aviso_bs = " · badge #1 más vendido" if is_best_seller else ""

    if not num_reseñas:
        if is_best_seller:
            return {
                "ventas_estimadas": 30,
                "rango_bajo": 10,
                "rango_alto": 100,
                "nivel": 5,
                "confianza": "Baja — badge #1 más vendido sin BSR ni reseñas",
                "color": "red",
                "snapshots_count": 0,
                "snapshots_needed": 20,
                "fuente": "Estimación orientativa sin datos suficientes",
                "calibrado_usuario": False,
            }
        # Sin ningún dato — mínimo absoluto
        return {
            "ventas_estimadas": 2,
            "rango_bajo": 1,
            "rango_alto": 3,
            "nivel": 5,
            "confianza": "Baja — sin BSR ni reseñas",
            "color": "red",
            "snapshots_count": 0,
            "snapshots_needed": 20,
            "fuente": "Estimación orientativa sin datos suficientes",
            "calibrado_usuario": False,
        }

    # Bandas escalonadas calibradas para amazon.es
    # (bajo, alto) según tramos de reseñas acumuladas
    if num_reseñas <= 10:
        rango_bajo, rango_alto = 3, 8
    elif num_reseñas <= 50:
        rango_bajo, rango_alto = 8, 25
    elif num_reseñas <= 200:
        rango_bajo, rango_alto = 20, 60
    elif num_reseñas <= 500:
        rango_bajo, rango_alto = 50, 120
    else:
        rango_bajo, rango_alto = 100, 300

    # Boost por bestseller (×1.8, no ×2 para no inflar en exceso)
    if is_best_seller:
        rango_bajo = round(rango_bajo * 1.8)
        rango_alto = round(rango_alto * 1.8)

    # Penalización por rating bajo (< 3.5)
    # Nota: el rating no se recibe en este fallback; se aplica fuera si se tiene
    ventas_estimadas = round((rango_bajo + rango_alto) / 2)

    return {
        "ventas_estimadas": ventas_estimadas,
        "rango_bajo": rango_bajo,
        "rango_alto": rango_alto,
        "nivel": 5,
        "confianza": f"Baja — estimado por {num_reseñas} reseñas{aviso_bs}",
        "color": "red",
        "snapshots_count": 0,
        "snapshots_needed": 20,
        "fuente": f"Solo reseñas ({num_reseñas}), sin BSR disponible",
        "calibrado_usuario": False,
    }


async def _nivel2_historial(session: AsyncSession, comparacion_id: int, bsr: int) -> dict | None:
    """Nivel 2: historial de drops (requiere >= 20 snapshots del ASIN)."""
    from app.models import BsrSnapshot

    ahora = datetime.utcnow()
    hace_30d = ahora - timedelta(days=30)

    stmt = select(BsrSnapshot).where(
        BsrSnapshot.comparacion_id == comparacion_id,
        BsrSnapshot.checked_at >= hace_30d,
    ).order_by(BsrSnapshot.checked_at.asc())
    res = await session.execute(stmt)
    snapshots = res.scalars().all()
    num_snapshots = len(snapshots)

    if num_snapshots < 20:
        return None

    # El conteo de caídas de BSR solo es válido con muestreo INTRADÍA: cada
    # venta provoca una caída, pero si solo medimos 1 vez/día no podemos contar
    # las caídas intermedias y subestimamos gravemente. Exigimos >=1.5 muestras
    # por día de media; si no, devolvemos None y se cae a la curva calibrada.
    span_dias = max(
        (snapshots[-1].checked_at - snapshots[0].checked_at).total_seconds() / 86400.0,
        0.5,
    )
    muestras_por_dia = num_snapshots / span_dias
    if muestras_por_dia < 1.5:
        return None

    # Caídas observadas extrapoladas a una ventana mensual completa.
    drops = sum(
        1 for i in range(1, len(snapshots))
        if snapshots[i].bsr < snapshots[i - 1].bsr
    )
    # Cada caída ≈ varias ventas no observadas entre muestras (más a mejor BSR).
    mult = 3.0 if bsr < 1000 else (2.0 if bsr < 5000 else (1.5 if bsr < 20000 else 1.0))
    # Extrapola las caídas observadas a 30 días según la cobertura temporal.
    drops_30d = drops * (30.0 / span_dias)
    ventas = round(drops_30d * mult)
    if ventas <= 0:
        return None

    return {
        "ventas_estimadas": ventas,
        "rango_bajo": round(ventas * 0.8),
        "rango_alto": round(ventas * 1.5),
        "nivel": 2,
        "confianza": f"Media-Alta — {num_snapshots} obs · {muestras_por_dia:.1f}/día",
        "color": "orange",
        "snapshots_count": num_snapshots,
        "snapshots_needed": 0,
        "fuente": f"Historial de drops BSR ({num_snapshots} obs, {muestras_por_dia:.1f}/día)",
        "calibrado_usuario": False,
        "desglose": [
            {"señal": "Caídas de BSR observadas", "valor": f"{drops}", "peso": f"{span_dias:.0f} días"},
            {"señal": "Extrapolado a 30 días", "valor": f"{drops_30d:.0f} caídas", "peso": "cobertura temporal"},
            {"señal": "Ventas por caída", "valor": f"×{mult:.1f}", "peso": f"según BSR #{bsr:,}"},
        ],
    }


async def _get_category_multiplier_from_db(session: AsyncSession, categoria_raw: str, mercado: str) -> float | None:
    """Lee un multiplicador calibrado de la tabla category_multipliers."""
    from app.models import CategoryMultiplier
    try:
        stmt = select(CategoryMultiplier).where(
            CategoryMultiplier.categoria_raw == categoria_raw,
            CategoryMultiplier.mercado == mercado,
        )
        res = await session.execute(stmt)
        row = res.scalar_one_or_none()
        if row:
            return row.ratio
    except Exception:
        pass
    return None


async def _nivel3_lookup(
    session: AsyncSession,
    bsr: int,
    bsr_categoria: str | None,
    num_reseñas: int | None,
    mercado: str,
    comparacion_id: int,
) -> dict:
    """Nivel 3: curva BSR fija + interpolación logarítmica.

    Enfoque simple y gratis: no aprende nada de tus datos (eso requería un
    volumen que la app no tendrá y era frágil). Para subcategorías raras se
    enruta a una categoría conocida por palabras clave; si no, curva genérica.
    """
    cat_norm = _route_categoria(bsr_categoria or "")
    tabla = LOOKUP.get(cat_norm, LOOKUP["default"])
    mult = MARKET_MULTIPLIERS.get(mercado, MARKET_MULTIPLIERS["amazon.es"])

    # Factor de corrección por reseñas (ajuste menor sobre la base lookup)
    fr = _factor_reseñas(num_reseñas)

    # Factor tendencia (si hay >= 5 snapshots últimos 7d)
    ft = 1.0
    try:
        from app.models import BsrSnapshot
        hace_7d = datetime.utcnow() - timedelta(days=7)
        stmt = select(BsrSnapshot).where(
            BsrSnapshot.comparacion_id == comparacion_id,
            BsrSnapshot.checked_at >= hace_7d,
        ).order_by(BsrSnapshot.checked_at.asc())
        res = await session.execute(stmt)
        snaps = res.scalars().all()
        if len(snaps) >= 5:
            bsr_inicio = snaps[0].bsr
            bsr_fin = snaps[-1].bsr
            if bsr_inicio > 0:
                cambio_pct = (bsr_inicio - bsr_fin) / bsr_inicio  # positivo = bajó BSR = mejora
                if cambio_pct > 0.15:
                    ft = 1.20
                elif cambio_pct > 0.05:
                    ft = 1.10
                elif cambio_pct < -0.15:
                    ft = 0.80
                elif cambio_pct < -0.05:
                    ft = 0.90
    except Exception:
        pass

    ventas_interp = log_interp(bsr, tabla, mult)
    fs = seasonality_index(bsr_categoria, None)

    # Multiplicador calibrado por categoría+mercado (mediana de ventas_reales/tabla,
    # acotado). Corrige el sesgo de la curva genérica para esa categoría concreta
    # con datos reales acumulados. Antes se calculaba pero NUNCA se leía.
    fc = 1.0
    try:
        fc_db = await _get_category_multiplier_from_db(session, bsr_categoria or "", mercado)
        if fc_db and fc_db > 0:
            fc = fc_db
    except Exception:
        pass

    ventas_bsr = ventas_interp * fr * ft * fs * fc

    desglose = [
        {"señal": "Tabla BSR (interpolación log)", "valor": f"{ventas_interp:.0f}", "peso": f"base {cat_norm}"},
        {"señal": "Factor reseñas", "valor": f"×{fr:.2f}", "peso": "ajuste"},
        {"señal": "Tendencia BSR 7d", "valor": f"×{ft:.2f}", "peso": "ajuste"},
        {"señal": "Estacionalidad del mes", "valor": f"×{fs:.2f}", "peso": "ajuste"},
        {"señal": "Calibración categoría (BD)", "valor": f"×{fc:.2f}", "peso": "ajuste real"},
    ]

    # Señal independiente: velocidad de reseñas. Si existe, se combina (60/40
    # a favor del BSR) para reducir varianza.
    ventas_final_f = ventas_bsr
    rv = None
    try:
        rv = await _review_velocity_estimate(session, comparacion_id, bsr_categoria)
    except Exception:
        rv = None
    if rv:
        ventas_rv, detalle_rv = rv
        ventas_final_f = ventas_bsr * 0.60 + ventas_rv * 0.40
        desglose.append({"señal": "Velocidad de reseñas (independiente)", "valor": f"{ventas_rv:.0f}", "peso": detalle_rv})
        desglose.append({"señal": "Combinación BSR/reseñas", "valor": f"{ventas_final_f:.0f}", "peso": "60% BSR / 40% reseñas"})

    ventas_final = max(1, round(ventas_final_f))

    confianza = "Media ±15-20%" if bsr < 5000 else "Baja ±20-30%"
    color = "orange" if bsr < 10000 else "red"
    cat_label = cat_norm if cat_norm != "default" else "categoría genérica"

    return {
        "ventas_estimadas": ventas_final,
        "rango_bajo": round(ventas_final * 0.75),
        "rango_alto": round(ventas_final * 1.25),
        "nivel": 3,
        "confianza": confianza,
        "color": color,
        "snapshots_count": 0,
        "snapshots_needed": 0,
        "fuente": f"Tabla BSR amazon.es · {cat_label} · BSR #{bsr:,}",
        "calibrado_usuario": False,
        "desglose": desglose,
    }


async def _load_calibration_points(
    session: AsyncSession,
    bsr_categoria: str | None,
    mercado: str,
) -> tuple[list[tuple[float, float, float]], int, bool, str]:
    """Carga puntos (bsr, ventas_desestacionalizadas, peso) para ajustar la curva.

    Pooling jerárquico: primero categoría+mercado; si no llega al mínimo, añade
    la misma categoría en cualquier mercado (reescalando por multiplicador de
    mercado); como último recurso, todo el mercado. Las ventas se
    desestacionalizan dividiendo por el índice del mes en que se observaron.

    Devuelve (puntos, n_usuario_manual, hay_dato_usuario, nivel_pooling).
    """
    from app.models import BsrCalibrationData

    cat_norm = normalizar_categoria(bsr_categoria or "")
    cat_raw = bsr_categoria or cat_norm

    def _to_point(r, mercado_destino: str) -> tuple[float, float, float] | None:
        if not r.bsr_en_el_momento or r.bsr_en_el_momento <= 0 or not r.ventas_reales_mes:
            return None
        peso = CALIB_SOURCE_WEIGHTS.get(r.fuente, 1.0)
        # Reescala mercado→destino si el registro es de otro mercado
        m_origen = r.mercado or "amazon.es"
        if m_origen != mercado_destino:
            f_o = MARKET_MULTIPLIERS.get(m_origen, 1.0)
            f_d = MARKET_MULTIPLIERS.get(mercado_destino, 1.0)
            if f_o <= 0:
                return None
            ventas = r.ventas_reales_mes * (f_d / f_o)
            peso *= 0.6  # menos fiable al cruzar mercados
        else:
            ventas = float(r.ventas_reales_mes)
        # Desestacionaliza por el mes de observación
        mes_obs = (r.checked_at or datetime.utcnow()).month
        s = seasonality_index(cat_raw, mes_obs)
        if s > 0:
            ventas = ventas / s
        return (float(r.bsr_en_el_momento), ventas, peso)

    async def _fetch(filtros) -> list:
        stmt = select(BsrCalibrationData).where(
            BsrCalibrationData.fuente.in_(["badge_amazon", "usuario_manual"]),
            *filtros,
        )
        return (await session.execute(stmt)).scalars().all()

    # Nivel 1: categoría + mercado exactos
    regs = await _fetch([
        BsrCalibrationData.categoria == cat_raw,
        BsrCalibrationData.mercado == mercado,
    ])
    pooling = "categoría+mercado"
    puntos = [p for r in regs if (p := _to_point(r, mercado))]
    n_user = sum(1 for r in regs if r.fuente == "usuario_manual")

    if sum(w for *_, w in puntos) < CALIB_MIN_WEIGHT or len(puntos) < CALIB_MIN_POINTS:
        # Nivel 2: misma categoría, cualquier mercado (reescalado)
        regs2 = await _fetch([BsrCalibrationData.categoria == cat_raw])
        puntos = [p for r in regs2 if (p := _to_point(r, mercado))]
        n_user = sum(1 for r in regs2 if r.fuente == "usuario_manual")
        pooling = "categoría (multi-mercado)"

    hay_user = n_user > 0
    return puntos, n_user, hay_user, pooling


async def _nivel4_calibracion(
    session: AsyncSession,
    bsr: int,
    bsr_categoria: str | None,
    mercado: str,
) -> dict | None:
    """Nivel 4: curva potencial BSR→ventas ajustada con datos reales.

    Ajusta `ventas = a·BSR^(-b)` por regresión ponderada sobre los datos de
    calibración (badge + usuario), capturando la PENDIENTE propia de cada
    categoría en lugar de escalar una curva genérica. Aplica estacionalidad
    del mes actual al proyectar.
    """
    cat_norm = normalizar_categoria(bsr_categoria or "")

    puntos, n_user, hay_user, pooling = await _load_calibration_points(session, bsr_categoria, mercado)
    fit = _fit_powerlaw(puntos)
    if not fit:
        return None
    a, b, n, r2 = fit

    ventas_base = _powerlaw_sales(a, b, bsr)
    fs = seasonality_index(bsr_categoria, None)
    ventas_cal = round(ventas_base * fs)
    if ventas_cal <= 0:
        return None

    # Confianza por nº de datos, ajuste (r2) y presencia de ventas reales de usuario
    fuerte = (r2 >= 0.6 and n >= 8) or hay_user
    if hay_user:
        conf_txt = f"Alta — curva ajustada con {n} datos ({n_user} ventas reales tuyas) · R²={r2:.2f}"
        color = "green"
        amp = 0.18
    elif fuerte:
        conf_txt = f"Alta — curva ajustada con {n} badges reales · R²={r2:.2f}"
        color = "green"
        amp = 0.22
    else:
        conf_txt = f"Media-Alta — curva ajustada con {n} datos · R²={r2:.2f}"
        color = "orange"
        amp = 0.30

    return {
        "ventas_estimadas": ventas_cal,
        "rango_bajo": max(1, round(ventas_cal * (1 - amp))),
        "rango_alto": round(ventas_cal * (1 + amp)),
        "nivel": 4,
        "confianza": conf_txt,
        "color": color,
        "snapshots_count": 0,
        "snapshots_needed": 0,
        "fuente": f"Regresión calibrada [{pooling}] · {cat_norm} · BSR #{bsr:,}",
        "calibrado_usuario": hay_user,
        "desglose": [
            {"señal": "Curva potencial ventas=a·BSR^-b", "valor": f"a={a:.0f}, b={b:.2f}", "peso": "base"},
            {"señal": "Datos de calibración", "valor": f"{n} puntos ({n_user} reales tuyos), R²={r2:.2f}", "peso": pooling},
            {"señal": "Estacionalidad del mes", "valor": f"×{fs:.2f}", "peso": "ajuste"},
        ],
    }


async def _review_velocity_estimate(
    session: AsyncSession,
    comparacion_id: int,
    bsr_categoria: str | None,
) -> tuple[float, str] | None:
    """Estimación independiente del BSR: velocidad de reseñas nuevas/mes.

    Usa el histórico de snapshots (num_reseñas con fecha) para calcular reseñas
    nuevas por mes y traducirlas a ventas. Señal ortogonal a la del BSR, útil
    para reducir varianza combinándolas.
    """
    from app.models import BsrSnapshot

    hace_60d = datetime.utcnow() - timedelta(days=60)
    stmt = select(BsrSnapshot).where(
        BsrSnapshot.comparacion_id == comparacion_id,
        BsrSnapshot.checked_at >= hace_60d,
        BsrSnapshot.num_reseñas.isnot(None),
    ).order_by(BsrSnapshot.checked_at.asc())
    snaps = (await session.execute(stmt)).scalars().all()
    if len(snaps) < 2:
        return None

    primero, ultimo = snaps[0], snaps[-1]
    dias = (ultimo.checked_at - primero.checked_at).total_seconds() / 86400.0
    if dias < 5:
        return None
    delta = (ultimo.num_reseñas or 0) - (primero.num_reseñas or 0)
    if delta < 0:
        return None  # reseñas que bajan = dato sucio
    reseñas_mes = delta / dias * 30.0
    ventas = reseñas_mes * REVIEW_TO_SALES
    if ventas <= 0:
        return None
    detalle = f"{delta} reseñas en {dias:.0f}d → {reseñas_mes:.1f}/mes ×{REVIEW_TO_SALES:.0f}"
    return ventas, detalle


def _nivel3b_badge_bsr(badge_compras: int, ventas_bsr: int) -> dict:
    """Nivel 3b (nuevo): combina badge Amazon + tabla BSR con ponderación 60/40.

    Se usa cuando el producto tiene tanto badge_compras como BSR pero sin
    calibración BD disponible. Da más peso al badge (dato real de Amazon).
    Confianza media-alta por combinar dos fuentes independientes.
    """
    # Rango del badge
    rango = BUCKET_RANGES.get(badge_compras, (badge_compras, badge_compras * 2))
    ventas_badge = round((rango[0] + rango[1]) / 2)

    # Combinación ponderada 60% badge / 40% BSR tabla
    ventas_combinadas = round(ventas_badge * 0.60 + ventas_bsr * 0.40)

    # El rango combina ambas fuentes con margen conservador
    rango_bajo = round(min(rango[0], ventas_bsr * 0.75) * 0.9)
    rango_alto = round(max(rango[1], ventas_bsr * 1.25) * 1.1)

    return {
        "ventas_estimadas": ventas_combinadas,
        "rango_bajo": max(1, rango_bajo),
        "rango_alto": rango_alto,
        "nivel": 4,  # se reporta como nivel 4 en la cascada
        "confianza": "Media-Alta — badge Amazon + tabla BSR (60/40)",
        "color": "orange",
        "snapshots_count": 0,
        "snapshots_needed": 0,
        "fuente": "Badge Amazon (60%) + tabla BSR amazon.es (40%)",
        "calibrado_usuario": False,
        "desglose": [
            {"señal": "Badge Amazon (dato real)", "valor": f"{ventas_badge}", "peso": "60%"},
            {"señal": "Tabla BSR", "valor": f"{ventas_bsr}", "peso": "40%"},
            {"señal": "Combinación", "valor": f"{ventas_combinadas}", "peso": "60/40"},
        ],
    }


def _aplicar_variaciones(res: dict | None, num_variaciones: int | None) -> dict | None:
    """Reparte la estimación entre las variaciones del listado padre.

    El BSR/badge se asignan al ASIN PADRE y agregan las ventas de TODAS las
    variaciones (talla/color). En arbitrage compras una variación concreta, así
    que dividimos con amortiguación (la variación popular vende más que 1/n):
    factor = 1/(1 + 0.5·(n-1)), acotado a un mínimo de 0.2.
    """
    if not res or not num_variaciones or num_variaciones <= 1:
        return res
    factor = max(0.2, 1.0 / (1.0 + 0.5 * (num_variaciones - 1)))
    for k in ("ventas_estimadas", "rango_bajo", "rango_alto"):
        if k in res and isinstance(res[k], (int, float)):
            res[k] = max(1, round(res[k] * factor))
    res["fuente"] = f"{res.get('fuente', '')} · ÷{num_variaciones} variaciones (×{factor:.2f})"
    if isinstance(res.get("desglose"), list):
        res["desglose"].append({
            "señal": "Reparto por variaciones del listado",
            "valor": f"×{factor:.2f}", "peso": f"{num_variaciones} variaciones",
        })
    return res


async def estimar_ventas(
    session: AsyncSession,
    comparacion_id: int,
    bsr: int | None,
    bsr_categoria: str | None,
    badge_compras: int | None,
    num_reseñas: int | None,
    mercado: str = "amazon.es",
    is_best_seller: bool = False,
    num_variaciones: int | None = None,
) -> dict | None:
    """Función principal pública. Evalúa la cascada y retorna el mejor nivel disponible.

    Orden de evaluación:
      4  — Calibración global BD (requiere BSR)
      3b — Badge + tabla BSR combinados (requiere badge + BSR)
      1  — Badge solo (funciona sin BSR)
      2  — Historial drops (requiere BSR + ≥20 snapshots)
      3  — Lookup table sola (requiere BSR)
      5  — Reseñas (último recurso)

    Retorno: dict con ventas_estimadas, rango_bajo, rango_alto, nivel,
             confianza, color, snapshots_count, snapshots_needed,
             fuente (nuevo), calibrado_usuario (nuevo).
    """
    # Contar snapshots actuales para mostrar progreso en UI
    snapshots_count = 0
    try:
        from app.models import BsrSnapshot
        hace_30d = datetime.utcnow() - timedelta(days=30)
        stmt = select(BsrSnapshot).where(
            BsrSnapshot.comparacion_id == comparacion_id,
            BsrSnapshot.checked_at >= hace_30d,
        )
        res = await session.execute(stmt)
        snapshots_count = len(res.scalars().all())
    except Exception:
        pass

    # ── Nivel 4: calibración global BD (requiere BSR) ────────────────────────
    if bsr:
        try:
            n4 = await _nivel4_calibracion(session, bsr, bsr_categoria, mercado)
            if n4:
                n4["snapshots_count"] = snapshots_count
                return _aplicar_variaciones(n4, num_variaciones)
        except Exception as e:
            log.debug("[sales_estimation] nivel4 error: %s", e)

    # ── Nivel 3b: badge + BSR combinados (requiere ambos, sin calibración BD) ─
    if badge_compras and bsr:
        try:
            n3_base = await _nivel3_lookup(session, bsr, bsr_categoria, num_reseñas, mercado, comparacion_id)
            n3b = _nivel3b_badge_bsr(badge_compras, n3_base["ventas_estimadas"])
            n3b["snapshots_count"] = snapshots_count
            n3b["snapshots_needed"] = max(0, 20 - snapshots_count)
            return _aplicar_variaciones(n3b, num_variaciones)
        except Exception as e:
            log.debug("[sales_estimation] nivel3b error: %s", e)

    # ── Nivel 1: badge solo (dato real Amazon, funciona sin BSR) ─────────────
    if badge_compras:
        n1 = _nivel1_badge(badge_compras)
        n1["snapshots_count"] = snapshots_count
        n1["snapshots_needed"] = max(0, 20 - snapshots_count)
        return _aplicar_variaciones(n1, num_variaciones)

    # ── Sin BSR: intentar primero VELOCIDAD de reseñas (señal que sí correlaciona
    #    con ventas, ~65%), y solo si no hay histórico caer al fallback por total
    #    de reseñas (que correlaciona mal). ──────────────────────────────────
    if not bsr:
        try:
            rv = await _review_velocity_estimate(session, comparacion_id, bsr_categoria)
        except Exception:
            rv = None
        if rv:
            ventas_rv, detalle_rv = rv
            ventas_rv = max(1, round(ventas_rv))
            n5v = {
                "ventas_estimadas": ventas_rv,
                "rango_bajo": max(1, round(ventas_rv * 0.6)),
                "rango_alto": round(ventas_rv * 1.6),
                "nivel": 5,
                "confianza": "Media-Baja — velocidad de reseñas (sin BSR)",
                "color": "orange",
                "snapshots_count": snapshots_count,
                "snapshots_needed": 0,
                "fuente": f"Velocidad de reseñas nuevas/mes (sin BSR) · {detalle_rv}",
                "calibrado_usuario": False,
                "desglose": [
                    {"señal": "Velocidad de reseñas", "valor": f"{ventas_rv}", "peso": detalle_rv},
                ],
            }
            return _aplicar_variaciones(n5v, num_variaciones)
        return _aplicar_variaciones(
            _nivel_reviews_fallback(num_reseñas, is_best_seller=is_best_seller), num_variaciones)

    # ── Nivel 2: historial de drops (requiere BSR + ≥20 snapshots) ───────────
    try:
        n2 = await _nivel2_historial(session, comparacion_id, bsr)
        if n2:
            return _aplicar_variaciones(n2, num_variaciones)
    except Exception as e:
        log.debug("[sales_estimation] nivel2 error: %s", e)

    # ── Nivel 3: lookup table calibrada (requiere BSR) ────────────────────────
    try:
        n3 = await _nivel3_lookup(session, bsr, bsr_categoria, num_reseñas, mercado, comparacion_id)
        n3["snapshots_count"] = snapshots_count
        n3["snapshots_needed"] = max(0, 20 - snapshots_count)
        return _aplicar_variaciones(n3, num_variaciones)
    except Exception as e:
        log.debug("[sales_estimation] nivel3 error: %s", e)

    return None


async def actualizar_category_multiplier(
    session: AsyncSession,
    categoria_raw: str,
    mercado: str,
) -> None:
    """Recalcula y guarda el multiplicador calibrado para una categoría+mercado."""
    from app.models import BsrCalibrationData, CategoryMultiplier

    cat_norm = normalizar_categoria(categoria_raw)
    tabla = LOOKUP.get(cat_norm, LOOKUP["default"])

    stmt = select(BsrCalibrationData).where(
        BsrCalibrationData.categoria == categoria_raw,
        BsrCalibrationData.mercado == mercado,
        BsrCalibrationData.fuente.in_(["badge_amazon", "usuario_manual"]),
    )
    res = await session.execute(stmt)
    registros = res.scalars().all()

    if len(registros) < 3:
        return

    ratios = []
    for r in registros:
        base = log_interp(r.bsr_en_el_momento, tabla, 1.0)
        if base > 0:
            # Desestacionaliza la venta observada por el mes en que se midió,
            # igual que en la regresión, para no contaminar el ratio.
            mes_obs = (r.checked_at or datetime.utcnow()).month
            s = seasonality_index(r.categoria or categoria_raw, mes_obs)
            ventas_des = r.ventas_reales_mes / s if s > 0 else float(r.ventas_reales_mes)
            ratios.append(ventas_des / base)

    if not ratios:
        return

    # Acota el ratio a la banda válida: protege contra picos de pocos datos.
    ratio = min(CATEGORY_MULT_CLAMP[1], max(CATEGORY_MULT_CLAMP[0], statistics.median(ratios)))

    stmt_existing = select(CategoryMultiplier).where(
        CategoryMultiplier.categoria_raw == categoria_raw,
        CategoryMultiplier.mercado == mercado,
    )
    res_existing = await session.execute(stmt_existing)
    existing = res_existing.scalar_one_or_none()

    if existing:
        existing.ratio = ratio
        existing.num_samples = len(ratios)
        existing.updated_at = datetime.utcnow()
    else:
        session.add(CategoryMultiplier(
            categoria_raw=categoria_raw,
            mercado=mercado,
            ratio=ratio,
            num_samples=len(ratios),
        ))


# ── Backtest: mide el error de cada método contra los datos de verdad ─────────
async def backtest_estimacion(session: AsyncSession, solo_usuario: bool = False) -> dict:
    """Valida la estimación dejando-uno-fuera (leave-one-out) contra el ground truth.

    Para cada registro de calibración (ventas reales conocidas) compara:
      • tabla       — la curva genérica LOOKUP (método antiguo)
      • regresion   — la curva potencial ajustada con el RESTO de datos (método nuevo)
    Reporta MAPE (error porcentual absoluto medio) y el error logarítmico mediano
    (factor de error típico, p.ej. 1.4× = se equivoca de media un 40%).

    `solo_usuario=True` evalúa solo contra ventas reales reportadas por usuarios
    (ground truth más fiable que el punto medio del badge).
    """
    from app.models import BsrCalibrationData

    fuentes = ["usuario_manual"] if solo_usuario else ["badge_amazon", "usuario_manual"]
    stmt = select(BsrCalibrationData).where(BsrCalibrationData.fuente.in_(fuentes))
    registros = [r for r in (await session.execute(stmt)).scalars().all()
                 if r.bsr_en_el_momento and r.bsr_en_el_momento > 0 and r.ventas_reales_mes]

    if len(registros) < CALIB_MIN_POINTS + 1:
        return {
            "ok": False,
            "motivo": f"Datos insuficientes para backtest ({len(registros)}). "
                      f"Se necesitan al menos {CALIB_MIN_POINTS + 1}.",
            "n_total": len(registros),
        }

    def _verdad_desestacional(r) -> float:
        mes = (r.checked_at or datetime.utcnow()).month
        s = seasonality_index(r.categoria, mes)
        return r.ventas_reales_mes / s if s > 0 else float(r.ventas_reales_mes)

    metodos = {"tabla": [], "regresion": []}
    cobertura_regresion = 0

    for i, r in enumerate(registros):
        cat = r.categoria
        mercado = r.mercado or "amazon.es"
        verdad = _verdad_desestacional(r)
        if verdad <= 0:
            continue

        # --- método tabla (genérico) ---
        cat_norm = normalizar_categoria(cat or "")
        tabla = LOOKUP.get(cat_norm, LOOKUP["default"])
        mult = MARKET_MULTIPLIERS.get(mercado, 1.0)
        pred_tabla = log_interp(r.bsr_en_el_momento, tabla, mult)
        if pred_tabla > 0:
            metodos["tabla"].append((verdad, pred_tabla))

        # --- método regresión (ajustado con el resto: leave-one-out) ---
        otros = [
            (rr.bsr_en_el_momento,
             _verdad_desestacional(rr) * (mult / MARKET_MULTIPLIERS.get(rr.mercado or "amazon.es", 1.0)),
             CALIB_SOURCE_WEIGHTS.get(rr.fuente, 1.0))
            for j, rr in enumerate(registros)
            if j != i
            and normalizar_categoria(rr.categoria or "") == cat_norm
            and rr.bsr_en_el_momento and rr.bsr_en_el_momento > 0 and rr.ventas_reales_mes
        ]
        fit = _fit_powerlaw(otros)
        if fit:
            a, b, _, _ = fit
            pred_reg = _powerlaw_sales(a, b, r.bsr_en_el_momento)
            if pred_reg > 0:
                metodos["regresion"].append((verdad, pred_reg))
                cobertura_regresion += 1

    def _metricas(pares: list[tuple[float, float]]) -> dict:
        if not pares:
            return {"n": 0}
        apes = [abs(p - v) / v for v, p in pares]            # error porcentual absoluto
        logerr = [abs(math.log(p / v)) for v, p in pares]    # error en log → factor
        return {
            "n": len(pares),
            "mape_pct": round(statistics.mean(apes) * 100, 1),
            "mape_mediana_pct": round(statistics.median(apes) * 100, 1),
            "factor_error_tipico": round(math.exp(statistics.median(logerr)), 2),
        }

    res_tabla = _metricas(metodos["tabla"])
    res_reg = _metricas(metodos["regresion"])

    mejora = None
    if res_tabla.get("mape_pct") and res_reg.get("mape_pct"):
        mejora = round(res_tabla["mape_pct"] - res_reg["mape_pct"], 1)

    return {
        "ok": True,
        "n_total": len(registros),
        "solo_usuario": solo_usuario,
        "tabla_generica": res_tabla,
        "regresion_calibrada": res_reg,
        "cobertura_regresion": cobertura_regresion,
        "mejora_mape_puntos": mejora,
        "interpretacion": (
            f"La regresión calibrada reduce el MAPE en {mejora} puntos respecto a la tabla genérica."
            if mejora is not None and mejora > 0 else
            "Aún no hay suficientes datos de calibración para que la regresión supere a la tabla; "
            "seguirá mejorando según se acumulen ventas reales."
        ),
    }
