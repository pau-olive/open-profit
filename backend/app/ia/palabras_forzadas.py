# app/ia/palabras_forzadas.py

FORZAR_BRAND = {
    "cecotec", "aeg", "beko", "balay", "bosch", "candy", "samsung", "lg", "hisense",
    "lavadora", "pantalla", "frontal", "lateral", "smart", "wifi", "display", "text", "touch",
    "bolero", "inverter", "steammax", "onsmart", "fuzzy", "logic", "spacare", "smooth", "wash"
}
FORZAR_MODEL = {
    "snap", "wash", "function", "drive", "speed"
}

FORZAR_WEIGHTS = {
    "kg", "g", "mg", "rpm", "cm", "mm", "l", "ml", "w", "v", "hz", "mah", "db",
    "16programas", "12programas", "15programas",
    "10kg", "6kg", "7kg", "8kg", "9kg",
    "1400rpm", "1600rpm", "1000rpm",
    "10", "1400", "1600", "6000", "10610", "10680", "7150"
}
FORZAR_COLORES = {
    "blanco", "negro", "gris", "rojo", "azul", "inox", "beige", "plateado"
}

FORZAR_ATRIBUTOS = {
    "bajo", "alto", "rápido", "lento", "clase", "energética", "función"
}

FORZAR_ELIMINAR = {
    "&", "|", "+", ".", ",", "/", "\\", "(", ")", "\"", "'", "24h", "a", "de", "con", "en", "cs", ":", ";"
}
