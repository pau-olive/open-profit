from difflib import SequenceMatcher
def procesar_modelo(modelo: str) -> str:
    """
    Normaliza y concatena modelos que están divididos en varias partes,
    por ejemplo, "B-MODEL" seguido de "I-MODEL".
    """
    # Normaliza el modelo
    modelo = modelo.lower().strip()
    
    # Si encontramos múltiples partes de un modelo (con "B-MODEL" y "I-MODEL"), las concatenamos
    partes_modelo = modelo.split(" ")
    modelo_completo = " ".join(partes_modelo)
    
    return modelo_completo
def similitud(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()

def comparar_atributos(base: dict, candidato: dict) -> dict:
    """
    Reglas de comparación mejoradas:
    - Coincidencia exacta de marca, modelo y peso → 
    - Solo modelo coincide (sin marca ni peso) → 
    - Modelo ≠ modelo base → 
    - No hay modelo → 
    - Marca distinta (si está presente) → 
    - Modelo muy similar (>90%) y misma marca → 
    - Coincidencia de atributos: al menos el 70% de los atributos coinciden → 
    - Coincidencia de modelo similar >80% → 
    """

    base_marca = base.get("BRAND", "").lower()
    base_modelo = procesar_modelo(base.get("MODEL", ""))  # Usamos la función procesar_modelo
    base_peso = base.get("WEIGHT", "").lower()

    cand_marca = candidato.get("BRAND", "").lower()
    cand_modelo = procesar_modelo(candidato.get("MODEL", ""))  # Usamos la función procesar_modelo
    cand_peso = candidato.get("WEIGHT", "").lower()

    # Regla 1: Coincidencia exacta
    if cand_marca == base_marca and cand_modelo == base_modelo and cand_peso == base_peso:
        return {"resultado": True, "razon": "Coincidencia exacta de todos los atributos"}

    # Regla 2: Solo modelo coincide (marca y peso ausentes)
    if cand_modelo == base_modelo and not cand_marca and not cand_peso:
        return {"resultado": True, "razon": "Modelo coincide, marca y peso ausentes"}

    # Regla 3: Comparación por similitud (>90%) del modelo y misma marca
    if cand_modelo and base_modelo and similitud(cand_modelo, base_modelo) > 0.9 and cand_marca == base_marca:
        return {"resultado": True, "razon": "Modelo muy similar y marca igual"}

    # Regla 4: Coincidencia parcial del modelo (si el modelo está contenido dentro del modelo base)
    if base_modelo in cand_modelo or cand_modelo in base_modelo:
        return {"resultado": True, "razon": "El modelo candidato está contenido dentro del modelo base"}

    # Regla 5: Coincidencia de atributos: al menos el 70% de los atributos coinciden
    atributos_base = [base_marca, base_modelo, base_peso]
    atributos_candidato = [cand_marca, cand_modelo, cand_peso]
    
    atributos_coincidentes = sum([1 for b, c in zip(atributos_base, atributos_candidato) if b == c])
    porcentaje_coincidencia = (atributos_coincidentes / len(atributos_base)) * 100
    
    if porcentaje_coincidencia >= 70:
        return {"resultado": True, "razon": f"Coincidencia del {porcentaje_coincidencia}% de los atributos"}

    # Regla 6: Coincidencia parcial del modelo: similitud mayor al 80% pero no exactamente igual
    if similitud(cand_modelo, base_modelo) > 0.8 and cand_modelo != base_modelo:
        return {"resultado": True, "razon": "Modelo muy similar (>80%) pero no exactamente igual"}

    # Regla 7: Modelo diferente
    if cand_modelo != base_modelo:
        return {"resultado": False, "razon": "Modelo distinto"}

    # Regla 8: Modelo ausente
    if not cand_modelo:
        return {"resultado": False, "razon": "No hay modelo"}

    # Regla 9: Marca distinta
    if cand_marca and cand_marca != base_marca:
        return {"resultado": False, "razon": "Marca distinta"}

    return {"resultado": False, "razon": "No cumple ninguna regla"}