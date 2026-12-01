import os

INPUT = os.path.join(os.path.dirname(__file__), "dataset_extra.txt")
OUTPUT = os.path.join(os.path.dirname(__file__), "dataset_corregido.txt")

mapa_etiquetas = {
    "0": "O",
    "1": "B-BRAND",
    "11": "I-BRAND",
    "2": "B-MODEL",
    "22": "I-MODEL",
    "3": "B-WEIGHT",
    "33": "I-WEIGHT"
}
traduccion_humana = {
    "O": "Otro",
    "B-BRAND": "Marca",
    "I-BRAND": "Marca",
    "B-MODEL": "Modelo",
    "I-MODEL": "Modelo",
    "B-WEIGHT": "Atributo",
    "I-WEIGHT": "Atributo"
}

def cargar_bloques(path):
    bloques = []
    with open(path, encoding="utf-8") as f:
        bloque = []
        for linea in f:
            linea = linea.strip()
            if not linea:
                if bloque:
                    bloques.append(bloque)
                    bloque = []
            else:
                bloque.append(linea)
        if bloque:
            bloques.append(bloque)
    return bloques

def mostrar_bloque(bloque):
    tokens = [line.split()[0] for line in bloque]
    etiquetas = [line.split()[1] for line in bloque]
    traduccion = [traduccion_humana.get(e, e) for e in etiquetas]

    print("\nProducto:")
    for tok, tr in zip(tokens, traduccion):
        print(f"   {tok:<25} → {tr}")

    print("\nCategorías posibles: [1] Marca  [11] Marca (cont.)  [2] Modelo  [22] Modelo (cont.)  [3] Atributo  [33] Atributo (cont.)  [0] Otro")

def modo_editar(bloque):
    tokens = [line.split()[0] for line in bloque]
    nuevas_etiquetas = []

    etiqueta_anterior = "O"

    for token in tokens:
        while True:
            entrada = input(f"¿Qué es '{token}'? [1=Marca, 2=Modelo, 3=Atributo, 0=Otro]: ").strip()
            if entrada in mapa_etiquetas:
                actual = mapa_etiquetas[entrada]

                # Si es la misma categoría que la anterior, aplicamos I- automáticamente
                if actual.startswith("B-") and actual == etiqueta_anterior.replace("I-", "B-"):
                    actual = actual.replace("B-", "I-")

                nuevas_etiquetas.append(actual)
                etiqueta_anterior = actual
                break
            else:
                print("Opción inválida. Usa 1, 2, 3 o 0.")
    return [f"{tok} {etq}" for tok, etq in zip(tokens, nuevas_etiquetas)]

def revisar_bloques(bloques):
    restantes = bloques.copy()

    for i, bloque in enumerate(bloques):
        mostrar_bloque(bloque)
        accion = input("¿Es correcto? ([s]=Sí / [n]=No / [e]=Editar / [q]=Quitar): ").strip().lower()

        if accion == "s":
            guardar_append([bloque], OUTPUT)
            restantes.remove(bloque)
            print("Guardado en dataset_corregido.txt")

        elif accion == "e":
            corregido = modo_editar(bloque)
            guardar_append([corregido], OUTPUT)
            restantes.remove(bloque)
            print("Corregido y guardado en dataset_corregido.txt")

        elif accion == "n":
            print("Saltado (queda para más tarde)")

        elif accion == "q":
            print("Eliminado (no se guarda ni se vuelve a mostrar)")
            restantes.remove(bloque)

        else:
            print("Opción no válida, se vuelve a mostrar luego")

        # Actualizar dataset_extra.txt después de cada acción
        guardar_restantes(restantes, INPUT)


def guardar_append(bloques, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for bloque in bloques:
            for linea in bloque:
                f.write(linea + "\n")
            f.write("\n")

def guardar_restantes(bloques, path):
    with open(path, "w", encoding="utf-8") as f:
        for bloque in bloques:
            for linea in bloque:
                f.write(linea + "\n")
            f.write("\n")
import csv

def importar_csv_a_dataset(csv_path, output_path, dataset_path):
    if not os.path.exists(csv_path):
        print(f"No se encontró el archivo {csv_path}")
        return

    bloques = []
    bloque_actual = []

    with open(csv_path, encoding="utf-8") as f:
        reader = csv.reader(f)
        headers = next(reader)  # token, etiqueta
        for row in reader:
            if not row or not row[0].strip():
                if bloque_actual:
                    bloques.append(bloque_actual)
                    bloque_actual = []
            else:
                token = row[0].strip()
                etiqueta = row[1].strip()
                if token and etiqueta:
                    bloque_actual.append(f"{token} {etiqueta}")
        if bloque_actual:
            bloques.append(bloque_actual)

    if not bloques:
        print("El CSV no contenía datos válidos.")
        return

    guardar_append(bloques, output_path)
    print(f"{len(bloques)} bloques importados desde CSV a dataset_corregido.txt")

    # Eliminar también de dataset_extra.txt
    if os.path.exists(dataset_path):
        existentes = cargar_bloques(dataset_path)
        restantes = []
        for b in existentes:
            tokens = [line.split()[0] for line in b]
            texto = " ".join(tokens).lower()
            bloque_importado = [" ".join(line.split()[0] for line in blk).lower() for blk in bloques]
            if texto not in bloque_importado:
                restantes.append(b)
        guardar_restantes(restantes, dataset_path)
        print("Bloques eliminados de dataset_extra.txt")

if __name__ == "__main__":

    bloques = cargar_bloques(INPUT)
    print(f"\n{len(bloques)} productos cargados para revisión.")

    opcion_extra = input("¿Deseas crear un archivo con productos nuevos para anotar manualmente? (s/n): ").strip().lower()
    if opcion_extra == "s":
        try:
            cantidad = int(input("¿Cuántos productos deseas mover a productos_100.txt?: "))
        except ValueError:
            print("Número no válido.")
            exit()

        # Leer los corregidos
        corregidos = set()
        if os.path.exists(OUTPUT):
            with open(OUTPUT, "r", encoding="utf-8") as f:
                bloque = []
                for linea in f:
                    linea = linea.strip()
                    if linea:
                        token = linea.split()[0]
                        bloque.append(token)
                    else:
                        if bloque:
                            texto_original = " ".join(bloque).lower()
                            corregidos.add(texto_original)
                            bloque = []

        # Seleccionar los no corregidos
        nuevos = []
        for bloque in bloques:
            tokens = [line.split()[0] for line in bloque]
            texto = " ".join(tokens).lower()
            if texto not in corregidos:
                nuevos.append(texto)

        from app.ia.normalizar_titulo import normalizar_titulo_producto

        seleccion = nuevos[:cantidad]
        archivo_salida = os.path.join(os.path.dirname(__file__), "productos_100.txt")
        with open(archivo_salida, "w", encoding="utf-8") as f:
            for nombre in seleccion:
                nombre_normalizado = normalizar_titulo_producto(nombre)
                f.write(nombre_normalizado + "\n")

        print(f"Se han guardado {len(seleccion)} productos nuevos en productos_100.txt.")

        # Eliminar de dataset_extra.txt
        nuevos_restantes = []
        for bloque in bloques:
            tokens = [line.split()[0] for line in bloque]
            texto = " ".join(tokens).lower()
            if texto not in seleccion:
                nuevos_restantes.append(bloque)

        guardar_restantes(nuevos_restantes, INPUT)
        print("Productos seleccionados eliminados de dataset_extra.txt.")
        exit()

    opcion_importar = input("¿Deseas importar anotaciones desde CSV manual? (s/n): ").strip().lower()
    if opcion_importar == "s":
        csv_path = os.path.join(os.path.dirname(__file__), "para_anotar_manual.csv")
        importar_csv_a_dataset(csv_path, OUTPUT, INPUT)
        exit()

    revisar_bloques(bloques)
    print("\nRevisión terminada.")
