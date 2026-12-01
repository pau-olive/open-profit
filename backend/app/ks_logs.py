from __future__ import annotations

import json
import os
import threading
import traceback
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal


UI_LOG_FILENAME = "open_profit_ui.log"

# Categorías esperadas por la UI
LogCategory = Literal[
    # Nuevos nombres (UI)
    "navegaciones",
    "comparaciones",
    "scraper_script",
    # Compatibilidad hacia atrás (logs antiguos)
    "scraper_url",
    "comparador",
    "eliminados_productos",
    "productos_guardados",
    "productos_fbm",
    "productos_fba",
    "fallos_web",
]


_lock = threading.Lock()


def get_log_dir() -> str:
    """Directorio de logs.

    - En Docker suele ser /app/logs
    - En local (repo) es backend/logs

    Se puede sobreescribir con KS_LOG_DIR.
    """

    env = os.getenv("KS_LOG_DIR")
    if env:
        return os.path.abspath(env)

    # backend/app -> backend/logs
    here = os.path.dirname(__file__)
    return os.path.abspath(os.path.join(here, "..", "logs"))


def _safe_json_dumps(obj: dict[str, Any]) -> str:
    try:
        return json.dumps(obj, ensure_ascii=False)
    except Exception:
        # Fallback: intentar con representación string
        safe = {}
        for k, v in obj.items():
            try:
                json.dumps(v, ensure_ascii=False)
                safe[k] = v
            except Exception:
                safe[k] = str(v)
        return json.dumps(safe, ensure_ascii=False)


def ks_log(category: str, message: str, level: str = "INFO", **fields: Any) -> None:
    """Escribe un log JSONL pensado para consumirlo desde Settings → Logs."""

    record: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "level": level,
        "category": category,
        "message": message,
    }
    if fields:
        record.update(fields)

    log_dir = get_log_dir()
    path = os.path.join(log_dir, UI_LOG_FILENAME)

    try:
        os.makedirs(log_dir, exist_ok=True)
        line = _safe_json_dumps(record)
        with _lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        # Nunca romper el flujo por un fallo de logging
        return


def ks_log_exception(category: str, message: str, exc: BaseException, level: str = "ERROR", **fields: Any) -> None:
    tb = traceback.format_exc()
    ks_log(
        category,
        message,
        level=level,
        error=str(exc),
        traceback=tb,
        **fields,
    )


def tail_lines(path: str, max_lines: int, max_bytes: int = 2_000_000) -> list[str]:
    """Lee de forma eficiente las últimas líneas de un archivo.

    - max_bytes limita cuánto se lee desde el final (por seguridad).
    """

    if max_lines <= 0:
        return []
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            to_read = min(file_size, max_bytes)
            f.seek(-to_read, os.SEEK_END)
            data = f.read(to_read)

        # Split lines; soporta archivos sin \n final.
        text = data.decode("utf-8", errors="replace")
        lines = text.splitlines()
        if len(lines) <= max_lines:
            return lines
        return lines[-max_lines:]
    except Exception:
        return []
