from __future__ import annotations

import asyncio
import ast
import base64
import io
import json
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal
from typing import Any
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_active_user
from app.database import get_async_session
from app.models import User
from app.routers.admin_users import require_admin, _is_admin


router = APIRouter(prefix="/admin/backup", tags=["admin"])


def _backup_settings_file() -> str:
    """Devuelve la ruta absoluta del JSON de settings de backup.

    Permite override con env `KS_BACKUP_SETTINGS_PATH` para entornos donde
    `/app/app` sea read-only o el volumen esté montado en otro sitio.
    """

    env_path = str(os.getenv("KS_BACKUP_SETTINGS_PATH") or "").strip()
    if env_path:
        return os.path.abspath(env_path)
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backup_settings.json"))

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "dest_dir": "",
    "interval_minutes": 1440,
    "retention_count": 7,
    "include_logs": True,
    "allow_role": "admin",  # admin|usuario
    # New exact scheduling
    "schedule_mode": "daily",  # daily|weekly
    "schedule_time": "03:00",  # HH:MM
    "schedule_weekday": 0,  # 0=Mon .. 6=Sun
    "last_run_at": None,
    "next_run_at": None,
}


@dataclass
class OperationState:
    operation: str = "idle"  # idle|backup|restore
    progress: float = 0.0
    message: str = ""
    started_at: str | None = None
    done: bool = True
    file_path: str | None = None
    error: str | None = None


_OP_STATE = OperationState()
_OP_TASK: asyncio.Task | None = None
_OP_LOCK = asyncio.Lock()
_SCHED_TASK: asyncio.Task | None = None
_SCHED_LOCK = asyncio.Lock()


def _op_running() -> bool:
    if _OP_STATE.done:
        return False
    if _OP_TASK is None:
        return True
    return not _OP_TASK.done()


def _now() -> datetime:
    # Hora local del servidor (timezone-aware)
    return datetime.now().astimezone()


def _now_iso() -> str:
    return _now().isoformat()


def _parse_hhmm(value: str | None) -> tuple[int, int] | None:
    if not value:
        return None
    m = re.match(r"^(\d{2}):(\d{2})$", str(value).strip())
    if not m:
        return None
    hh = int(m.group(1))
    mm = int(m.group(2))
    if hh < 0 or hh > 23 or mm < 0 or mm > 59:
        return None
    return hh, mm


def _compute_next_run_at(st: dict[str, Any], now: datetime | None = None) -> str | None:
    if not st.get("enabled"):
        return None
    now = now or _now()

    mode = str(st.get("schedule_mode") or "").strip().lower()
    hhmm = _parse_hhmm(st.get("schedule_time"))
    if mode in {"daily", "weekly"} and hhmm is not None:
        hh, mm = hhmm
        candidate = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if mode == "daily":
            if candidate <= now:
                candidate = candidate + timedelta(days=1)
            return candidate.isoformat()

        # weekly
        try:
            wd = int(st.get("schedule_weekday") if st.get("schedule_weekday") is not None else 0)
        except Exception:
            wd = 0
        wd = max(0, min(6, wd))
        days_ahead = (wd - candidate.weekday()) % 7
        candidate = candidate + timedelta(days=days_ahead)
        if candidate <= now:
            candidate = candidate + timedelta(days=7)
        return candidate.isoformat()

    # Legacy fallback (interval)
    try:
        interval = int(st.get("interval_minutes") or 1440)
    except Exception:
        interval = 1440
    interval = max(5, interval)
    return (now + timedelta(minutes=interval)).isoformat()


def _safe_mkdir(path: str) -> None:
    if not path:
        return
    os.makedirs(path, exist_ok=True)


def _default_backup_dir() -> str:
    base = str(os.getenv("KS_LOG_DIR") or "").strip()
    if not base:
        base = os.path.join(_backend_root(), "logs")
    return os.path.abspath(os.path.join(base, "backups"))


def _is_windows_absolute_path(path: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/]", str(path or "").strip()))


def _resolve_restore_path(raw_path: str) -> str:
    original = str(raw_path or "").strip()
    if not original:
        raise HTTPException(status_code=400, detail="Ruta no encontrada")

    candidate = os.path.abspath(os.path.expanduser(original))
    if os.path.exists(candidate):
        return candidate

    if os.path.exists(original):
        return os.path.abspath(original)

    if _is_windows_absolute_path(original) and os.path.exists("/.dockerenv"):
        raise HTTPException(
            status_code=400,
            detail=(
                "Ruta no encontrada dentro del contenedor. Usa una ruta del servidor como "
                f"'{_default_backup_dir()}' o sube el ZIP desde tu PC."
            ),
        )

    raise HTTPException(status_code=400, detail="Ruta no encontrada")


def _list_backup_files(dest_dir: str) -> list[dict[str, Any]]:
    path = str(dest_dir or "").strip()
    if not path or not os.path.isdir(path):
        return []

    items: list[dict[str, Any]] = []
    try:
        for entry in os.scandir(path):
            if not entry.is_file():
                continue
            if not entry.name.lower().endswith(".zip"):
                continue
            try:
                st = entry.stat()
            except Exception:
                continue
            items.append(
                {
                    "name": entry.name,
                    "path": entry.path,
                    "size": int(st.st_size),
                    "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                }
            )
    except Exception:
        return []

    items.sort(key=lambda item: item.get("modified_at") or "", reverse=True)
    return items[:100]


def _apply_backup_retention(dest_dir: str, retention_count: int) -> None:
    """Mantiene solo los N backups ZIP más recientes en `dest_dir`."""

    path = str(dest_dir or "").strip()
    keep = max(1, int(retention_count or 1))
    if not path or not os.path.isdir(path):
        return

    candidates: list[tuple[float, str]] = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                if not entry.is_file() or not entry.name.lower().endswith(".zip"):
                    continue
                try:
                    st = entry.stat()
                except Exception:
                    continue
                candidates.append((float(st.st_mtime), entry.path))
    except Exception:
        return

    candidates.sort(key=lambda x: x[0], reverse=True)
    for _mtime, fp in candidates[keep:]:
        try:
            os.remove(fp)
        except Exception:
            continue


async def _save_upload_to_temp_zip(file: UploadFile) -> str:
    upload_dir = os.path.join(tempfile.gettempdir(), "kingstar_restore_uploads")
    _safe_mkdir(upload_dir)

    suffix = ".zip"
    original_name = str(getattr(file, "filename", "") or "").strip()
    if original_name.lower().endswith(".zip"):
        suffix = os.path.splitext(original_name)[1] or ".zip"

    fd, tmp_path = tempfile.mkstemp(prefix="kingstar_restore_", suffix=suffix, dir=upload_dir)
    total = 0

    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                out.write(chunk)

        if total <= 0:
            try:
                os.remove(tmp_path)
            except Exception:
                pass
            raise HTTPException(status_code=400, detail="Fichero vacío")

        try:
            with zipfile.ZipFile(tmp_path, mode="r"):
                pass
        except zipfile.BadZipFile:
            try:
                os.remove(tmp_path)
            except Exception:
                pass
            raise HTTPException(status_code=400, detail="ZIP inválido")

        return tmp_path
    finally:
        try:
            await file.close()
        except Exception:
            pass


def _load_settings() -> dict[str, Any]:
    data = dict(DEFAULT_SETTINGS)
    try:
        settings_file = _backup_settings_file()
        if os.path.exists(settings_file):
            with open(settings_file, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                data.update(raw)
    except Exception:
        pass

    # Normalización mínima
    data["enabled"] = bool(data.get("enabled", False))
    data["dest_dir"] = str(data.get("dest_dir") or "").strip() or _default_backup_dir()
    try:
        data["interval_minutes"] = int(data.get("interval_minutes") or 1440)
    except Exception:
        data["interval_minutes"] = 1440
    data["interval_minutes"] = max(5, data["interval_minutes"])
    try:
        data["retention_count"] = int(data.get("retention_count") or 7)
    except Exception:
        data["retention_count"] = 7
    data["retention_count"] = max(1, data["retention_count"])
    data["include_logs"] = bool(data.get("include_logs", True))

    allow_role = str(data.get("allow_role") or "admin").strip().lower()
    if allow_role not in {"admin", "usuario"}:
        allow_role = "admin"
    data["allow_role"] = allow_role

    # Programación exacta
    mode = str(data.get("schedule_mode") or "daily").strip().lower()
    if mode not in {"daily", "weekly"}:
        mode = "daily"
    data["schedule_mode"] = mode

    tm = str(data.get("schedule_time") or "03:00").strip()
    if _parse_hhmm(tm) is None:
        tm = "03:00"
    data["schedule_time"] = tm

    try:
        wd = int(data.get("schedule_weekday") if data.get("schedule_weekday") is not None else 0)
    except Exception:
        wd = 0
    data["schedule_weekday"] = max(0, min(6, wd))

    return data


def _save_settings(data: dict[str, Any]) -> dict[str, Any]:
    merged = dict(DEFAULT_SETTINGS)
    merged.update(_load_settings())
    merged.update(data or {})

    # Normalización (sin re-leer el fichero)
    merged["enabled"] = bool(merged.get("enabled", False))
    merged["dest_dir"] = str(merged.get("dest_dir") or "").strip() or _default_backup_dir()
    try:
        merged["interval_minutes"] = max(5, int(merged.get("interval_minutes") or 1440))
    except Exception:
        merged["interval_minutes"] = 1440
    try:
        merged["retention_count"] = max(1, int(merged.get("retention_count") or 7))
    except Exception:
        merged["retention_count"] = 7
    merged["include_logs"] = bool(merged.get("include_logs", True))
    allow_role = str(merged.get("allow_role") or "admin").strip().lower()
    if allow_role not in {"admin", "usuario"}:
        allow_role = "admin"
    merged["allow_role"] = allow_role

    mode = str(merged.get("schedule_mode") or "daily").strip().lower()
    if mode not in {"daily", "weekly"}:
        mode = "daily"
    merged["schedule_mode"] = mode

    tm = str(merged.get("schedule_time") or "03:00").strip()
    if _parse_hhmm(tm) is None:
        tm = "03:00"
    merged["schedule_time"] = tm

    try:
        wd = int(merged.get("schedule_weekday") if merged.get("schedule_weekday") is not None else 0)
    except Exception:
        wd = 0
    merged["schedule_weekday"] = max(0, min(6, wd))

    settings_file = _backup_settings_file()
    _safe_mkdir(os.path.dirname(settings_file))
    with open(settings_file, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2, ensure_ascii=False)
    return merged


def _jsonable(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, Decimal):
        return float(v)
    if hasattr(v, "isoformat"):
        try:
            return v.isoformat()
        except Exception:
            pass
    if isinstance(v, (bytes, bytearray, memoryview)):
        b = bytes(v)
        return {"__bytes__": base64.b64encode(b).decode("ascii")}
    if isinstance(v, (dict, list)):
        return v
    return str(v)


async def _list_public_tables(session: AsyncSession) -> list[str]:
    res = await session.execute(
        text(
            """
            SELECT tablename
            FROM pg_tables
            WHERE schemaname = 'public'
            ORDER BY tablename ASC
            """
        )
    )
    return [str(r[0]) for r in res.fetchall()]


async def _dump_db_to_entries(session: AsyncSession) -> list[tuple[str, bytes]]:
    """Async DB dump — returns (zip_path, data) pairs without touching file I/O."""
    tables = await _list_public_tables(session)
    total = max(1, len(tables))
    entries: list[tuple[str, bytes]] = []

    for idx, table in enumerate(tables):
        _OP_STATE.operation = "backup"
        _OP_STATE.done = False
        _OP_STATE.progress = (idx / total) * 90.0
        _OP_STATE.message = f"Exportando tabla {table} ({idx + 1}/{len(tables)})"

        result = await session.execute(text(f'SELECT * FROM "{table}"'))
        rows = result.mappings().all()

        path = f"db/tables/{table}.jsonl"
        buf = io.StringIO()
        for row in rows:
            obj = {k: _jsonable(v) for k, v in dict(row).items()}
            buf.write(json.dumps(obj, ensure_ascii=False))
            buf.write("\n")
        entries.append((path, buf.getvalue().encode("utf-8")))

    _OP_STATE.progress = 90.0
    _OP_STATE.message = "Export DB completado"
    return entries


async def _dump_db_to_zip(session: AsyncSession, zf: zipfile.ZipFile) -> None:
    for path, data in await _dump_db_to_entries(session):
        zf.writestr(path, data)


def _add_file_if_exists(zf: zipfile.ZipFile, src_path: str, zip_path: str) -> None:
    try:
        if os.path.exists(src_path) and os.path.isfile(src_path):
            with open(src_path, "rb") as f:
                zf.writestr(zip_path, f.read())
    except Exception:
        pass


def _add_dir_if_exists(zf: zipfile.ZipFile, src_dir: str, zip_prefix: str) -> None:
    try:
        if not os.path.exists(src_dir) or not os.path.isdir(src_dir):
            return
        for root, _dirs, files in os.walk(src_dir):
            for name in files:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, src_dir).replace("\\", "/")
                zp = f"{zip_prefix}/{rel}"
                try:
                    with open(full, "rb") as f:
                        zf.writestr(zp, f.read())
                except Exception:
                    continue
    except Exception:
        pass


def _backend_root() -> str:
    # .../backend/app/routers/admin_backup.py -> .../backend
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _app_root() -> str:
    # .../backend/app
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _collect_file_entries(include_logs: bool, app_root: str, backend_root: str) -> list[tuple[str, bytes]]:
    """Synchronous file collector — meant to run in a thread pool."""
    entries: list[tuple[str, bytes]] = []

    def add_file(src: str, zp: str) -> None:
        try:
            if os.path.exists(src) and os.path.isfile(src):
                with open(src, "rb") as f:
                    entries.append((zp, f.read()))
        except Exception:
            pass

    # Subcarpetas del directorio de logs que nunca deben incluirse en el backup
    # (backups/ contiene los propios backups destino = 40GB, discover/ tiene datos de scraping)
    _LOG_SKIP_SUBDIRS = {"backups", "discover"}
    _LOG_MAX_FILE_BYTES = 10 * 1024 * 1024  # truncar ficheros de log a 10MB en el ZIP

    def add_dir(src_dir: str, prefix: str) -> None:
        try:
            if not os.path.exists(src_dir) or not os.path.isdir(src_dir):
                return
            for root, dirs, files in os.walk(src_dir):
                # Excluir subcarpetas en el primer nivel (in-place para que os.walk no las recorra)
                if os.path.abspath(root) == os.path.abspath(src_dir):
                    dirs[:] = [d for d in dirs if d not in _LOG_SKIP_SUBDIRS]
                for name in files:
                    full = os.path.join(root, name)
                    rel = os.path.relpath(full, src_dir).replace("\\", "/")
                    try:
                        file_size = os.path.getsize(full)
                        read_bytes = min(file_size, _LOG_MAX_FILE_BYTES)
                        with open(full, "rb") as f:
                            if file_size > _LOG_MAX_FILE_BYTES:
                                # Para logs grandes leer solo el final (más reciente)
                                f.seek(-read_bytes, os.SEEK_END)
                            entries.append((f"{prefix}/{rel}", f.read(read_bytes)))
                    except Exception:
                        continue
        except Exception:
            pass

    add_file(os.path.join(app_root, "ia_config.json"), "files/app/ia_config.json")
    add_file(os.path.join(app_root, "static_scraping_plans.json"), "files/app/static_scraping_plans.json")
    add_file(os.path.join(app_root, "urls", "urls.csv"), "files/app/urls/urls.csv")
    add_file(_backup_settings_file(), "files/app/backup_settings.json")
    add_file(os.path.join(backend_root, ".env"), "files/backend/.env")

    if include_logs:
        log_dir = os.getenv("KS_LOG_DIR") or os.path.join(backend_root, "logs")
        add_dir(log_dir, "logs")

    return entries


def _assemble_zip_bytes(
    meta: dict,
    db_entries: list[tuple[str, bytes]],
    file_entries: list[tuple[str, bytes]],
) -> bytes:
    """Synchronous ZIP assembly — meant to run in a thread pool."""
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("backup_meta.json", json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"))
        for zp, data in db_entries:
            zf.writestr(zp, data)
        for zp, data in file_entries:
            zf.writestr(zp, data)
    return bio.getvalue()


def _assemble_zip_to_path(
    out_path: str,
    fname: str,
    meta: dict,
    db_entries: list[tuple[str, bytes]],
    file_entries: list[tuple[str, bytes]],
) -> str:
    """Synchronous ZIP write to disk — meant to run in a thread pool."""
    _safe_mkdir(out_path)
    fp = os.path.join(out_path, fname)
    with zipfile.ZipFile(fp, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("backup_meta.json", json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8"))
        for zp, data in db_entries:
            zf.writestr(zp, data)
        for zp, data in file_entries:
            zf.writestr(zp, data)
    return fp


async def _build_backup_zip_bytes(session: AsyncSession, include_logs: bool) -> tuple[bytes, str]:
    _OP_STATE.operation = "backup"
    _OP_STATE.started_at = _now_iso()
    _OP_STATE.done = False
    _OP_STATE.progress = 0.0
    _OP_STATE.message = "Iniciando backup…"

    created = datetime.now(timezone.utc)
    fname = f"kingstar_backup_{created.strftime('%Y-%m-%d_%H-%M-%S')}.zip"
    meta = {
        "created_at": created.isoformat(),
        "format": "kingstar_backup_v1",
        "includes": {"db": True, "files": True, "logs": bool(include_logs)},
    }

    db_entries = await _dump_db_to_entries(session)

    _OP_STATE.progress = 92.0
    _OP_STATE.message = "Añadiendo ficheros de configuración…"

    app_root = _app_root()
    backend_root = _backend_root()

    file_entries = await asyncio.to_thread(_collect_file_entries, include_logs, app_root, backend_root)

    _OP_STATE.progress = 99.0
    _OP_STATE.message = "Finalizando…"

    raw = await asyncio.to_thread(_assemble_zip_bytes, meta, db_entries, file_entries)

    _OP_STATE.progress = 100.0
    _OP_STATE.message = "Backup empaquetado"

    return raw, fname


async def _build_backup_zip_to_path(session: AsyncSession, include_logs: bool, out_path: str) -> str:
    _OP_STATE.operation = "backup"
    _OP_STATE.started_at = _now_iso()
    _OP_STATE.done = False
    _OP_STATE.progress = 0.0
    _OP_STATE.message = "Iniciando backup…"

    created = datetime.now(timezone.utc)
    fname = f"kingstar_backup_{created.strftime('%Y-%m-%d_%H-%M-%S')}.zip"
    meta = {
        "created_at": created.isoformat(),
        "format": "kingstar_backup_v1",
        "includes": {"db": True, "files": True, "logs": bool(include_logs)},
    }

    db_entries = await _dump_db_to_entries(session)

    _OP_STATE.progress = 92.0
    _OP_STATE.message = "Añadiendo ficheros de configuración…"

    app_root = _app_root()
    backend_root = _backend_root()

    file_entries = await asyncio.to_thread(_collect_file_entries, include_logs, app_root, backend_root)

    _OP_STATE.progress = 99.0
    _OP_STATE.message = "Finalizando…"

    fp = await asyncio.to_thread(_assemble_zip_to_path, out_path, fname, meta, db_entries, file_entries)

    _OP_STATE.progress = 100.0
    _OP_STATE.message = "Backup empaquetado"
    return fp


async def _truncate_all_tables(session: AsyncSession) -> list[str]:
    tables = await _list_public_tables(session)
    if not tables:
        return []

    # Usamos TRUNCATE ... CASCADE y reset de identidades
    joined = ", ".join([f'"{t}"' for t in tables])
    await session.execute(text("SET session_replication_role = 'replica'"))
    await session.execute(text(f"TRUNCATE TABLE {joined} RESTART IDENTITY CASCADE"))
    return tables


async def _restore_sequences(session: AsyncSession) -> None:
    # Ajusta secuencias de columnas serial/identity a max(id)+1
    res = await session.execute(
        text(
            """
            SELECT
              c.relname AS table_name,
              a.attname AS column_name,
              pg_get_serial_sequence(format('%I.%I', n.nspname, c.relname), a.attname) AS seq
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid
            WHERE n.nspname = 'public'
              AND c.relkind = 'r'
              AND a.attnum > 0
              AND NOT a.attisdropped
              AND pg_get_serial_sequence(format('%I.%I', n.nspname, c.relname), a.attname) IS NOT NULL
            ORDER BY c.relname, a.attname
            """
        )
    )
    rows = res.fetchall()
    for table_name, column_name, seq in rows:
        if not seq:
            continue
        try:
            max_res = await session.execute(text(f'SELECT MAX("{column_name}") FROM "{table_name}"'))
            max_val = max_res.scalar_one_or_none()
            if max_val is None:
                await session.execute(text("SELECT setval(:seq, 1, false)"), {"seq": seq})
            else:
                await session.execute(text("SELECT setval(:seq, :val, true)"), {"seq": seq, "val": int(max_val)})
        except Exception:
            continue


def _decode_jsonable(v: Any) -> Any:
    if isinstance(v, dict) and "__bytes__" in v:
        try:
            return base64.b64decode(str(v["__bytes__"]))
        except Exception:
            return None
    return v


async def _table_column_types(session: AsyncSession, table: str) -> dict[str, str]:
    """Devuelve mapping columna -> tipo (lower) para una tabla de public."""

    res = await session.execute(
        text(
            """
            SELECT column_name, data_type, udt_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = :t
            ORDER BY ordinal_position
            """
        ),
        {"t": table},
    )
    out: dict[str, str] = {}
    for col, data_type, udt_name in res.fetchall():
        # data_type para timestamp suele ser 'timestamp without time zone'
        # udt_name para jsonb suele ser 'jsonb'
        t = (str(udt_name or data_type or "") or "").strip().lower()
        out[str(col)] = t
    return out


def _coerce_value_for_column(v: Any, col_type: str) -> Any:
    if v is None:
        return None

    v = _decode_jsonable(v)
    t = (col_type or "").strip().lower()

    # UUID
    if t in {"uuid"} and isinstance(v, str):
        try:
            return uuid.UUID(v)
        except Exception:
            return v

    # Date
    if t in {"date"} and isinstance(v, str):
        try:
            return date.fromisoformat(v)
        except Exception:
            return v

    # Timestamp / timestamptz
    if "timestamp" in t and isinstance(v, str):
        try:
            vv = v.replace("Z", "+00:00")
            return datetime.fromisoformat(vv)
        except Exception:
            return v

    # JSON / JSONB
    if t in {"json", "jsonb"}:
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False)
        if isinstance(v, str):
            s = v.strip()
            if (s.startswith("{") and s.endswith("}")) or (s.startswith("[") and s.endswith("]")):
                try:
                    return json.dumps(json.loads(s), ensure_ascii=False)
                except Exception:
                    # Backups antiguos podían guardar repr() (comillas simples). Intentar literal_eval.
                    try:
                        parsed = ast.literal_eval(s)
                        if isinstance(parsed, (dict, list)):
                            return json.dumps(parsed, ensure_ascii=False)
                    except Exception:
                        pass
            return v

    return v


async def _restore_db_from_zip(session: AsyncSession, zf: zipfile.ZipFile) -> None:
    # Leer listado de tablas desde el zip
    table_entries = [n for n in zf.namelist() if n.startswith("db/tables/") and n.endswith(".jsonl")]
    table_entries.sort()

    _OP_STATE.operation = "restore"
    _OP_STATE.done = False

    await _truncate_all_tables(session)

    # Cache de tipos por tabla para poder coaccionar fechas/uuid/json correctamente
    types_cache: dict[str, dict[str, str]] = {}

    total = max(1, len(table_entries))
    for idx, entry in enumerate(table_entries):
        table = os.path.basename(entry).replace(".jsonl", "")
        _OP_STATE.progress = (idx / total) * 90.0
        _OP_STATE.message = f"Restaurando tabla {table} ({idx + 1}/{len(table_entries)})"

        raw = zf.read(entry).decode("utf-8", errors="replace")
        lines = [ln for ln in raw.splitlines() if ln.strip()]
        if not lines:
            continue

        # Parsear filas
        rows = [json.loads(ln) for ln in lines]
        if not rows:
            continue

        # Insert dinámico. Usamos columnas presentes en cada fila (se asume homogéneo)
        cols = list(rows[0].keys())
        col_sql = ", ".join([f'"{c}"' for c in cols])
        val_sql = ", ".join([f":{c}" for c in cols])
        stmt = text(f'INSERT INTO "{table}" ({col_sql}) VALUES ({val_sql})')

        if table not in types_cache:
            try:
                types_cache[table] = await _table_column_types(session, table)
            except Exception:
                types_cache[table] = {}
        col_types = types_cache.get(table, {})

        # Ejecutar en batches
        batch = []
        for r in rows:
            batch.append({k: _coerce_value_for_column(v, col_types.get(k, "")) for k, v in r.items()})
            if len(batch) >= 500:
                await session.execute(stmt, batch)
                batch = []
        if batch:
            await session.execute(stmt, batch)

    _OP_STATE.progress = 92.0
    _OP_STATE.message = "Ajustando secuencias…"
    await _restore_sequences(session)

    # OJO: el session_replication_role se deja en origin en el caller (finally)

    _OP_STATE.progress = 96.0
    _OP_STATE.message = "Restaurando ficheros…"


def _restore_known_files_from_zip(zf: zipfile.ZipFile) -> None:
    app_root = _app_root()
    backend_root = _backend_root()

    mapping = {
        "files/app/ia_config.json": os.path.join(app_root, "ia_config.json"),
        "files/app/static_scraping_plans.json": os.path.join(app_root, "static_scraping_plans.json"),
        "files/app/urls/urls.csv": os.path.join(app_root, "urls", "urls.csv"),
        "files/app/backup_settings.json": _backup_settings_file(),
    }

    for zip_path, dst_path in mapping.items():
        if zip_path not in zf.namelist():
            continue
        try:
            os.makedirs(os.path.dirname(dst_path), exist_ok=True)
            with open(dst_path, "wb") as f:
                f.write(zf.read(zip_path))
        except Exception:
            continue

    # Logs
    log_dir = os.getenv("KS_LOG_DIR") or os.path.join(backend_root, "logs")
    for name in zf.namelist():
        if not name.startswith("logs/") or name.endswith("/"):
            continue
        rel = name[len("logs/"):]
        dst = os.path.join(log_dir, rel)
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(zf.read(name))
        except Exception:
            continue


class BackupSettingsIn(BaseModel):
    enabled: bool = False
    dest_dir: str = ""
    interval_minutes: int = Field(default=1440, ge=5)
    retention_count: int = Field(default=7, ge=1)
    include_logs: bool = True
    allow_role: str = Field(default="admin")
    schedule_mode: str | None = Field(default=None)  # daily|weekly
    schedule_time: str | None = Field(default=None)  # HH:MM
    schedule_weekday: int | None = Field(default=None)  # 0..6


class RestoreFromPathIn(BaseModel):
    file_path: str = Field(min_length=1)


async def _start_backup_job() -> None:
    global _OP_TASK

    async with _OP_LOCK:
        if _op_running():
            raise HTTPException(status_code=409, detail="Ya hay una operación en curso")

        _OP_STATE.operation = "backup"
        _OP_STATE.progress = 0.0
        _OP_STATE.message = "Iniciando backup…"
        _OP_STATE.started_at = _now_iso()
        _OP_STATE.done = False
        _OP_STATE.file_path = None
        _OP_STATE.error = None

        async def _job():
            from app.database import AsyncSessionLocal

            try:
                st = _load_settings()
                async with AsyncSessionLocal() as session:
                    fp = await _run_backup_to_server(session, st)
                _OP_STATE.file_path = fp
                _OP_STATE.progress = 100.0
                _OP_STATE.message = f"Backup completado: {os.path.basename(fp)}"
                _OP_STATE.done = True
            except Exception as exc:
                _OP_STATE.error = str(exc)[:200]
                _OP_STATE.message = f"Error backup: {_OP_STATE.error}"
                _OP_STATE.done = True

        _OP_TASK = asyncio.create_task(_job())


async def _start_restore_job_from_path(fp: str, *, cleanup_after: bool = False, display_path: str | None = None) -> None:
    """Inicia restauración leyendo directamente un ZIP desde disco.

    Evita cargar el ZIP completo en RAM y permite que el endpoint responda rápido.
    """

    global _OP_TASK

    async with _OP_LOCK:
        if _op_running():
            raise HTTPException(status_code=409, detail="Ya hay una operación en curso")

        _OP_STATE.operation = "restore"
        _OP_STATE.progress = 0.0
        _OP_STATE.message = "Iniciando restauración…"
        _OP_STATE.started_at = _now_iso()
        _OP_STATE.done = False
        _OP_STATE.file_path = display_path or fp
        _OP_STATE.error = None

        async def _job():
            from app.database import AsyncSessionLocal

            try:
                with zipfile.ZipFile(fp, mode="r") as zf:
                    async with AsyncSessionLocal() as session:
                        ok = False
                        try:
                            await _restore_db_from_zip(session, zf)
                            ok = True
                        except Exception:
                            try:
                                await session.rollback()
                            except Exception:
                                pass
                            raise
                        finally:
                            try:
                                await session.execute(text("SET session_replication_role = 'origin'"))
                            except Exception:
                                pass

                        if ok:
                            await session.commit()

                    _restore_known_files_from_zip(zf)

                _OP_STATE.progress = 100.0
                _OP_STATE.message = "Restauración completada"
                _OP_STATE.done = True
            except zipfile.BadZipFile:
                _OP_STATE.error = "ZIP inválido"
                _OP_STATE.message = "Error restaurando: ZIP inválido"
                _OP_STATE.done = True
            except Exception as exc:
                _OP_STATE.error = str(exc)[:200]
                _OP_STATE.message = f"Error restaurando: {_OP_STATE.error}"
                _OP_STATE.done = True
            finally:
                if cleanup_after:
                    try:
                        os.remove(fp)
                    except Exception:
                        pass

        _OP_TASK = asyncio.create_task(_job())


async def require_backup_access(user: User = Depends(current_active_user)) -> User:
    st = _load_settings()
    allow = st.get("allow_role")
    if allow == "usuario":
        return user
    # default admin
    if not _is_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Solo administrador")
    return user


@router.get("/settings")
async def get_backup_settings(_: User = Depends(require_admin)):
    return _load_settings()


@router.get("/files")
async def get_backup_files(_: User = Depends(require_admin)):
    st = _load_settings()
    dest_dir = str(st.get("dest_dir") or "").strip() or _default_backup_dir()
    return {
        "dest_dir": dest_dir,
        "files": _list_backup_files(dest_dir),
    }


@router.post("/settings")
async def set_backup_settings(payload: BackupSettingsIn, _: User = Depends(require_admin)):
    current = _load_settings()
    incoming = payload.model_dump(exclude_unset=True)
    merged = dict(current)
    merged.update(incoming)

    try:
        normalized = _save_settings(merged)
        normalized["next_run_at"] = _compute_next_run_at(normalized)
        saved = _save_settings(normalized)
        return saved
    except HTTPException:
        raise
    except Exception as exc:
        # FastAPI devolverá 500 igualmente, pero así el frontend muestra un mensaje útil.
        raise HTTPException(
            status_code=500,
            detail=f"No se pudieron guardar los ajustes de backup en '{_backup_settings_file()}': {exc}",
        )


@router.get("/status")
async def get_status(_: User = Depends(require_admin)):
    return {
        "operation": _OP_STATE.operation,
        "progress": _OP_STATE.progress,
        "message": _OP_STATE.message,
        "started_at": _OP_STATE.started_at,
        "done": _OP_STATE.done,
        "file_path": _OP_STATE.file_path,
        "error": _OP_STATE.error,
    }


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
async def run_backup_on_server(_: User = Depends(require_admin)):
    st = _load_settings()
    if not str(st.get("dest_dir") or "").strip():
        raise HTTPException(status_code=400, detail="dest_dir vacío")
    await _start_backup_job()
    return {"started": True}


async def _run_backup_to_server(session: AsyncSession, st: dict[str, Any]) -> str:
    dest_dir = str(st.get("dest_dir") or "").strip()
    if not dest_dir:
        raise HTTPException(status_code=400, detail="dest_dir vacío")

    include_logs = bool(st.get("include_logs", True))
    retention_count = max(1, int(st.get("retention_count") or 7))

    fp = await _build_backup_zip_to_path(session, include_logs=include_logs, out_path=dest_dir)
    _apply_backup_retention(dest_dir, retention_count)

    # Actualizar last/next
    now = _now()
    st["last_run_at"] = now.isoformat()
    st["next_run_at"] = _compute_next_run_at(st, now=now)
    _save_settings(st)

    return fp


@router.get("/download")
async def download_backup_now(
    background: BackgroundTasks,
    _: User = Depends(require_backup_access),
    session: AsyncSession = Depends(get_async_session),
):
    if _op_running():
        raise HTTPException(status_code=409, detail="Ya hay una operación en curso")

    st = _load_settings()
    include_logs = bool(st.get("include_logs", True))

    _OP_STATE.operation = "backup"
    _OP_STATE.progress = 0.0
    _OP_STATE.message = "Generando backup para descarga…"
    _OP_STATE.started_at = _now_iso()
    _OP_STATE.done = False
    _OP_STATE.file_path = None
    _OP_STATE.error = None

    # Para descargas: generar en disco para evitar picos de RAM y conexiones cortadas.
    tmp_dir = str(st.get("dest_dir") or "").strip() or os.getenv("KS_LOG_DIR") or tempfile.gettempdir()
    fp = await _build_backup_zip_to_path(session, include_logs=include_logs, out_path=tmp_dir)
    fname = os.path.basename(fp)

    # Actualizar last/next (download cuenta como ejecución)
    now = _now()
    st["last_run_at"] = now.isoformat()
    st["next_run_at"] = _compute_next_run_at(st, now=now)
    _save_settings(st)

    _OP_STATE.progress = 100.0
    _OP_STATE.message = "Backup listo para descarga"
    _OP_STATE.done = True

    # FastAPI inyecta BackgroundTasks; mantenemos guardia por compatibilidad.
    if background is not None:
        background.add_task(lambda p=fp: os.path.exists(p) and os.remove(p))
    return FileResponse(fp, media_type="application/zip", filename=fname)


@router.post("/restore", status_code=status.HTTP_202_ACCEPTED)
async def restore_from_upload(
    file: UploadFile = File(...),
    _: User = Depends(require_admin),
):
    tmp_path = await _save_upload_to_temp_zip(file)
    display_name = str(getattr(file, "filename", "") or "").strip() or os.path.basename(tmp_path)
    await _start_restore_job_from_path(tmp_path, cleanup_after=True, display_path=display_name)
    return {"started": True}


@router.post("/restore-from-path", status_code=status.HTTP_202_ACCEPTED)
async def restore_from_path(
    payload: RestoreFromPathIn,
    _: User = Depends(require_admin),
):
    fp = _resolve_restore_path(str(payload.file_path or "").strip())

    # Validación ZIP mínima (rápida): solo comprobamos que se puede abrir.
    try:
        with zipfile.ZipFile(fp, mode="r"):
            pass
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="ZIP inválido")

    await _start_restore_job_from_path(fp)
    return {"started": True}


async def _scheduler_loop() -> None:
    while True:
        try:
            async with _SCHED_LOCK:
                st = _load_settings()
                if st.get("enabled") and st.get("dest_dir"):
                    nr = st.get("next_run_at")
                    now = _now()
                    due = False
                    if not nr:
                        # Inicializa programación
                        st["next_run_at"] = _compute_next_run_at(st, now=now)
                        _save_settings(st)
                        due = False
                    else:
                        try:
                            due = datetime.fromisoformat(str(nr)) <= now
                        except Exception:
                            due = True

                    if due:
                        try:
                            await _start_backup_job()
                        except Exception:
                            # No romper el scheduler
                            pass
        except Exception:
            pass

        await asyncio.sleep(30)


def init_backup_scheduler() -> None:
    global _SCHED_TASK
    if _SCHED_TASK is not None and not _SCHED_TASK.done():
        return
    try:
        loop = asyncio.get_event_loop()
        _SCHED_TASK = loop.create_task(_scheduler_loop())
    except Exception:
        _SCHED_TASK = None
