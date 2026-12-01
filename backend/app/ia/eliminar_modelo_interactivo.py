import os
import shutil

def eliminar_modelo(model_name):
    # Buscar las carpetas en la ruta correcta
    modelo_path_docker = f"/app/ia/modelo_{model_name}"  # Ruta dentro de Docker
    modelo_path_local = f"app/ia/modelo_{model_name}"    # Ruta local

    # Eliminar en Docker
    if os.path.exists(modelo_path_docker):
        print(f"Eliminando modelo en Docker: {modelo_path_docker}")
        shutil.rmtree(modelo_path_docker)  # Elimina el modelo dentro del contenedor

    # Eliminar en el sistema local
    if os.path.exists(modelo_path_local):
        print(f"Eliminando modelo local: {modelo_path_local}")
        shutil.rmtree(modelo_path_local)  # Elimina el modelo en la máquina local
    else:
        print(f"No se encontró el modelo: {modelo_path_local}")

if __name__ == "__main__":
    # Listar modelos disponibles
    modelos_disponibles = ["distilbert", "roberta", "deberta"]
    
    # Mostrar las opciones de modelos
    print("Modelos disponibles para eliminar:")
    for i, modelo in enumerate(modelos_disponibles, 1):
        print(f"{i}. {modelo}")
    
    # Preguntar al usuario qué modelo desea eliminar
    try:
        seleccion = int(input("Ingresa el número del modelo que deseas eliminar: "))
        if seleccion < 1 or seleccion > len(modelos_disponibles):
            print("Opción no válida.")
        else:
            modelo_a_eliminar = modelos_disponibles[seleccion - 1]
            eliminar_modelo(modelo_a_eliminar)
            print(f"Modelo {modelo_a_eliminar} eliminado con éxito.")
    except ValueError:
        print("Por favor, ingresa un número válido.")
