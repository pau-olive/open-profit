from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable


def _settings_path() -> Path:
    configured = (os.getenv("KS_WORKER_UPDATE_SETTINGS_PATH") or "").strip()
    if configured:
        return Path(configured)
    return Path(__file__).resolve().with_name("worker_update_settings.json")


def load_worker_update_settings() -> dict[str, str]:
    path = _settings_path()
    if not path.exists():
        return {"published_version": "", "update_url": ""}

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"published_version": "", "update_url": ""}

    return {
        "published_version": str(raw.get("published_version") or "").strip(),
        "update_url": str(raw.get("update_url") or "").strip(),
    }


def save_worker_update_settings(
    *,
    published_version: str | None = None,
    update_url: str | None = None,
) -> dict[str, str]:
    data = load_worker_update_settings()
    if published_version is not None:
        data["published_version"] = str(published_version).strip()
    if update_url is not None:
        data["update_url"] = str(update_url).strip()

    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def get_published_worker_version(fallback: Callable[[], str]) -> str:
    data = load_worker_update_settings()
    if data["published_version"]:
        return data["published_version"]

    explicit = (os.getenv("KS_WORKER_RUNTIME_REV") or "").strip()
    if explicit:
        return explicit

    return fallback()


def get_worker_update_url() -> str | None:
    data = load_worker_update_settings()
    if data["update_url"]:
        return data["update_url"]

    value = (
        os.getenv("KS_WORKER_UPDATE_URL")
        or os.getenv("KS_WORKER_RUNTIME_URL")
        or ""
    ).strip()
    return value or None