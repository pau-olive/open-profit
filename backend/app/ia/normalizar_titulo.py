import re

def normalizar_titulo_producto(texto: str, mostrar_logs: bool = False) -> str:
    original = texto
    texto = texto.lower()

    # Unir números con unidades (como 10kg, 10.5kg, etc.)
    texto = re.sub(r"(\d+(\.\d+)?)\s?(\w+)", r"\1\3", texto)

    # Patrones para normalizar unidades de medida y otros
    patrones = [
        (r"(\d+(\.\d+)?)\s?kg", r"\1kg"),
        (r"(\d+(\.\d+)?)\s?g", r"\1g"),
        (r"(\d+(\.\d+)?)\s?mg", r"\1mg"),
        (r"(\d+(\.\d+)?)\s?lb", r"\1lb"),
        (r"(\d+(\.\d+)?)\s?(litros|litro|l)", r"\1l"),
        (r"(\d+(\.\d+)?)\s?(mililitros|mililitro|ml)", r"\1ml"),
        (r"(\d+(\.\d+)?)\s?(pulgadas|pulgada|\"|''|inches|inch)", r"\1\""),
        (r"(\d+(\.\d+)?)\s?cm", r"\1cm"),
        (r"(\d+(\.\d+)?)\s?mm", r"\1mm"),
        (r"(\d+)\s?rpm", r"\1rpm"),
        (r"(\d+)\s?hz", r"\1hz"),
        (r"(\d+)\s?v", r"\1v"),
        (r"(\d+)\s?w", r"\1w"),
        (r"(\d+)\s?mah", r"\1mah"),
        (r"(\d+)\s?(gb|tb)", r"\1\2"),
        (r"(\d+)\s?fps", r"\1fps"),
        (r"(\d+)p", r"\1p"),
        (r"([48])\s?k", r"\1k"),
    ]

    # Aplicar cada patrón de normalización
    for patron, reemplazo in patrones:
        texto = re.sub(patron, reemplazo, texto)

    # Eliminar comas mal colocadas
    texto = re.sub(r"\s?,\s?", " ", texto)

    # Eliminar los guiones y otros caracteres no deseados
    texto = texto.replace("-", " ")  # Reemplazar guiones por espacios

    # Limpiar espacios extras
    texto = re.sub(r"\s+", " ", texto).strip()
    
    texto = re.sub(r"[^\w\s\-&]", "", texto)

    if mostrar_logs and texto != original.lower():
        print(f"[NORMALIZADO] '{original}' → '{texto}'")

    return texto

# Esta parte estaba mal indentada antes:
def limpiar_dataset_con_etiquetas(archivo_entrada: str, archivo_salida: str):
    with open(archivo_entrada, encoding="utf-8") as fin, open(archivo_salida, "w", encoding="utf-8") as fout:
        for linea in fin:
            linea = linea.strip()
            if not linea:
                fout.write("\n")
                continue
            try:
                token, etiqueta = linea.split()
            except ValueError:
                continue
            token_normalizado = normalizar_titulo_producto(token)
            if not token_normalizado.strip():
                continue
            fout.write(f"{token_normalizado} {etiqueta}\n")
