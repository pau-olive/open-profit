"""
Gestor de enlaces para agregar URLs de nuevos proveedores
"""
import json
import os
import csv
from datetime import datetime
from typing import List, Dict, Optional
from urllib.parse import urlparse

PLANS_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "static_scraping_plans.json")
)

OUTPUT_CSV = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "urls", "urls.csv")
)

def cargar_planes() -> Dict:
    """Carga la configuración de planes de scraping"""
    try:
        with open(PLANS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        raise ValueError(f"No se pudo cargar static_scraping_plans.json: {e}")

def guardar_planes(planes: Dict) -> None:
    """Guarda la configuración de planes de scraping"""
    try:
        os.makedirs(os.path.dirname(PLANS_PATH), exist_ok=True)
        with open(PLANS_PATH, "w", encoding="utf-8") as f:
            json.dump(planes, f, indent=2, ensure_ascii=False)
    except Exception as e:
        raise ValueError(f"No se pudo guardar static_scraping_plans.json: {e}")

def obtener_proveedores() -> List[Dict[str, str]]:
    """Obtiene la lista de proveedores disponibles"""
    planes = cargar_planes()
    proveedores = []
    for dominio, datos in planes.items():
        proveedores.append({
            "dominio": dominio,
            "nombre": datos.get("nombre", dominio),
            "logo_url": datos.get("logo_url", ""),
            "region": datos.get("region", ""),
        })
    return proveedores

def detectar_proveedor_por_url(url: str) -> Optional[str]:
    """Detecta el proveedor basándose en el dominio de la URL.
    Soporta el campo opcional 'dominio_real' en el plan para sitios cuyo dominio
    real difiere del nombre de clave del proveedor (ej: sportfiskeprylar.se → sportfishtackle.com).
    """
    try:
        parsed = urlparse(url)
        dominio = parsed.netloc.lower().replace("www.", "")

        planes = cargar_planes()
        for proveedor, plan in planes.items():
            # Comprobar alias/dominio_real primero
            dominio_real = plan.get("dominio_real", "").lower().replace("www.", "") if isinstance(plan, dict) else ""
            if dominio_real and (dominio_real in dominio or dominio in dominio_real):
                return proveedor
            # Coincidencia estándar por clave
            if proveedor.lower() in dominio or dominio in proveedor.lower():
                return proveedor
        return None
    except Exception:
        return None


def obtener_plan_por_url(url: str) -> Optional[Dict]:
    """Devuelve el plan del proveedor detectado para una URL."""
    proveedor = detectar_proveedor_por_url(url)
    if not proveedor:
        return None
    planes = cargar_planes()
    plan = planes.get(proveedor)
    if not isinstance(plan, dict):
        return None
    return {"provider": proveedor, "plan": plan}

def editar_proveedor(
    dominio: str,
    nombre: Optional[str] = None,
    logo_url: Optional[str] = None,
    region: Optional[str] = None,
    selectores: Optional[dict] = None,
) -> bool:
    """Actualiza nombre, logo, región y/o selectores de un proveedor existente."""
    if not dominio:
        raise ValueError("Se requiere un dominio")

    planes = cargar_planes()

    key_encontrada = None
    for k in planes.keys():
        if k.lower() == dominio.lower():
            key_encontrada = k
            break

    if not key_encontrada:
        raise ValueError(f"Proveedor '{dominio}' no encontrado")

    actualizado = False
    if nombre is not None:
        planes[key_encontrada]["nombre"] = nombre
        actualizado = True
    if logo_url is not None:
        planes[key_encontrada]["logo_url"] = logo_url
        actualizado = True
    if region is not None:
        planes[key_encontrada]["region"] = region
        actualizado = True
    if selectores:
        existing_sel = planes[key_encontrada].get("selectores", {})
        # Map KingStar keys → plans keys
        key_map = {
            "sel_nombre":       "nombre",
            "sel_precio":       "precio",
            "sel_imagen":       "imagen",
            "sel_precio_ficha": "precio_ficha",
        }
        for ks_key, plan_key in key_map.items():
            val = selectores.get(ks_key) or selectores.get(plan_key)
            if val:
                existing_sel[plan_key] = val
        # sel_container → apartados list
        container = selectores.get("sel_apartados") or selectores.get("sel_container")
        if container:
            planes[key_encontrada]["apartados"] = [container]
        planes[key_encontrada]["selectores"] = existing_sel
        actualizado = True

    if actualizado:
        guardar_planes(planes)

    return True

def _detect_region_from_domain(dominio: str) -> str:
    """Detect region code from domain TLD."""
    import re as _re
    _TLD_MAP = {"es": "es", "de": "de", "fr": "fr", "it": "it", "pt": "pt",
                "nl": "nl", "be": "be", "pl": "pl", "com": "com", "net": "com",
                "org": "com", "eu": "eu", "uk": "uk",
                "se": "se", "cz": "cz", "hu": "hu"}
    # co.uk style
    m = _re.search(r"\.co\.([a-z]{2})$", dominio.lower())
    if m:
        return _TLD_MAP.get(f"co.{m.group(1)}", m.group(1))
    tld = dominio.rsplit(".", 1)[-1].lower() if "." in dominio else ""
    return _TLD_MAP.get(tld, "")


def crear_proveedor(dominio: str, selectores: Dict, paginador: Dict, scroll: bool = True,
                    click_mas: Optional[str] = None, apartados: Optional[List[str]] = None,
                    region: Optional[str] = None) -> str:
    """Crea un nuevo proveedor en la configuración"""
    if not dominio or not selectores or not paginador:
        raise ValueError("Faltan parámetros requeridos para crear proveedor")
    
    planes = cargar_planes()
    
    if dominio.lower() in [p.lower() for p in planes.keys()]:
        raise ValueError(f"El proveedor '{dominio}' ya existe")
    
    # Crear estructura del nuevo proveedor
    nuevo_proveedor = {
        "selectores": selectores,
        "scroll": scroll,
        "click_mas": click_mas.strip() if isinstance(click_mas, str) and click_mas.strip() else None,
        "apartados": apartados or [".product"],
        "paginador": paginador,
        "region": region or _detect_region_from_domain(dominio),
    }
    
    planes[dominio] = nuevo_proveedor
    guardar_planes(planes)
    
    return dominio

def generar_urls(base_url: str, proveedor: str, total_paginas: int) -> List[str]:
    """Genera URLs paginadas para un proveedor"""
    # Si solo se quiere la URL base (sin paginación), no necesitamos la config del proveedor
    if total_paginas <= 1:
        return [base_url]

    planes = cargar_planes()
    
    if proveedor not in planes:
        raise ValueError(f"Proveedor '{proveedor}' no encontrado en la configuración")
    
    plan = planes[proveedor]
    paginador = plan.get("paginador")
    
    if not paginador:
        raise ValueError(f"El proveedor '{proveedor}' no tiene configurado un paginador")
    
    urls = []
    tipo = paginador["tipo"]
    formato = paginador.get("formato", "")
    incremento = paginador.get("incremento", 1)
    inicio_en = paginador.get("inicio_en", 2)

    # Página base (sin paginación explícita)
    urls.append(base_url)

    # Generar páginas paginadas
    for i in range(1, total_paginas):
        if tipo == "offset":
            offset = i * incremento
            sep = "&" if "?" in base_url else "?"
            urls.append(base_url + sep + formato.replace("{OFFSET}", str(offset)))
        elif tipo == "path_num":
            numero = i + inicio_en - 1
            url_base = base_url.rstrip("/")
            urls.append(f"{url_base}{formato.replace('{NUM}', str(numero))}")
        elif tipo == "query_param":
            numero = i + inicio_en - 1
            if "?" in base_url:
                base, existing_query = base_url.split("?", 1)
                new_query = f"PageIndex={numero}&{existing_query}&SDM=list"
                urls.append(f"{base}?{new_query}")
            else:
                urls.append(f"{base_url}?PageIndex={numero}&SDM=list")
        else:
            raise ValueError(f"Tipo de paginador no soportado: {tipo}")

    return urls

def guardar_urls(urls: List[str], descripcion: str = "Extrae todos los productos") -> int:
    """Guarda las URLs en el archivo CSV"""
    # Crear directorio si no existe
    os.makedirs(os.path.dirname(OUTPUT_CSV), exist_ok=True)
    
    # Verificar si el archivo ya existe
    file_exists = os.path.exists(OUTPUT_CSV)
    
    try:
        with open(OUTPUT_CSV, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            for url in urls:
                writer.writerow([url, descripcion])
        return len(urls)
    except Exception as e:
        raise ValueError(f"No se pudo guardar las URLs: {e}")

def obtener_urls_preview(base_url: str, proveedor: str, total_paginas: int) -> Dict:
    """Genera un preview de las URLs que se van a crear"""
    urls = generar_urls(base_url, proveedor, total_paginas)
    return {
        "urls": urls,
        "cantidad": len(urls),
        "proveedor": proveedor
    }

def obtener_ultima_url() -> Optional[Dict]:
    """Obtiene la última URL añadida al CSV"""
    if not os.path.exists(OUTPUT_CSV):
        return None
    
    try:
        with open(OUTPUT_CSV, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            rows = list(reader)
            if not rows:
                return None
            
            ultima = rows[-1]
            return {
                "url": ultima[0] if len(ultima) > 0 else "",
                "descripcion": ultima[1] if len(ultima) > 1 else "",
                "total_urls": len(rows)
            }
    except Exception:
        return None


def eliminar_ultimas_urls(cantidad: int = 1) -> Dict:
    """Elimina las últimas N filas del CSV de URLs.

    Devuelve info útil para UI:
    - removed: cuántas filas se eliminaron
    - removed_urls: lista de URLs eliminadas (columna 0)
    - total_urls: total restante
    - url: última URL restante (o None)
    """

    if cantidad is None:
        cantidad = 1
    try:
        cantidad_int = int(cantidad)
    except Exception:
        raise ValueError("cantidad debe ser un entero")

    if cantidad_int <= 0:
        raise ValueError("cantidad debe ser >= 1")

    if not os.path.exists(OUTPUT_CSV):
        return {"removed": 0, "removed_urls": [], "total_urls": 0, "url": None}

    # Leer todas las filas
    try:
        with open(OUTPUT_CSV, "r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            rows = list(reader)
    except Exception as e:
        raise ValueError(f"No se pudo leer el CSV: {e}")

    if not rows:
        return {"removed": 0, "removed_urls": [], "total_urls": 0, "url": None}

    n = min(cantidad_int, len(rows))
    removed_rows = rows[-n:]
    remaining_rows = rows[:-n]

    tmp_path = OUTPUT_CSV + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            for row in remaining_rows:
                writer.writerow(row)
        os.replace(tmp_path, OUTPUT_CSV)
    except Exception as e:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        raise ValueError(f"No se pudo escribir el CSV: {e}")

    removed_urls: list[str] = []
    for r in removed_rows:
        if r and len(r) > 0:
            removed_urls.append(r[0])

    last_url = None
    if remaining_rows:
        last = remaining_rows[-1]
        if last and len(last) > 0:
            last_url = last[0]

    return {
        "removed": int(n),
        "removed_urls": removed_urls,
        "total_urls": len(remaining_rows),
        "url": last_url,
    }


def obtener_ultimas_urls(limite: int = 100) -> Dict:
    """Devuelve las últimas N filas del CSV (con índice absoluto para borrar selectivamente)."""

    try:
        limite_int = int(limite)
    except Exception:
        limite_int = 100

    limite_int = max(1, min(500, limite_int))

    if not os.path.exists(OUTPUT_CSV):
        return {"total_urls": 0, "ultimas": []}

    try:
        with open(OUTPUT_CSV, "r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            rows = list(reader)
    except Exception as e:
        raise ValueError(f"No se pudo leer el CSV: {e}")

    total = len(rows)
    start = max(0, total - limite_int)
    ultimas: list[dict] = []
    for idx in range(start, total):
        row = rows[idx] if idx < len(rows) else []
        url = row[0] if len(row) > 0 else ""
        desc = row[1] if len(row) > 1 else ""
        if not str(url).strip():
            continue
        ultimas.append({"index": idx, "url": url, "descripcion": desc})

    return {"total_urls": total, "ultimas": ultimas}


def eliminar_urls_por_indices(indices: list[int]) -> Dict:
    """Elimina filas del CSV por índice absoluto (0..len-1)."""

    if not isinstance(indices, list) or not indices:
        raise ValueError("indices debe ser una lista no vacía")

    if not os.path.exists(OUTPUT_CSV):
        return {"removed": 0, "removed_urls": [], "total_urls": 0, "url": None}

    try:
        with open(OUTPUT_CSV, "r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            rows = list(reader)
    except Exception as e:
        raise ValueError(f"No se pudo leer el CSV: {e}")

    total = len(rows)
    idx_set: set[int] = set()
    for i in indices:
        try:
            ii = int(i)
        except Exception:
            continue
        if 0 <= ii < total:
            idx_set.add(ii)

    if not idx_set:
        return {"removed": 0, "removed_urls": [], "total_urls": total, "url": (rows[-1][0] if rows and rows[-1] else None)}

    removed_urls: list[str] = []
    remaining_rows: list[list[str]] = []
    for idx, row in enumerate(rows):
        if idx in idx_set:
            if row and len(row) > 0:
                removed_urls.append(row[0])
            continue
        remaining_rows.append(row)

    tmp_path = OUTPUT_CSV + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            for row in remaining_rows:
                writer.writerow(row)
        os.replace(tmp_path, OUTPUT_CSV)
    except Exception as e:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        raise ValueError(f"No se pudo escribir el CSV: {e}")

    last_url = None
    if remaining_rows:
        last = remaining_rows[-1]
        if last and len(last) > 0:
            last_url = last[0]

    return {
        "removed": len(idx_set),
        "removed_urls": removed_urls,
        "total_urls": len(remaining_rows),
        "url": last_url,
    }


def eliminar_url_por_valor(url: str) -> Dict:
    """Elimina del CSV todas las filas cuya URL (col 0) coincida exactamente.

    Útil para auto-limpieza cuando un scraper detecta que una URL es inválida.
    """

    url_norm = (url or "").strip()
    if not url_norm:
        raise ValueError("url no puede estar vacía")

    if not os.path.exists(OUTPUT_CSV):
        return {"removed": 0, "removed_urls": [], "total_urls": 0, "url": None}

    try:
        with open(OUTPUT_CSV, "r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            rows = list(reader)
    except Exception as e:
        raise ValueError(f"No se pudo leer el CSV: {e}")

    indices: list[int] = []
    for idx, row in enumerate(rows):
        if not row or len(row) < 1:
            continue
        if str(row[0]).strip() == url_norm:
            indices.append(idx)

    if not indices:
        return {"removed": 0, "removed_urls": [], "total_urls": len(rows), "url": (rows[-1][0] if rows and rows[-1] else None)}

    return eliminar_urls_por_indices(indices)


def deduplicar_urls_csv(keep: str = "first", apply: bool = False) -> Dict:
    """Detecta y (opcionalmente) elimina URLs duplicadas en urls.csv.

    - Duplicado = misma URL exacta tras strip().
    - keep='first' conserva la primera aparición; keep='last' conserva la última.
    - Si apply=True, crea un backup y reescribe el CSV.
    """

    if keep not in {"first", "last"}:
        raise ValueError("keep debe ser 'first' o 'last'")

    if not os.path.exists(OUTPUT_CSV):
        return {
            "existe": False,
            "keep": keep,
            "apply": bool(apply),
            "total_before": 0,
            "total_after": 0,
            "duplicated_urls": 0,
            "duplicated_rows_extra": 0,
            "removed_rows": 0,
            "removed_by_url": {},
            "backup_path": None,
        }

    # Leer todas las filas (preservando descripción)
    try:
        with open(OUTPUT_CSV, "r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            rows = [row for row in reader if row]
    except Exception as e:
        raise ValueError(f"No se pudo leer el CSV: {e}")

    # Normalizar filas a (url, desc)
    normalized: list[tuple[str, str]] = []
    for row in rows:
        url = str(row[0]).strip() if len(row) > 0 else ""
        if not url:
            continue
        desc = str(row[1]).strip() if len(row) > 1 else ""
        normalized.append((url, desc))

    total_before = len(normalized)

    # Identificar duplicados y construir salida
    removed_by_url: dict[str, int] = {}

    if keep == "first":
        seen: set[str] = set()
        out: list[tuple[str, str]] = []
        for url, desc in normalized:
            if url in seen:
                removed_by_url[url] = removed_by_url.get(url, 0) + 1
                continue
            seen.add(url)
            out.append((url, desc))
    else:
        # keep last: iterar inverso y luego revertir
        seen = set()
        out_rev: list[tuple[str, str]] = []
        for url, desc in reversed(normalized):
            if url in seen:
                removed_by_url[url] = removed_by_url.get(url, 0) + 1
                continue
            seen.add(url)
            out_rev.append((url, desc))
        out_rev.reverse()
        out = out_rev

    duplicated_urls = len(removed_by_url)
    removed_rows = sum(removed_by_url.values())
    duplicated_rows_extra = removed_rows
    total_after = len(out)

    backup_path = None
    if apply and removed_rows > 0:
        stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        backup_path = OUTPUT_CSV + f".bak.{stamp}"
        try:
            with open(OUTPUT_CSV, "rb") as src:
                data = src.read()
            with open(backup_path, "wb") as dst:
                dst.write(data)
        except Exception as e:
            raise ValueError(f"No se pudo crear backup: {e}")

        tmp_path = OUTPUT_CSV + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                for url, desc in out:
                    writer.writerow([url, desc])
            os.replace(tmp_path, OUTPUT_CSV)
        except Exception as e:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
            raise ValueError(f"No se pudo escribir el CSV deduplicado: {e}")

    return {
        "existe": True,
        "keep": keep,
        "apply": bool(apply),
        "total_before": total_before,
        "total_after": total_after,
        "duplicated_urls": duplicated_urls,
        "duplicated_rows_extra": duplicated_rows_extra,
        "removed_rows": removed_rows,
        "removed_by_url": removed_by_url,
        "backup_path": backup_path,
    }
