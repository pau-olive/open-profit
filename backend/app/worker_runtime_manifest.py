from __future__ import annotations

import hashlib
from pathlib import Path


_WORKER_RUNTIME_DEPENDENCIES = {
    "httpx": "0.28.1",
    "playwright": "1.60.0",
    "patchright": "1.60.0",
    "psutil": "6.1.1",
    "websockets": "10.4",
    "msgspec": "0.21.1",
    "scrapling": "0.4.8",
    "playwright_node_heap_mb": "8192",
}

_REPO_LAYOUT_FILES = (
    Path("backend/app/remote_worker.py"),
    Path("backend/app/worker_browser.py"),
    Path("backend/app/worker_normal_playwright.py"),
    Path("backend/app/worker_runtime_manifest.py"),
    Path("validator/web_scraper.py"),
    Path("validator/manual_capture_runtime.py"),
)

_WORKER_LAYOUT_FILES = (
    Path("app/remote_worker.py"),
    Path("app/worker_browser.py"),
    Path("app/worker_normal_playwright.py"),
    Path("app/worker_runtime_manifest.py"),
    Path("validator/web_scraper.py"),
    Path("validator/manual_capture_runtime.py"),
)


def _candidate_roots(anchor: Path) -> list[Path]:
    roots: list[Path] = []
    seen: set[Path] = set()
    for candidate in (anchor.parent, *anchor.parents):
        if candidate in seen:
            continue
        seen.add(candidate)
        roots.append(candidate)
    return roots


def resolve_worker_runtime_files(anchor_file: str | Path | None = None) -> list[Path]:
    anchor = Path(anchor_file or __file__).resolve()
    for root in _candidate_roots(anchor):
        if (root / "backend" / "app" / "remote_worker.py").exists():
            return [root / rel for rel in _REPO_LAYOUT_FILES]
        if (root / "app" / "remote_worker.py").exists():
            return [root / rel for rel in _WORKER_LAYOUT_FILES]
    return []


def compute_worker_runtime_revision(anchor_file: str | Path | None = None) -> str:
    digest = hashlib.sha256()
    found = 0

    digest.update(repr(sorted(_WORKER_RUNTIME_DEPENDENCIES.items())).encode("utf-8", errors="ignore"))
    digest.update(b"\0")

    for path in resolve_worker_runtime_files(anchor_file):
        if not path.exists() or not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except Exception:
            continue
        digest.update(str(path.name).encode("utf-8", errors="ignore"))
        digest.update(b"\0")
        digest.update(data)
        digest.update(b"\0")
        found += 1

    if found == 0:
        return "unknown"
    return digest.hexdigest()[:16]