import asyncio
import json
import os
from collections import deque
from datetime import datetime
from typing import Any

INCIDENCIAS_DIR = os.path.join(os.path.dirname(__file__), "storage")
INCIDENCIAS_PATH = os.path.join(INCIDENCIAS_DIR, "incidencias_urls.jsonl")

_lock = asyncio.Lock()


def _utc_now_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"


async def registrar_incidencia_url_eliminada(
    *,
    url: str,
    motivo: str,
    removed: int,
    removed_urls: list[str] | None = None,
    scraper_id: str | None = None,
    fuente: str | None = None,
    productos: int | None = None,
) -> dict[str, Any]:
    os.makedirs(INCIDENCIAS_DIR, exist_ok=True)

    entry: dict[str, Any] = {
        "ts": _utc_now_iso(),
        "tipo": "url_eliminada",
        "url": (url or ""),
        "motivo": (motivo or ""),
        "removed": int(removed or 0),
    }

    if removed_urls is not None:
        entry["removed_urls"] = removed_urls
    if scraper_id:
        entry["scraper_id"] = scraper_id
    if fuente:
        entry["fuente"] = fuente
    if productos is not None:
        entry["productos"] = int(productos)

    line = json.dumps(entry, ensure_ascii=False)

    async with _lock:
        with open(INCIDENCIAS_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    return entry


def listar_incidencias_urls(limite: int = 200) -> dict[str, Any]:
    try:
        limite_int = int(limite)
    except Exception:
        limite_int = 200

    limite_int = max(1, min(2000, limite_int))

    if not os.path.exists(INCIDENCIAS_PATH):
        return {"total": 0, "items": []}

    # Leer últimas N líneas sin cargar todo en memoria
    items: deque[dict[str, Any]] = deque(maxlen=limite_int)
    total = 0

    try:
        with open(INCIDENCIAS_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                total += 1
                try:
                    items.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return {"total": 0, "items": []}

    return {"total": total, "items": list(items)}
