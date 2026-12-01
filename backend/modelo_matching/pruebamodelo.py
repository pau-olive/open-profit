import re
import unicodedata
import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.metrics.pairwise import cosine_similarity
import os
from functools import lru_cache

try:
    from fuzzywuzzy import fuzz
    FUZZY_AVAILABLE = True
except ImportError:
    FUZZY_AVAILABLE = False


# =========================
# CONFIGURACIÓN DINÁMICA DE UMBRALES
# =========================
CONFIG_UMBRALES = {
    "umbral_base": 0.82,
    "umbral_codigo": 0.75,
    "umbral_memoria": 0.80,
    "umbral_modelo": 0.82,
    "fuzzy_minimo": 62
}

def actualizar_umbrales(config: dict):
    """Actualiza los umbrales de la IA dinámicamente"""
    global CONFIG_UMBRALES
    CONFIG_UMBRALES = {
        "umbral_base": config.get("umbral_base", 0.80),
        "umbral_codigo": config.get("umbral_codigo", 0.70),
        "umbral_memoria": config.get("umbral_memoria", 0.78),
        "umbral_modelo": config.get("umbral_modelo", 0.80),
        "fuzzy_minimo": config.get("fuzzy_minimo", 55)
    }
    print(f"Umbrales actualizados: {CONFIG_UMBRALES}")


# =========================
# MODELO (SE MANTIENE)
# =========================
# Carga el modelo afinado local (finetune_products.py lo genera en product-matcher-mpnet/).
# Si no existe, usa el modelo base multilingüe de Hugging Face (KS_MATCHER_BASE_MODEL).
model_path = os.path.join(os.path.dirname(__file__), "product-matcher-mpnet")
if not os.path.isdir(model_path):
    model_path = os.getenv("KS_MATCHER_BASE_MODEL", "sentence-transformers/paraphrase-multilingual-mpnet-base-v2")
model = SentenceTransformer(model_path)


# =========================
# CATEGORÍAS GLOBALES
# =========================
CATEGORIAS = {
    "movil": ["iphone", "galaxy", "pixel", "xiaomi", "oneplus", "fold", "flip"],
    "laptop": ["macbook", "laptop", "notebook", "xps", "legion", "rog", "zephyrus", "yoga"],
    "auriculares": ["airpods", "buds", "headphones", "earbuds", "wh1000", "wf1000", "xm"],
    "zapatillas": ["nike", "adidas", "yeezy", "samba", "air force", "dunk", "new balance"],
    "ropa": ["jeans", "vaquero", "camiseta", "sudadera", "pantalon"],
    "comida": ["nutella", "cerveza", "cola", "red bull", "patatas", "galicia", "damm"],
    "mueble": ["ikea", "estanteria", "sofa", "cama", "sillon", "mesa", "billy"],
    "hardware": ["rtx", "gpu", "graphics", "nvidia", "amd"],
    "consola": ["playstation", "ps5", "xbox", "nintendo"],
}


# =========================
# SINÓNIMOS
# =========================
SINONIMOS = {
    # Colores básicos — inglés
    "black": "negro",
    "phantom": "negro",
    "obsidian": "negro",
    "midnight": "negro",
    "graphite": "negro",

    "white": "blanco",
    "snow": "blanco",
    "pearl": "blanco",

    "silver": "plateado",
    "grey": "gris",
    "gray": "gris",

    "blue": "azul",
    "navy": "azul",

    "red": "rojo",
    "crimson": "rojo",

    "green": "verde",
    "emerald": "verde",

    "pink": "rosa",
    "rose": "rosa",

    "purple": "morado",
    "violet": "morado",
    "lavender": "lavanda",

    "gold": "dorado",
    "golden": "dorado",

    # Titanio (común en móviles)
    "titanium": "titanio",
    "desert titanium": "titanio desierto",
    "natural titanium": "titanio natural",

    # Idiomas / marketing
    "zero": "cero",
    "classic": "clasico",
    "clasico": "clasico",
    "originals": "original",
    "coke": "cocacola",
    "coca cola": "cocacola",

    # Tecnología
    "usb-c": "usbc",
    "usb c": "usbc",
    "pro max": "promax",
    "pro-max": "promax",

    # Generaciones textuales
    "gen2": "gen2",
    "2nd": "gen2",
    "segunda": "gen2",
    "gen3": "gen3",
    "3rd": "gen3",
    "tercera": "gen3",

    # Materiales
    "leather": "cuero",
    "suede": "ante",

    # Marcas/posesivos comunes
    "lay": "lays",

    # ── Alemán ──────────────────────────────────────────────────
    # Colores
    "schwarz": "negro",
    "weiss": "blanco",
    "grau": "gris",
    "silber": "plateado",
    "blau": "azul",
    "rot": "rojo",
    "grun": "verde",       # ü → u por transliteración previa
    "grune": "verde",
    "rosa": "rosa",
    "lila": "morado",
    "violett": "morado",
    "golden": "dorado",
    # Materiales / variantes móviles
    "natur": "natural",
    "titan": "titanio",
    "titangrau": "titanio gris",
    "titanblau": "titanio azul",
    "titanschwarz": "titanio negro",
    "naturlich": "natural",
    # Medidas
    "zoll": "pulgadas",
    "gb": "gb",
    "tb": "tb",
    # Palabras de ruido (stopwords alemanas frecuentes en títulos)
    "mit": None,
    "und": None,
    "fur": None,
    "von": None,
    "zur": None,
    "bei": None,
    "ohne": None,
    "inkl": None,
    "inklusiv": None,
    "modell": None,
    "neu": None,
    "jahre": None,
    "garantie": None,
    # Periféricos / categorías
    "kopfhorer": "auriculares",   # Kopfhörer → kopfhorer tras transliteración
    "kopfhorer": "auriculares",
    "headset": "auriculares",
    "waschmaschine": "lavadora",
    "fernseher": "televisor",
    "laptop": "portatil",
    "notebook": "portatil",
    "handy": "movil",
    "smartphone": "movil",
    "tablet": "tablet",
    "kamera": "camara",
    "drucker": "impresora",
    "lautsprecher": "altavoz",

    # ── Francés ─────────────────────────────────────────────────
    # Colores
    "noir": "negro",
    "blanc": "blanco",
    "gris": "gris",
    "argent": "plateado",
    "bleu": "azul",
    "rouge": "rojo",
    "vert": "verde",
    "verte": "verde",
    "rose": "rosa",
    "mauve": "morado",
    "violet": "morado",
    "or": "dorado",
    "dore": "dorado",
    # Materiales / variantes
    "naturel": "natural",
    "titane": "titanio",
    "nuit": "noche",          # "bleu nuit" → "azul noche"
    # Medidas
    "pouces": "pulgadas",
    "go": "gb",               # Giga-octet = GB
    "to": "tb",               # Tera-octet = TB
    # Generaciones
    "generation": "generacion",
    "eme": None,              # 2ème → solo queda el número
    # Palabras de ruido
    "avec": None,
    "pour": None,
    "sans": None,
    "neuf": None,
    "nouveau": None,
    "nouvelle": None,
    "serie": "serie",
    # Categorías
    "casque": "auriculares",
    "ecouteurs": "auriculares",
    "telephone": "movil",
    "portable": "portatil",
    "ordinateur": "ordenador",
    "tablette": "tablet",
    "imprimante": "impresora",
    "televiseur": "televisor",

    # ── Italiano ────────────────────────────────────────────────
    # Colores
    "nero": "negro",
    "bianco": "blanco",
    "grigio": "gris",
    "argento": "plateado",
    "blu": "azul",
    "rosso": "rojo",
    "verde": "verde",
    "rosa": "rosa",
    "viola": "morado",
    "oro": "dorado",
    "dorato": "dorado",
    # Materiales / variantes
    "naturale": "natural",
    "titanio": "titanio",
    "siderale": "sideral",
    # Medidas
    "pollici": "pulgadas",
    # Palabras de ruido
    "con": None,
    "per": None,
    "senza": None,
    "nuovo": None,
    "nuova": None,
    "serie": "serie",
    # Categorías
    "cuffie": "auriculares",
    "auricolari": "auriculares",
    "telefono": "movil",
    "portatile": "portatil",
    "computer": "ordenador",
    "stampante": "impresora",
    "televisore": "televisor",
    # Ediciones
    "digitale": "digital",
    "edizione": "edition",

    # ── Neerlandés (NL/BE) ──────────────────────────────────────
    "zwart": "negro",
    "wit": "blanco",
    "grijs": "gris",
    "zilver": "plateado",
    "blauw": "azul",
    "rood": "rojo",
    "groen": "verde",
    "goud": "dorado",
    "inch": "pulgadas",
    "nieuw": None,
}


STOPWORDS = {
    "edition", "version", "nuevo", "china",
    "pack", "lata", "latas", "tarro", "bote",
    "wireless", "noise", "cancelacion", "fit",
    "energy", "og", "now",
    "s",  # posesivo suelto tras limpiar apóstrofes (Lay's -> lay s)
}


_SHORT_TOKENS_OK = {
    "pro", "max", "ultra", "plus", "lite", "mini", "og",
    "ps5", "ps4", "xbox",
    "usb", "usbc", "typec",
}


_BRAND_SINGLE_TOKEN_OK = {
    # Si solo coincide la marca, dejamos que el embedding decida (evita falsos negativos típicos)
    "lays", "danone", "oreo", "bosch", "nike", "adidas", "apple", "sony",
    "samsung", "xiaomi", "kindle", "rolex", "omega", "canon", "nikon",
}


def _es_unidad_o_medida(tok: str) -> bool:
    # Unidades típicas que NO deben contarse como códigos de modelo
    return bool(re.fullmatch(r"\d+(ml|cl|l|g|kg|cm|mm|w|v|hz|mah|gb)", tok))


def _es_pack(tok: str) -> bool:
    # Pack multiplicativo: 24x33, 12x45, 6x1l, etc.
    return bool(re.fullmatch(r"\d+x\d+(ml|cl|l|g|kg)?", tok))


def _es_codigo_modelo(tok: str) -> bool:
    """Heurística: 'wh1000xm5', 'sms4hvi01e', '126610ln', etc.

    Evita confundir medidas (33ml, 2048gb) o packs (24x33) con códigos.
    """
    if not tok or len(tok) < 5:
        return False
    if _es_unidad_o_medida(tok) or _es_pack(tok):
        return False
    # Debe tener letras y dígitos
    if not (re.search(r"[a-z]", tok) and re.search(r"\d", tok)):
        return False
    # Excluir tokens muy genéricos del tipo '2024' (solo dígitos ya está fuera)
    return True


# =========================
# NORMALIZACIÓN
# =========================
def normalizar_unidades(texto):
    # cl -> ml (1 cl = 10 ml)
    texto = re.sub(
        r"(\d+)\s*cl\b",
        lambda m: str(int(m.group(1)) * 10) + "ml",
        texto
    )
    texto = re.sub(r"(\d+)\s*ml\b", r"\1ml", texto)

    texto = re.sub(
        r"(\d+)\s*tb\b",
        lambda m: str(int(m.group(1)) * 1024) + "gb",
        texto
    )

    texto = re.sub(r"(\d+)\s*gb\b", r"\1gb", texto)

    texto = re.sub(
        r"(\d+)\s*kg\b",
        lambda m: str(int(m.group(1)) * 1000) + "g",
        texto
    )

    texto = re.sub(r"(\d+)\s*g\b", r"\1g", texto)
    return texto



def _transliterar(texto: str) -> str:
    """ö→o, ü→u, é→e, etc. Mantiene caracteres ascii intactos."""
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")


def normalizar(texto):
    texto = texto.lower()
    # Transliterar caracteres Unicode antes de limpiar (ü→u, é→e, ö→o…)
    texto = _transliterar(texto)
    # Normalizaciones útiles para variantes
    texto = texto.replace("+", " plus ")
    # "sin lector (discos)" suele equivaler a Digital Edition
    texto = re.sub(r"\bsin\s+lector(\s+discos)?\b", " digital ", texto)
    texto = normalizar_unidades(texto)
    texto = re.sub(r"[^a-z0-9 ]", " ", texto)
    texto = re.sub(r"\s+", " ", texto).strip()

    palabras = []
    for p in texto.split():
        p = SINONIMOS.get(p, p)
        if p is None:            # entrada marcada como ruido en SINONIMOS
            continue
        if p not in STOPWORDS:
            palabras.append(p)

    return " ".join(palabras)


def tokens_significativos(texto_norm: str) -> set:
    """Tokens útiles para exigir solape real entre productos."""
    tokens = set()
    for t in texto_norm.split():
        if t in STOPWORDS:
            continue
        if t in _SHORT_TOKENS_OK:
            tokens.add(t)
            continue
        # Permitir tokens cortos si parecen código (ps5, wh1000xm5...)
        if _es_codigo_modelo(t) or (len(t) >= 3 and re.search(r"[a-z]", t) and re.search(r"\d", t)):
            tokens.add(t)
            continue
        if len(t) < 4:
            continue
        # Evitar tokens puramente numéricos (años, cantidades sueltas)
        if t.isdigit():
            continue
        tokens.add(t)
    return tokens


# =========================
# CATEGORÍA
# =========================
def detectar_categoria(texto):
    scores = {}
    for cat, kws in CATEGORIAS.items():
        scores[cat] = sum(1 for k in kws if k in texto)

    mejor = max(scores, key=scores.get)

    if scores[mejor] == 0:
        return "desconocido"

    return mejor


# =========================
# CLAVES DURAS
# =========================
def extraer_claves(texto):
    gen = None

    # Detectar "gen2", "gen 2", "2nd gen", etc. (si aparece explícito)
    m = re.search(r"\bgen\s*(\d{1,2})\b", texto)
    if m:
        gen = f"gen{m.group(1)}"
    else:
        m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\s*gen\b", texto)
        if m:
            gen = f"gen{m.group(1)}"
    
    # Memoria
    memoria = re.findall(r"(\d+)gb", texto)
    memoria = sorted(set(memoria))
    
    # Variantes
    variantes = set(re.findall(r"\b(pro|max|ultra|promax|slim|digital|disc|plus|lite|mini|xl)\b", texto))
    
    # Dimensiones físicas
    dimensiones = re.findall(r"(\d{2,3})x(\d{2,3})", texto)
    
    # Códigos de modelo (filtrados): wh1000xm5, 126610ln, sms4hvi01e, etc.
    toks = texto.split()
    candidatos = set(re.findall(r"\b[a-z0-9]{4,}\b", texto))
    # Unir patrón tipo "wh 1000xm5" -> "wh1000xm5"
    for i in range(len(toks) - 1):
        a = toks[i]
        b = toks[i + 1]
        if re.fullmatch(r"[a-z]{1,3}", a) and re.fullmatch(r"\d[a-z0-9]{3,}", b):
            candidatos.add(a + b)
    codigos = sorted({c for c in candidatos if _es_codigo_modelo(c)})

    # Modelos numéricos (3-6 dígitos) (permitir extras tipo '24 105' sin forzar igualdad total)
    modelos = re.findall(r"\b\d{3,6}\b", texto)
    modelos = sorted(set(modelos))
    
    return {
        "gen": gen,
        "memoria": memoria,
        "variantes": variantes,
        "dimensiones": dimensiones,
        "modelos": modelos,
        "codigos": codigos,
    }


def claves_incompatibles(a, b):
    """Versión genérica sin depender de categorías"""
    
    # Generación: si AMBOS tienen, deben coincidir
    if a["gen"] and b["gen"] and a["gen"] != b["gen"]:
        return True, "DISTINTO (generación)"
    
    # Memoria: si AMBOS tienen, debe haber intersección
    if a["memoria"] and b["memoria"] and not (set(a["memoria"]) & set(b["memoria"])):
        return True, "DISTINTO (memoria)"
    
    # Dimensiones: si AMBOS tienen, debe haber intersección
    if a["dimensiones"] and b["dimensiones"] and not (set(a["dimensiones"]) & set(b["dimensiones"])):
        return True, "DISTINTO (dimensiones)"

    # Códigos alfa-numéricos: si AMBOS tienen y no comparten ninguno, son distintos
    if a.get("codigos") and b.get("codigos") and not (set(a["codigos"]) & set(b["codigos"])):
        return True, "DISTINTO (código modelo)"
    
    # Modelos numéricos: si AMBOS tienen y no comparten ninguno, son distintos
    if a["modelos"] and b["modelos"] and not (set(a["modelos"]) & set(b["modelos"])):
        return True, "DISTINTO (modelo numérico)"
    
    # Variantes: si AMBOS especifican variante y difieren, son distintos
    if a["variantes"] and b["variantes"] and a["variantes"] != b["variantes"]:
        return True, "DISTINTO (variante)"
    
    return False, ""



# =========================
# EMBEDDING
# =========================
def sim_embedding(a, b):
    ea = _embed_cached(a)
    eb = _embed_cached(b)
    return cosine_similarity([ea], [eb])[0][0]


@lru_cache(maxsize=20000)
def _embed_cached(texto_norm: str):
    # Cachear embeddings por texto normalizado reduce coste al comparar 1 proveedor vs muchos resultados
    return model.encode(texto_norm)


# =========================
# SCORING COMBINADO
# =========================
def calcular_score_final(a_norm, b_norm, ka, kb):
    """Score combinado sin depender de categorías"""
    
    # 1. Jaccard (coincidencia de palabras)
    palabras_a = set(a_norm.split())
    palabras_b = set(b_norm.split())
    jaccard = len(palabras_a & palabras_b) / len(palabras_a | palabras_b) if palabras_a or palabras_b else 0
    
    # 2. Embedding semántico
    sim_emb = sim_embedding(a_norm, b_norm)
    
    # 3. Penalización por claves numéricas diferentes
    penalizacion = 1.0
    
    # Si hay generación en ambos y no coincide, penaliza fuerte
    if ka["gen"] and kb["gen"] and ka["gen"] != kb["gen"]:
        penalizacion *= 0.3  # Reduce el score a 30%
    
    # Si hay memoria en ambos y no hay intersección
    if ka["memoria"] and kb["memoria"] and not (set(ka["memoria"]) & set(kb["memoria"])):
        penalizacion *= 0.4
    
    # Si hay dimensiones en ambos y no hay intersección
    if ka["dimensiones"] and kb["dimensiones"] and not (set(ka["dimensiones"]) & set(kb["dimensiones"])):
        penalizacion *= 0.4
    
    # Si hay modelos numéricos y no hay intersección
    if ka["modelos"] and kb["modelos"] and not (set(ka["modelos"]) & set(kb["modelos"])):
        penalizacion *= 0.5

    # Si hay códigos de modelo y no hay intersección
    if ka.get("codigos") and kb.get("codigos") and not (set(ka["codigos"]) & set(kb["codigos"])):
        penalizacion *= 0.3
    
    # Score final: promedio ponderado con penalización
    # 30% palabras + 70% embedding, multiplicado por penalización
    score = ((jaccard * 0.30) + (sim_emb * 0.70)) * penalizacion
    
    return score, jaccard, sim_emb, penalizacion

# =========================
# MOTOR FINAL
# =========================
def son_mismo_producto(a, b):
    # Rechazar accesorios/recambios "compatibles con X"
    if re.search(r"\bcompatible[s]?\s+(con|with|para|for)\b", a.lower()):
        return False, "DISTINTO (accesorio compatible, no el producto original)"

    a_norm = normalizar(a)
    b_norm = normalizar(b)

    ka = extraer_claves(a_norm)
    kb = extraer_claves(b_norm)

    distinto, razon = claves_incompatibles(ka, kb)
    if distinto:
        return False, razon

    # Exigir solape real de tokens significativos
    ta = tokens_significativos(a_norm)
    tb = tokens_significativos(b_norm)
    solape = ta & tb
    comparten_codigo = bool(set(ka.get("codigos", [])) & set(kb.get("codigos", [])))
    if not solape and not comparten_codigo:
        return False, "DISTINTO (sin tokens clave en común)"
    if len(solape) == 1 and not comparten_codigo:
        (tok,) = tuple(solape)
        if tok not in _BRAND_SINGLE_TOKEN_OK:
            return False, "DISTINTO (solape débil)"

    # Si el solape es solo de tokens genéricos (pro/max/mini) sin código, rechazar
    if solape and not comparten_codigo and solape.issubset(_SHORT_TOKENS_OK):
        return False, "DISTINTO (solape solo genérico)"

    # Fuzzy: útil, pero no debe tumbar coincidencias con código/modelo claro
    if FUZZY_AVAILABLE and not comparten_codigo:
        if fuzz.token_set_ratio(a_norm, b_norm) < CONFIG_UMBRALES["fuzzy_minimo"]:
            return False, "DISTINTO (fuzzy bajo)"

    # NUEVO: Calcular score combinado
    score_final, jaccard, sim_emb, penalizacion = calcular_score_final(a_norm, b_norm, ka, kb)

    # Penalizar si las categorías detectadas son distintas y ambas son conocidas
    cat_a = detectar_categoria(a_norm)
    cat_b = detectar_categoria(b_norm)
    if cat_a != "desconocido" and cat_b != "desconocido" and cat_a != cat_b:
        penalizacion *= 0.1
        score_final *= 0.1

    # Umbral dinámico: más permisivo si hay códigos/modelos compartidos; más estricto si no
    UMBRAL = CONFIG_UMBRALES["umbral_base"]
    if comparten_codigo:
        UMBRAL = CONFIG_UMBRALES["umbral_codigo"]
    elif ka["memoria"] and kb["memoria"] and (set(ka["memoria"]) & set(kb["memoria"])):
        UMBRAL = CONFIG_UMBRALES["umbral_memoria"]
    elif ka["modelos"] and kb["modelos"] and (set(ka["modelos"]) & set(kb["modelos"])):
        UMBRAL = CONFIG_UMBRALES["umbral_modelo"]

    if score_final >= UMBRAL:
        return True, f"MISMO (score: {score_final:.3f} >= {UMBRAL:.2f}, emb: {sim_emb:.3f}, jac: {jaccard:.3f}, pen: {penalizacion:.2f})"
    else:
        return False, f"DISTINTO (score: {score_final:.3f} < {UMBRAL:.2f}, emb: {sim_emb:.3f}, jac: {jaccard:.3f}, pen: {penalizacion:.2f})"

tests = [
    # 1-10: Cámaras fotográficas (variaciones mínimas)
    ("Canon EOS R5 Mark II Body", "Canon EOS R5 Mark II Body + Objetivo 24-105mm"),
    ("Sony A7R V Body Only", "Sony A7R V con Kit Objetivo 28-70mm"),
    ("Nikon Z9 Professional Body", "Nikon Z9 Body sin objetivo"),
    ("Fujifilm X-H2S Mirrorless", "Fujifilm X-H2S Cuerpo Negro"),
    ("Panasonic Lumix S1R Full Frame", "Panasonic Lumix S1R Cuerpo de Cámara"),
    ("Olympus OM-D E-M1 Mark III", "Olympus OM-D E-M1 Mark III Body"),
    ("Leica SL3 60MP Body", "Leica SL3 Cuerpo de Cámara"),
    ("Sigma fp L Full Frame", "Sigma fp L Cuerpo Compacto"),
    ("Hasselblad X2D 100C", "Hasselblad X2D 100C Body"),
    ("Pentax K-3 Mark III", "Pentax K-3 Mark III Monochrome"),

    # 11-20: Relojes de lujo
    ("Rolex Submariner Date 126610LN", "Rolex Submariner Date 126610LN Negro"),
    ("Omega Seamaster Diver 300M Blue", "Omega Seamaster Diver 300M Azul"),
    ("TAG Heuer Carrera Chronograph", "TAG Heuer Carrera Cronógrafo Negro"),
    ("Breitling Navitimer B01 Chronograph", "Breitling Navitimer B01 Cronógrafo"),
    ("Patek Philippe Nautilus 5711", "Patek Philippe Nautilus 5711/1A"),
    ("Audemars Piguet Royal Oak", "Audemars Piguet Royal Oak 15500"),
    ("IWC Portugieser Chronograph", "IWC Portugieser Cronógrafo Azul"),
    ("Cartier Santos de Cartier Medium", "Cartier Santos de Cartier Mediano"),
    ("Hublot Big Bang Unico Titanium", "Hublot Big Bang Unico Titanio"),
    ("Jaeger-LeCoultre Reverso Classic", "Jaeger-LeCoultre Reverso Clásico"),

    # 21-30: Bicicletas
    ("Specialized S-Works Tarmac SL8", "Specialized S-Works Tarmac SL8 Size 56"),
    ("Trek Madone SLR 9 Gen 8", "Trek Madone SLR 9 Generation 8"),
    ("Canyon Ultimate CF SLX 8 Disc", "Canyon Ultimate CF SLX 8 Di2"),
    ("Pinarello Dogma F Road Bike", "Pinarello Dogma F Bicicleta Carretera"),
    ("Cervelo R5 Dura-Ace Di2", "Cervelo R5 Dura-Ace Di2 2024"),
    ("Bianchi Oltre RC Dura-Ace", "Bianchi Oltre RC Dura-Ace Di2"),
    ("Giant TCR Advanced Pro 0", "Giant TCR Advanced Pro 0 Disc"),
    ("Scott Addict RC Ultimate", "Scott Addict RC Ultimate eTap"),
    ("Cannondale SuperSix Evo Hi-Mod", "Cannondale SuperSix Evo Hi-Mod 1"),
    ("BMC Teammachine SLR01 One", "BMC Teammachine SLR01 One eTap"),

    # 31-40: Instrumentos musicales profesionales
    ("Fender American Professional II Stratocaster", "Fender American Professional II Strat"),
    ("Gibson Les Paul Standard 60s Bourbon", "Gibson Les Paul Standard 60's Bourbon"),
    ("Martin D-28 Standard Acoustic", "Martin D-28 Standard Acoustic Guitar"),
    ("Yamaha C3X Grand Piano Polished Ebony", "Yamaha C3X Grand Piano Ebony Polished"),
    ("Roland RD-2000 Stage Piano", "Roland RD-2000 Digital Stage Piano"),
    ("Nord Stage 4 88 HA Keyboard", "Nord Stage 4 88 Hammer Action"),
    ("DW Collector's Series 5-Piece", "DW Collector's Series 5-Piece Drum Kit"),
    ("Pearl Masters Maple Complete", "Pearl Masters Maple Complete Kit"),
    ("Shure SM7B Vocal Microphone", "Shure SM7B Dynamic Microphone"),
    ("Neumann U87 Ai Studio Microphone", "Neumann U87 Ai Studio Condenser"),

    # 41-50: Equipamiento deportivo específico
    ("Wilson Pro Staff RF97 v13", "Wilson Pro Staff RF97 Autograph v13"),
    ("Babolat Pure Aero 2023 300g", "Babolat Pure Aero 2023 300 gramos"),
    ("Head Graphene 360+ Speed Pro", "Head Graphene 360+ Speed Pro 2022"),
    ("Yonex EZONE 98 2024 Blue", "Yonex EZONE 98 2024 Tour Blue"),
    ("Dunlop CX 200 Tour 18x20", "Dunlop CX 200 Tour 18x20 2023"),
    ("Prince Textreme Tour 95", "Prince Textreme Tour 95 18x20"),
    ("Asics Solution Speed FF 3", "Asics Solution Speed FF 3 Tennis"),
    ("NikeCourt Air Zoom Vapor Pro", "NikeCourt Air Zoom Vapor Pro 2024"),
    ("Adidas Barricade 13 Tennis Shoes", "Adidas Barricade 13 Clay Court"),
    ("New Balance Fresh Foam Lav", "New Balance Fresh Foam Lav v2"),

    # 51-60: Herramientas profesionales
    ("DeWalt DCD999B 20V Max Hammer Drill", "DeWalt DCD999B 20V Max XR Hammer Drill"),
    ("Milwaukee M18 Fuel Impact Driver", "Milwaukee M18 Fuel 1/4\" Impact Driver"),
    ("Makita XPH14Z 18V LXT Hammer Drill", "Makita XPH14Z 18V LXT Brushless Drill"),
    ("Bosch GSR18V-755CN 18V Drill Driver", "Bosch GSR18V-755CN Professional Drill"),
    ("Hilti SF 6H-A22 Cordless Drill", "Hilti SF 6H-A22 22V Cordless Drill"),
    ("Festool TID 18 Impact Driver", "Festool TID 18 Cordless Impact Driver"),
    ("Ryobi PBLID01B 18V Impact Driver", "Ryobi PBLID01B One+ Impact Driver"),
    ("Ridgid R8611506B 18V Drill", "Ridgid R8611506B Gen5X Hammer Drill"),
    ("Kobalt KDD 1424A-03 24V Max", "Kobalt KDD 1424A-03 24V Max XTR"),
    ("Craftsman V20 1/2\" Drill", "Craftsman V20 1/2\" Drill Driver Kit"),

    # 61-70: Maletas y equipaje
    ("Rimowa Original Cabin S Black", "Rimowa Original Cabin S Schwarz"),
    ("Samsonite Cosmolite 3.0 55cm", "Samsonite Cosmolite 3.0 55 cm"),
    ("Tumi Alpha 3 Expandable Carry-on", "Tumi Alpha 3 Expandable International"),
    ("Briggs & Riley Baseline Cabin", "Briggs & Riley Baseline Domestic"),
    ("Travelpro Maxlite 5 21\" Carry-on", "Travelpro Maxlite 5 21 Inch Carry-on"),
    ("Delsey Paris Helium Aero 55cm", "Delsey Paris Helium Aero 55 cm"),
    ("Victorinox Spectra 3.0 21\"", "Victorinox Spectra 3.0 21 Inch"),
    ("Hartmann Ascend Carry-on Spinner", "Hartmann Ascend International Spinner"),
    ("July Carry All Check-in L", "July Carry All Check-in Large"),
    ("Away The Carry-On Flex", "Away The Carry-On Flex Charcoal"),

    # 71-80: Telescopios y astronomía
    ("Celestron NexStar 8SE Telescope", "Celestron NexStar 8SE Computerized"),
    ("Meade LX200-ACF 10\" Telescope", "Meade LX200-ACF 10 Inch Telescope"),
    ("Orion SkyQuest XT10i IntelliScope", "Orion SkyQuest XT10i Dobsonian"),
    ("Sky-Watcher EvoStar 120 Pro ED", "Sky-Watcher EvoStar 120 ED APO"),
    ("William Optics ZenithStar 73", "William Optics ZenithStar 73 APO"),
    ("Explore Scientific ED127 Essential", "Explore Scientific ED127 FCD100"),
    ("Vixen AXD Mount on Porta Mount", "Vixen AXD Mount with Porta Mount"),
    ("iOptron CEM70 Center Balance", "iOptron CEM70 Center Balanced"),
    ("Astro-Physics 1100GTO Mount", "Astro-Physics 1100GTO German Equatorial"),
    ("Tele Vue NP127is Refractor", "Tele Vue NP127is 5\" APO Refractor"),

    # 81-90: Impresoras 3D profesionales
    ("Prusa MK4 3D Printer Kit", "Prusa MK4 3D Printer Fully Assembled"),
    ("Bambu Lab X1 Carbon Combo", "Bambu Lab X1 Carbon with AMS"),
    ("Ultimaker S7 Professional 3D", "Ultimaker S7 Professional Bundle"),
    ("Formlabs Form 3+ Resin Printer", "Formlabs Form 3+ with Form Wash"),
    ("Creality Ender 3 V3 SE", "Creality Ender 3 V3 SE 2024"),
    ("Anycubic Kobra 2 Pro", "Anycubic Kobra 2 Pro Fast Printing"),
    ("FlashForge Adventurer 5M Pro", "FlashForge Adventurer 5M Pro 2024"),
    ("Elegoo Saturn 3 Ultra 12K", "Elegoo Saturn 3 Ultra 12K MSLA"),
    ("Qidi Tech X-Max 3", "Qidi Tech X-Max 3 CoreXY"),
    ("Raise3D Pro3 Plus", "Raise3D Pro3 Plus Dual Extruder"),

    # 91-100: Drones profesionales
    ("DJI Mavic 3 Pro Cine Premium", "DJI Mavic 3 Pro Cine Premium Combo"),
    ("Autel Robotics EVO Lite+ Premium", "Autel Robotics EVO Lite+ Premium Bundle"),
    ("Parrot Anafi USA Government", "Parrot Anafi USA Government Edition"),
    ("Skydio X10 Enterprise Drone", "Skydio X10 Enterprise Edition"),
    ("Yuneec Typhoon H3 Hexacopter", "Yuneec Typhoon H3 Pro Hexacopter"),
    ("Holy Stone HS720E 4K Drone", "Holy Stone HS720E 4K GPS Drone"),
    ("Potensic Atom SE Fly More", "Potensic Atom SE Fly More Combo"),
    ("Ryze Tello EDU Programmable", "Ryze Tello EDU Programming Drone"),
    ("DJI Air 3 Fly More Combo", "DJI Air 3 Fly More Combo RC-N2"),
    ("Autel EVO Nano+ Premium", "Autel EVO Nano+ Premium Bundle"),

    # 101-110: Equipamiento de buceo
    ("Scubapro MK25 EVO/S620 Ti Regulator", "Scubapro MK25 EVO/S620 Titanium"),
    ("Aqualung Legend Elite Regulator", "Aqualung Legend Elite Diaphragm"),
    ("Cressi Start Pro BCD", "Cressi Start Pro Jacket BCD"),
    ("Mares Prestige BCD Hybrid", "Mares Prestige Hybrid BCD"),
    ("Suunto D5 Computer Watch", "Suunto D5 Titanium Computer"),
    ("Garmin Descent Mk3i Dive Computer", "Garmin Descent Mk3i Titanium"),
    ("Oceanic Geo 4.0 Computer", "Oceanic Geo 4.0 Air Integrated"),
    ("Shearwater Peregrine Dive Computer", "Shearwater Peregrine AI Computer"),
    ("Atomic Aquatics B2 Regulator", "Atomic Aquatics B2 Balanced Regulator"),
    ("Poseidon XStream Deep 600", "Poseidon XStream Deep 600 Regulator")
]


# =========================
# FUNCIÓN EXPORTABLE PARA AMAZON_SCRAPER
# =========================
def comparar_productos(producto_base: str, producto_amazon: str) -> dict:
    """
    Compara dos nombres de productos y determina si son el mismo.
    
    Args:
        producto_base: Nombre del producto base (proveedor)
        producto_amazon: Nombre del producto de Amazon
    
    Returns:
        {
            "son_mismo": bool,
            "razon": str,
            "score": float,
            "score_embedding": float,
            "score_jaccard": float,
            "penalizacion": float
        }
    """
    # Rechazar accesorios/recambios "compatibles con X" — no son el mismo producto que X
    base_lower = producto_base.lower()
    if re.search(r"\bcompatible[s]?\s+(con|with|para|for)\b", base_lower):
        return {
            "son_mismo": False,
            "razon": "DISTINTO (accesorio compatible, no el producto original)",
            "score": 0.0,
            "score_embedding": 0.0,
            "score_jaccard": 0.0,
            "penalizacion": 0.0
        }

    a_norm = normalizar(producto_base)
    b_norm = normalizar(producto_amazon)

    ka = extraer_claves(a_norm)
    kb = extraer_claves(b_norm)

    distinto, razon_incompat = claves_incompatibles(ka, kb)
    if distinto:
        return {
            "son_mismo": False,
            "razon": razon_incompat,
            "score": 0.0,
            "score_embedding": 0.0,
            "score_jaccard": 0.0,
            "penalizacion": 1.0
        }

    # Exigir solape real de tokens significativos
    ta = tokens_significativos(a_norm)
    tb = tokens_significativos(b_norm)
    solape = ta & tb
    comparten_codigo = bool(set(ka.get("codigos", [])) & set(kb.get("codigos", [])))
    if not solape and not comparten_codigo:
        return {
            "son_mismo": False,
            "razon": "DISTINTO (sin tokens clave en común)",
            "score": 0.0,
            "score_embedding": 0.0,
            "score_jaccard": 0.0,
            "penalizacion": 1.0
        }
    if len(solape) == 1 and not comparten_codigo:
        (tok,) = tuple(solape)
        if tok not in _BRAND_SINGLE_TOKEN_OK:
            return {
                "son_mismo": False,
                "razon": "DISTINTO (solape débil)",
                "score": 0.0,
                "score_embedding": 0.0,
                "score_jaccard": 0.0,
                "penalizacion": 1.0
            }

    # Si el solape es solo de tokens genéricos (pro/max/mini) sin código, rechazar
    if solape and not comparten_codigo and solape.issubset(_SHORT_TOKENS_OK):
        return {
            "son_mismo": False,
            "razon": "DISTINTO (solape solo genérico)",
            "score": 0.0,
            "score_embedding": 0.0,
            "score_jaccard": 0.0,
            "penalizacion": 1.0
        }

    # Fuzzy: útil, pero no debe tumbar coincidencias con código/modelo claro
    if FUZZY_AVAILABLE and not comparten_codigo:
        if fuzz.token_set_ratio(a_norm, b_norm) < CONFIG_UMBRALES["fuzzy_minimo"]:
            return {
                "son_mismo": False,
                "razon": "DISTINTO (fuzzy bajo)",
                "score": 0.0,
                "score_embedding": 0.0,
                "score_jaccard": 0.0,
                "penalizacion": 1.0
            }

    # Calcular score combinado
    score_final, jaccard, sim_emb, penalizacion = calcular_score_final(a_norm, b_norm, ka, kb)

    # Penalizar si las categorías detectadas son distintas y ambas son conocidas
    cat_a = detectar_categoria(a_norm)
    cat_b = detectar_categoria(b_norm)
    if cat_a != "desconocido" and cat_b != "desconocido" and cat_a != cat_b:
        penalizacion *= 0.1
        score_final *= 0.1

    UMBRAL = CONFIG_UMBRALES["umbral_base"]
    if comparten_codigo:
        UMBRAL = CONFIG_UMBRALES["umbral_codigo"]
    elif ka["memoria"] and kb["memoria"] and (set(ka["memoria"]) & set(kb["memoria"])):
        UMBRAL = CONFIG_UMBRALES["umbral_memoria"]
    elif ka["modelos"] and kb["modelos"] and (set(ka["modelos"]) & set(kb["modelos"])):
        UMBRAL = CONFIG_UMBRALES["umbral_modelo"]

    return {
        "son_mismo": score_final >= UMBRAL,
        "razon": f"MISMO (score: {score_final:.3f} >= {UMBRAL:.2f})" if score_final >= UMBRAL else f"DISTINTO (score: {score_final:.3f} < {UMBRAL:.2f})",
        "score": round(score_final, 3),
        "score_embedding": round(sim_emb, 3),
        "score_jaccard": round(jaccard, 3),
        "penalizacion": round(penalizacion, 2)
    }


if __name__ == "__main__":
    # Tests de validación
    print("Resultados v14 corregido (29/30 esperado):")
    for i, (a, b) in enumerate(tests, 1):
        es_mismo, razon = son_mismo_producto(a, b)
        etiqueta = "MISMO PRODUCTO" if es_mismo else "DISTINTO"
        print(f"Test {i:2d}: {etiqueta}")
        print(f"  A → {a}")
        print(f"  B → {b}")
        print(f"  → {razon}\n")
