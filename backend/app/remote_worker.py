from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import socket
import dataclasses
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx
from playwright.async_api import async_playwright

from app.worker_browser import locate_local_chrome, open_browser_session
from app.worker_runtime_manifest import compute_worker_runtime_revision

try:
    import psutil  # type: ignore
except Exception:  # pragma: no cover
    psutil = None


_START_MONO = time.monotonic()
_PROC = psutil.Process(os.getpid()) if psutil else None
_WORKER_LOCK_NAME = "remote_worker.lock"  # v2
_UPDATE_EXIT_CODE = 42


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except Exception:
        return default


def _now_iso() -> str:
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def _spool_dir() -> Path:
    p = Path(os.getenv("KS_SPOOL_DIR", "/app/spool")).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _spool_file(kind: str) -> Path:
    return _spool_dir() / f"pending_{kind}.jsonl"


def _worker_repo_root() -> Path:
    anchor = Path(__file__).resolve()
    for root in (anchor.parent, *anchor.parents):
        if (root / "backend" / "app" / "remote_worker.py").exists():
            return root
        if (root / "app" / "remote_worker.py").exists():
            return root
    return anchor.parents[2]


def _discover_logs_dir() -> Path:
    raw = (os.getenv("KS_DISCOVER_LOG_DIR") or "").strip()
    if raw:
        p = Path(raw).resolve()
    else:
        p = (Path(__file__).resolve().parents[1] / "logs" / "discover").resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _write_discover_log(
    *,
    cmd_id: int,
    url: str,
    cmd_args: list[str],
    started_at: str,
    finished_at: str,
    exit_code: int | None,
    stdout_text: str,
    stderr_text: str,
    note: str = "",
) -> Path:
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    out = _discover_logs_dir() / f"discover_cmd_{cmd_id}_{ts}.log"
    lines: list[str] = [
        "# KingStar Discover Execution Log",
        f"command_id: {cmd_id}",
        f"url: {url}",
        f"started_at: {started_at}",
        f"finished_at: {finished_at}",
        f"exit_code: {exit_code if exit_code is not None else 'n/a'}",
        f"note: {note}",
        "",
        "## Command",
        " ".join(cmd_args),
        "",
        "## STDOUT",
        stdout_text or "<empty>",
        "",
        "## STDERR",
        stderr_text or "<empty>",
        "",
    ]
    out.write_text("\n".join(lines), encoding="utf-8", errors="replace")
    return out


def _compute_local_worker_revision() -> str:
    """Genera una revisión local estable del runtime del worker."""
    return compute_worker_runtime_revision(__file__)


def _resolve_update_request_headers() -> dict[str, str]:
    headers: dict[str, str] = {}

    # Formato: "Authorization: Bearer ..." o "X-Api-Key: ..."
    raw_header = (os.getenv("KS_WORKER_UPDATE_AUTH_HEADER") or "").strip()
    if raw_header and ":" in raw_header:
        name, value = raw_header.split(":", 1)
        name = str(name or "").strip()
        value = str(value or "").strip()
        if name and value:
            headers[name] = value

    token = (os.getenv("KS_WORKER_UPDATE_TOKEN") or "").strip()
    if token and "Authorization" not in headers:
        headers["Authorization"] = f"Bearer {token}"

    return headers


def _merge_tree(src: Path, dst: Path) -> None:
    for child in src.iterdir():
        if child.name in {".git", ".env", ".env.windows", "venv", "__pycache__", "logs", "spool", "state", "pgdata"}:
            continue

        target = dst / child.name
        if child.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            _merge_tree(child, target)
            continue

        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(child, target)


def _attempt_url_archive_update(update_url: str, *, reason: str) -> bool:
    repo = _worker_repo_root()
    timeout_sec = max(15, _env_int("KS_WORKER_UPDATE_TIMEOUT_SEC", 45))
    headers = _resolve_update_request_headers()
    tmp_dir = Path(tempfile.mkdtemp(prefix="ks_worker_update_"))

    try:
        clean_url = str(update_url or "").strip()
        if not clean_url:
            return False

        suffix = Path(clean_url.split("?", 1)[0]).suffix or ".zip"
        pkg_file = tmp_dir / f"worker_update{suffix}"
        extract_dir = tmp_dir / "extract"

        with httpx.Client(timeout=timeout_sec, follow_redirects=True) as c:
            r = c.get(clean_url, headers=headers)
            r.raise_for_status()
            pkg_file.write_bytes(r.content)

        if not pkg_file.exists() or pkg_file.stat().st_size <= 0:
            raise RuntimeError("archivo de actualización vacío")

        custom_apply = (os.getenv("KS_WORKER_UPDATE_APPLY_COMMAND") or "").strip()
        if custom_apply:
            rendered = (
                custom_apply
                .replace("{file}", str(pkg_file))
                .replace("{repo}", str(repo))
                .replace("{url}", clean_url)
            )
            cmd = ["cmd.exe", "/c", rendered] if platform.system() == "Windows" else ["/bin/sh", "-lc", rendered]
            print(f"[worker] applying update via custom command ({reason})")
            done = subprocess.run(cmd, check=False, capture_output=True, text=True, encoding="utf-8", timeout=timeout_sec)
            if done.stdout:
                print(done.stdout.strip()[-2000:])
            if done.stderr:
                print(done.stderr.strip()[-2000:])
            if done.returncode != 0:
                raise RuntimeError(f"custom apply command failed: {done.returncode}")
            return True

        shutil.unpack_archive(str(pkg_file), str(extract_dir))
        entries = [p for p in extract_dir.iterdir()]
        src_root = entries[0] if len(entries) == 1 and entries[0].is_dir() else extract_dir

        # Desinstalar paquetes marcados para borrar ANTES de copiar los nuevos
        remove_manifest = src_root / "packages-remove.txt"
        if remove_manifest.exists():
            site_pkgs = repo / "site-packages"
            for line in remove_manifest.read_text(encoding="utf-8").splitlines():
                pkg_name = line.strip()
                if not pkg_name or pkg_name.startswith("#"):
                    continue
                for target in site_pkgs.glob(f"{pkg_name}*"):
                    if target.is_dir():
                        shutil.rmtree(target, ignore_errors=True)
                    elif target.is_file():
                        target.unlink(missing_ok=True)
                    print(f"[worker] removed package: {target.name}")

        _merge_tree(src_root, repo)
        print(f"[worker] update applied ({reason})")
        return True
    except Exception as exc:
        print(f"[worker] url update failed ({reason}): {exc}")
        return False
    finally:
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass


def _resolve_update_command() -> list[str] | None:
    env_cmd = (os.getenv("KS_WORKER_UPDATE_COMMAND") or "").strip()
    if env_cmd:
        if platform.system() == "Windows":
            return ["cmd.exe", "/c", env_cmd]
        return ["/bin/sh", "-lc", env_cmd]

    repo = _worker_repo_root()
    if not (repo / ".git").exists():
        return None

    git_exe = "git.exe" if platform.system() == "Windows" else "git"
    return [git_exe, "-C", str(repo), "pull", "--ff-only"]


def _attempt_self_update(*, reason: str, update_url: str | None = None) -> bool:
    clean_update_url = str(update_url or "").strip()
    if clean_update_url:
        if _attempt_url_archive_update(clean_update_url, reason=reason):
            print("[worker] self-update finished from URL, restarting worker")
            return True

    cmd = _resolve_update_command()
    if not cmd:
        print(f"[worker] update requested ({reason}) but no update command available")
        return False

    try:
        print(f"[worker] running self-update ({reason}): {' '.join(cmd)}")
        completed = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True, encoding="utf-8",
            timeout=max(30, _env_int("KS_WORKER_UPDATE_TIMEOUT_SEC", 300)),
        )
        if completed.stdout:
            print(completed.stdout.strip()[-2000:])
        if completed.stderr:
            print(completed.stderr.strip()[-2000:])
        if completed.returncode != 0:
            print(f"[worker] self-update failed with exit code {completed.returncode}")
            return False
        print("[worker] self-update finished, restarting worker")
        return True
    except Exception as exc:
        print(f"[worker] self-update exception: {exc}")
        return False


def _worker_lock_path() -> Path:
    explicit = (os.getenv("KS_WORKER_LOCK_FILE") or "").strip()
    if explicit:
        return Path(explicit).resolve()
    return (Path(tempfile.gettempdir()) / _WORKER_LOCK_NAME).resolve()


def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    # psutil es más fiable en Windows que os.kill(pid, 0)
    if psutil is not None:
        try:
            return psutil.pid_exists(pid)
        except Exception:
            pass
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    except Exception:
        return False
    return True


def _acquire_worker_lock() -> Path | None:
    lock_path = _worker_lock_path()
    payload = {
        "pid": os.getpid(),
        "created_at": _now_iso(),
    }

    for attempt in range(3):
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            finally:
                os.close(fd)
            return lock_path
        except FileExistsError:
            try:
                raw = lock_path.read_text(encoding="utf-8").strip()
                data = json.loads(raw) if raw else {}
                owner_pid = int(data.get("pid") or 0)
            except Exception:
                owner_pid = 0

            if owner_pid and _pid_is_running(owner_pid):
                # PID realmente activo — puede ser una instancia legítima
                if attempt == 0:
                    # Esperar un momento por si es el proceso anterior terminando
                    time.sleep(2)
                    continue
                return None

            # PID muerto o desconocido — borrar lock stale y reintentar
            try:
                lock_path.unlink(missing_ok=True)
            except Exception:
                pass
        except Exception:
            return None

    return None


def _release_worker_lock(lock_path: Path | None) -> None:
    if not lock_path:
        return
    try:
        if not lock_path.exists():
            return
        raw = lock_path.read_text(encoding="utf-8").strip()
        data = json.loads(raw) if raw else {}
        owner_pid = int(data.get("pid") or 0)
        if owner_pid != os.getpid():
            return
        lock_path.unlink(missing_ok=True)
    except Exception:
        pass


_SPOOL_LOCK = threading.Lock()


def _spool_append(kind: str, payload: dict[str, Any]) -> None:
    f = _spool_file(kind)
    with _SPOOL_LOCK:
        with f.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(payload, ensure_ascii=False) + "\n")


async def _spool_flush(client: httpx.AsyncClient) -> dict[str, int]:
    sent = 0
    kept = 0

    for kind in ("normal", "amazon"):
        f = _spool_file(kind)
        if not f.exists() or f.stat().st_size == 0:
            continue

        with _SPOOL_LOCK:
            try:
                lines = f.read_text(encoding="utf-8").splitlines()
            except Exception:
                continue

        remaining: list[str] = []
        stop_after_this = False

        for idx, line in enumerate(lines):
            if stop_after_this:
                if line.strip():
                    remaining.append(line)
                continue

            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except Exception:
                # No bloquear por una línea corrupta.
                continue

            try:
                if kind == "normal":
                    r = await client.post("/worker/normal/report", json=payload)
                else:
                    r = await client.post("/worker/amazon/report", json=payload)

                # Si el servidor responde, ya sea ok o duplicate, lo damos por enviado.
                if r.status_code >= 400:
                    r.raise_for_status()
                sent += 1
            except Exception:
                # Sin conexión / error: cortar aquí y dejar el resto para más tarde.
                remaining.append(line)
                stop_after_this = True

        with _SPOOL_LOCK:
            if remaining:
                f.write_text("\n".join(remaining) + "\n", encoding="utf-8")
                kept += len(remaining)
            else:
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    f.write_text("", encoding="utf-8")

    return {"sent": sent, "kept": kept}


def _server_url() -> str:
    url = (os.getenv("SERVER_URL") or os.getenv("KS_SERVER_URL") or "").strip()
    if not url:
        raise RuntimeError("SERVER_URL no está definido")
    return url.rstrip("/")


def _device_key() -> str:
    key = (os.getenv("DEVICE_KEY") or os.getenv("KS_DEVICE_KEY") or "").strip()
    if not key:
        key_file = (os.getenv("DEVICE_KEY_FILE") or os.getenv("KS_DEVICE_KEY_FILE") or "").strip()
        if key_file:
            try:
                key = Path(key_file).read_text(encoding="utf-8").strip()
            except Exception:
                key = ""
    if not key:
        raise RuntimeError("DEVICE_KEY no está definido")
    return key


def _collect_metrics(
    *,
    active_normal_scrapers: int = 0,
    active_amazon_scrapers: int = 0,
    active_command_ids: list[int] | None = None,
) -> dict[str, Any]:
    uptime_seconds = int(max(0.0, time.monotonic() - _START_MONO))
    cpu_percent = None
    cpu_cores = None
    ram_mb = None
    ram_used_mb = None
    ram_total_mb = None
    ram_percent = None
    # RAM del proceso worker (para diagnóstico interno)
    if _PROC is not None:
        try:
            ram_mb = int(_PROC.memory_info().rss / (1024 * 1024))
        except Exception:
            ram_mb = None
    # CPU y RAM del SISTEMA completo (la automatización del backend necesita esto, no el % del proceso)
    if psutil is not None:
        try:
            # interval=0.1 garantiza una lectura real del sistema; interval=None daría 0.0 en el primer arranque
            cpu_percent = round(float(psutil.cpu_percent(interval=0.1) or 0.0), 2)
        except Exception:
            cpu_percent = None
        try:
            cpu_cores = int(psutil.cpu_count(logical=True) or 0) or None
        except Exception:
            cpu_cores = None
        try:
            vm = psutil.virtual_memory()
            ram_percent = round(float(vm.percent), 2)
            ram_used_mb = int(vm.used / (1024 * 1024))
            ram_total_mb = int(vm.total / (1024 * 1024))
        except Exception:
            ram_percent = None
    return {
        "cpu_percent": cpu_percent,
        "cpu_cores": cpu_cores,
        "ram_mb": ram_mb,
        "ram_used_mb": ram_used_mb,
        "ram_total_mb": ram_total_mb,
        "ram_percent": ram_percent,
        "uptime_seconds": uptime_seconds,
        "active_normal_scrapers": max(0, int(active_normal_scrapers or 0)),
        "active_amazon_scrapers": max(0, int(active_amazon_scrapers or 0)),
        "active_command_ids": sorted({int(command_id) for command_id in (active_command_ids or []) if int(command_id) > 0}),
        "os_platform": platform.system(),  # "Windows", "Linux", "Darwin"
    }


async def _send_heartbeat(
    client: httpx.AsyncClient,
    *,
    active_normal_scrapers: int = 0,
    active_amazon_scrapers: int = 0,
    active_command_ids: list[int] | None = None,
) -> None:
    payload = _collect_metrics(
        active_normal_scrapers=active_normal_scrapers,
        active_amazon_scrapers=active_amazon_scrapers,
        active_command_ids=active_command_ids,
    )
    r = await client.post("/worker/heartbeat", json=payload)
    r.raise_for_status()


@dataclass
class DeviceConfig:
    enabled: bool
    mode: str
    normal_concurrency: int
    amazon_processes: int
    normal_capacity_max: int
    amazon_capacity_max: int
    sleep_seconds: int
    worker_runtime_revision: str | None
    worker_update_url: str | None
    demand_providers: list[str] = dataclasses.field(default_factory=list)
    url_order_mode: str = "manual"


async def _get_config(client: httpx.AsyncClient) -> DeviceConfig:
    r = await client.get("/worker/config")
    r.raise_for_status()
    data = r.json() or {}
    d = (data.get("device") or {})
    return DeviceConfig(
        enabled=bool(d.get("enabled")),
        mode=str(d.get("mode") or "off"),
        normal_concurrency=int(d.get("normal_concurrency") or 1),
        amazon_processes=int(d.get("amazon_processes") or 1),
        normal_capacity_max=max(1, int(d.get("normal_capacity_max") or d.get("normal_concurrency") or 1)),
        amazon_capacity_max=max(1, int(d.get("amazon_capacity_max") or d.get("amazon_processes") or 1)),
        sleep_seconds=int(d.get("sleep_seconds") or 60),
        worker_runtime_revision=str(d.get("worker_runtime_revision") or "").strip() or None,
        worker_update_url=str(d.get("worker_update_url") or "").strip() or None,
        demand_providers=list(d.get("demand_providers") or []),
        url_order_mode=str(d.get("url_order_mode") or "manual").lower(),
    )


async def _get_next_command(client: httpx.AsyncClient) -> dict[str, Any] | None:
    r = await client.get("/worker/commands/next")
    r.raise_for_status()
    data = r.json() or {}
    return data.get("command")


async def _command_done(
    client: httpx.AsyncClient,
    command_id: int,
    *,
    status: str,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    r = await client.post(
        f"/worker/commands/{command_id}/done",
        json={"status": status, "result": result, "error": error},
    )
    r.raise_for_status()


_demand_provider_index: int = 0


async def _next_url(client: httpx.AsyncClient, cfg: "DeviceConfig | None" = None) -> str | None:
    global _demand_provider_index
    _pf = (os.getenv("KS_PROVIDER_FILTER") or "").strip()

    # Si url_order_mode=demand y hay providers ordenados por demanda, rotamos entre ellos
    # pidiendo URLs del provider más urgente primero.
    if not _pf and cfg is not None and cfg.url_order_mode == "demand" and cfg.demand_providers:
        providers = cfg.demand_providers
        _demand_provider_index = _demand_provider_index % len(providers)
        provider = providers[_demand_provider_index]
        r = await client.get("/worker/normal/next-url", params={"provider": provider})
        if r.status_code == 204:
            # Sin URLs para ese provider: avanzar al siguiente
            _demand_provider_index = (_demand_provider_index + 1) % len(providers)
            r = await client.get("/worker/normal/next-url")
        elif r.status_code >= 400:
            r.raise_for_status()
        else:
            _demand_provider_index = (_demand_provider_index + 1) % len(providers)
    else:
        params = {"provider": _pf} if _pf else {}
        r = await client.get("/worker/normal/next-url", params=params)

    if r.status_code == 204:
        return None
    if r.status_code >= 400:
        r.raise_for_status()
    data = r.json() or {}
    url = (data.get("url") or "").strip()
    return url or None


async def _report_normal(
    client: httpx.AsyncClient,
    *,
    idempotency_key: str,
    url: str,
    productos: list[dict[str, Any]],
    fuente: str | None,
    error: str | None,
    collected_at: str,
) -> None:
    r = await client.post(
        "/worker/normal/report",
        json={
            "idempotency_key": idempotency_key,
            "url": url,
            "productos": productos,
            "fuente": fuente,
            "error": error,
            "collected_at": collected_at,
        },
    )
    r.raise_for_status()


async def _normal_worker_once(
    client: httpx.AsyncClient,
    queue: asyncio.Queue[dict[str, Any]],
) -> bool:
    try:
        item = queue.get_nowait()
    except asyncio.QueueEmpty:
        return False

    url = str(item.get("url") or "").strip()
    idem = str(item.get("idempotency_key") or "").strip()
    if not url or not idem:
        return False

    try:
        from app.worker_normal_playwright import scrape_products_from_url

        res = await scrape_products_from_url(url)
        collected_at = _now_iso()
        payload = {
            "idempotency_key": idem,
            "url": url,
            "productos": res.productos,
            "fuente": res.fuente,
            "error": res.error,
            "collected_at": collected_at,
        }
        try:
            await _report_normal(
                client,
                idempotency_key=idem,
                url=url,
                productos=res.productos,
                fuente=res.fuente,
                error=res.error,
                collected_at=collected_at,
            )
        except Exception:
            _spool_append("normal", payload)
        return True
    except Exception as e:
        collected_at = _now_iso()
        payload = {
            "idempotency_key": idem,
            "url": url,
            "productos": [],
            "fuente": None,
            "error": str(e),
            "collected_at": collected_at,
        }
        try:
            await _report_normal(
                client,
                idempotency_key=idem,
                url=url,
                productos=[],
                fuente=None,
                error=str(e),
                collected_at=collected_at,
            )
        except Exception:
            _spool_append("normal", payload)
        return True


# Selectores Amazon (mismo enfoque que app.amazon_scraper, sin cargar ML/DB)
_SELECTOR_CONTENEDOR = "div.s-main-slot div[data-component-type='s-search-result']"
_SELECTOR_NOMBRE = "h2.a-size-base-plus.a-spacing-none.a-color-base.a-text-normal > span"
_SELECTOR_URL = "a.a-link-normal.s-no-outline"
_SELECTOR_IMAGEN = "img.s-image"
_SELECTOR_PRECIO = "span.a-offscreen"

async def _buscar_en_amazon(nombre_producto: str, *, max_results: int = 0) -> list[dict[str, Any]]:
    dominios = ["amazon.es", "amazon.de", "amazon.fr", "amazon.it", "amazon.co.uk"]

    async def _search_in_domain(browser_context, domain):
        local_results = []
        url = f"https://www.{domain}/s?k={quote_plus(nombre_producto)}"
        page = await browser_context.new_page()
        try:
            await page.goto(url, timeout=45000, wait_until="domcontentloaded")
            await page.mouse.wheel(0, 1500)
            await asyncio.sleep(1.0)
            items = await page.query_selector_all(_SELECTOR_CONTENEDOR)
            for item in items:
                try:
                    span = await item.query_selector(_SELECTOR_NOMBRE)
                    nombre = (await span.inner_text()) if span else ""
                    nombre = (nombre or "").strip()
                    url_el = await item.query_selector(_SELECTOR_URL)
                    url_producto = (await url_el.get_attribute("href")) if url_el else ""
                    if url_producto and not url_producto.startswith("http"):
                        url_producto = f"https://www.{domain}{url_producto}"
                    url_producto = (url_producto or "").strip()
                    img_el = await item.query_selector(_SELECTOR_IMAGEN)
                    imagen = (await img_el.get_attribute("src")) if img_el else ""
                    precio_el = await item.query_selector(_SELECTOR_PRECIO)
                    precio = (await precio_el.inner_text()) if precio_el else ""
                    precio = (precio or "").replace("\xa0", "").strip()
                    if not nombre or not url_producto:
                        continue
                    local_results.append({
                        "nombre": nombre,
                        "url": url_producto,
                        "imagen": imagen,
                        "precio": precio or "No disponible",
                        "mercado": domain,
                    })
                    if max_results and len(local_results) >= max_results:
                        break
                except Exception:
                    continue
        except Exception as e:
            print(f"[worker] Error buscando en {domain}: {e}")
        finally:
            await page.close()
        return local_results

    resultados: list[dict[str, Any]] = []
    from app.worker_normal_playwright import _get_playwright_semaphore as _sem
    async with _sem(), async_playwright() as p:
        session = await open_browser_session(p)
        context = session.context if hasattr(session, "context") else await session.browser.new_context()
        tasks = [_search_in_domain(context, d) for d in dominios]
        all_results = await asyncio.gather(*tasks)
        for res_list in all_results:
            resultados.extend(res_list)
        if max_results and len(resultados) > max_results:
            resultados = resultados[:max_results]
        await session.close()
    return resultados


async def _next_product(client: httpx.AsyncClient) -> dict[str, Any] | None:
    _pf = (os.getenv("KS_PROVIDER_FILTER") or "").strip()
    params = {"provider": _pf} if _pf else {}
    r = await client.get("/worker/amazon/next-product", params=params)
    if r.status_code == 204:
        return None
    if r.status_code >= 400:
        r.raise_for_status()
    return r.json() or None


async def _report_amazon(
    client: httpx.AsyncClient,
    *,
    idempotency_key: str,
    producto_id: str,
    resultados: list[dict[str, Any]],
    error: str | None,
    collected_at: str,
) -> None:
    r = await client.post(
        "/worker/amazon/report",
        json={
            "idempotency_key": idempotency_key,
            "producto_id": producto_id,
            "resultados": resultados,
            "error": error,
            "collected_at": collected_at,
        },
    )
    r.raise_for_status()


async def _amazon_worker_once(
    client: httpx.AsyncClient,
    queue: asyncio.Queue[dict[str, Any]],
) -> bool:
    try:
        prod = queue.get_nowait()
    except asyncio.QueueEmpty:
        return False

    producto_id = str(prod.get("producto_id") or "").strip()
    nombre = str(prod.get("nombre") or "").strip()
    ean = str(prod.get("ean") or "").strip()
    idem = str(prod.get("idempotency_key") or "").strip()
    if not producto_id or not nombre:
        return False
    if not idem:
        idem = uuid.uuid4().hex

    try:
        max_results = _env_int("KS_WORKER_MAX_AMAZON_RESULTS", 0)
        # Si tenemos EAN buscamos por EAN (más preciso), si no por nombre
        query = ean if ean else nombre
        resultados = await _buscar_en_amazon(query, max_results=max_results)
        collected_at = _now_iso()
        payload = {
            "idempotency_key": idem,
            "producto_id": producto_id,
            "resultados": resultados,
            "error": None,
            "collected_at": collected_at,
        }
        try:
            await _report_amazon(
                client,
                idempotency_key=idem,
                producto_id=producto_id,
                resultados=resultados,
                error=None,
                collected_at=collected_at,
            )
        except Exception:
            _spool_append("amazon", payload)
        return True
    except Exception as e:
        collected_at = _now_iso()
        payload = {
            "idempotency_key": idem,
            "producto_id": producto_id,
            "resultados": [],
            "error": str(e),
            "collected_at": collected_at,
        }
        try:
            await _report_amazon(
                client,
                idempotency_key=idem,
                producto_id=producto_id,
                resultados=[],
                error=str(e),
                collected_at=collected_at,
            )
        except Exception:
            _spool_append("amazon", payload)
        return True


async def _run_cycle_normal(
    client: httpx.AsyncClient,
    *,
    concurrency: int,
    slot_capacity: int,
    max_items: int,
    queue: asyncio.Queue[dict[str, Any]],
    stop_event: asyncio.Event | None = None,
    desired_concurrency_getter: Any | None = None,
    task_registry: set[asyncio.Task[Any]] | None = None,
) -> dict[str, Any]:
    done = 0
    empty_hits = 0

    async def one_slot(slot_index: int) -> None:
        nonlocal done, empty_hits
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            desired_concurrency = int(desired_concurrency_getter() if callable(desired_concurrency_getter) else concurrency or 1)
            desired_concurrency = max(0, min(max(1, int(slot_capacity or concurrency or 1)), desired_concurrency))
            if desired_concurrency <= 0:
                return
            if slot_index >= desired_concurrency:
                return
            if max_items and done >= max_items:
                return
            had = await _normal_worker_once(client, queue)
            if not had:
                empty_hits += 1
                return
            done += 1

    initial_slots = max(1, int(concurrency or 1))
    tasks: list[asyncio.Task[Any]] = []
    for slot_index in range(initial_slots):
        t = asyncio.create_task(one_slot(slot_index))
        tasks.append(t)
        if task_registry is not None:
            task_registry.add(t)

    try:
        await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        if task_registry is not None:
            for t in tasks:
                task_registry.discard(t)
    return {"processed": done, "empty_hits": empty_hits}


async def _run_cycle_amazon(
    client: httpx.AsyncClient,
    *,
    concurrency: int,
    slot_capacity: int,
    max_items: int,
    queue: asyncio.Queue[dict[str, Any]],
    stop_event: asyncio.Event | None = None,
    desired_concurrency_getter: Any | None = None,
    task_registry: set[asyncio.Task[Any]] | None = None,
) -> dict[str, Any]:
    done = 0
    empty_hits = 0

    async def one_slot(slot_index: int) -> None:
        nonlocal done, empty_hits
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            desired_concurrency = int(desired_concurrency_getter() if callable(desired_concurrency_getter) else concurrency or 1)
            desired_concurrency = max(0, min(max(1, int(slot_capacity or concurrency or 1)), desired_concurrency))
            if desired_concurrency <= 0:
                return
            if slot_index >= desired_concurrency:
                return
            if max_items and done >= max_items:
                return
            had = await _amazon_worker_once(client, queue)
            if not had:
                empty_hits += 1
                return
            done += 1

    initial_slots = max(1, int(concurrency or 1))
    tasks: list[asyncio.Task[Any]] = []
    for slot_index in range(initial_slots):
        t = asyncio.create_task(one_slot(slot_index))
        tasks.append(t)
        if task_registry is not None:
            task_registry.add(t)

    try:
        await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        if task_registry is not None:
            for t in tasks:
                task_registry.discard(t)
    return {"processed": done, "empty_hits": empty_hits}


async def _run_discover_provider(
    client: httpx.AsyncClient,
    cmd_id: int,
    url: str,
) -> None:
    """Ejecuta web_scraper.py como subprocess para descubrir un proveedor.

    Solo funciona en Windows (Chrome CDP). Reporta resultado al backend
    vía /worker/commands/{cmd_id}/done cuando termina.
    """
    # Buscar el script tanto junto al worker como en validator/
    scraper_candidates = [
        Path(__file__).parent / "web_scraper.py",
        Path(__file__).resolve().parents[2] / "validator" / "web_scraper.py",
    ]
    scraper_path = next((p for p in scraper_candidates if p.exists()), None)
    if scraper_path is None:
        await _command_done(
            client,
            cmd_id,
            status="failed",
            error="web_scraper.py no encontrado. Busca en: "
                  + ", ".join(str(p) for p in scraper_candidates),
        )
        return

    # Construir URL del backend a partir del cliente actual
    backend_url = str(client.base_url).rstrip("/")

    async def _port_open(host: str, port: int, timeout: float = 0.8) -> bool:
        try:
            conn = asyncio.open_connection(host, port)
            reader, writer = await asyncio.wait_for(conn, timeout=timeout)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            return True
        except Exception:
            return False

    async def _ensure_debug_chrome() -> asyncio.subprocess.Process | None:
        # Si ya hay Chrome CDP escuchando, reutilizarlo.
        if await _port_open("127.0.0.1", 9222):
            return None

        if platform.system() != "Windows":
            return None

        chrome_path = locate_local_chrome()
        if not chrome_path:
            raise RuntimeError(
                "No se encontró Google Chrome local para discover_provider. "
                "Configura KS_WORKER_CHROME_PATH o instala Chrome."
            )

        profile_dir = _spool_dir() / "chrome_discover_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)

        proc = await asyncio.create_subprocess_exec(
            chrome_path,
            "--remote-debugging-port=9222",
            f"--user-data-dir={str(profile_dir)}",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )

        for _ in range(40):
            if await _port_open("127.0.0.1", 9222):
                return proc
            await asyncio.sleep(0.25)

        try:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        raise RuntimeError("No se pudo iniciar Chrome con depuración remota en puerto 9222")

    # Normalizar URL: asegurar que tenga esquema https://
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url

    cmd_args = [
        sys.executable, str(scraper_path),
        "--url", url,
        "--create-provider",
        "--reset-resume-state",
        "--no-persist-state",
        "--upload-enabled",
        "--backend-url", backend_url,
        "--depth", "2",
        "--max-categories", "200",
        "--max-subcategories", "100",
        "--max-pages", "50",
        "--validation-sample", "0",
    ]

    discover_cdp_host = (os.getenv("KS_DISCOVER_CDP_HOST") or "").strip()
    if discover_cdp_host:
        # En Docker Desktop (Linux container en Windows), host.docker.internal puede resolver
        # primero a IPv6 y urllib en web_scraper falla con "Network is unreachable".
        # Si hay IPv4 disponible, forzamos IPv4 para CDP.
        resolved_cdp_host = discover_cdp_host
        try:
            infos = socket.getaddrinfo(discover_cdp_host, 9222, proto=socket.IPPROTO_TCP)
            ipv4 = next((info[4][0] for info in infos if info[0] == socket.AF_INET), "")
            if ipv4:
                resolved_cdp_host = ipv4
        except Exception:
            pass

        cmd_args.extend(["--cdp-host", resolved_cdp_host])

    manual_capture = os.getenv("KS_DISCOVER_MANUAL_CAPTURE", "0").strip().lower() in {"1", "true", "yes", "y"}
    if manual_capture:
        cmd_args.append("--manual-capture")
        manual_wait = max(0, _env_int("KS_DISCOVER_MANUAL_WAIT_SECONDS", 0))
        if manual_wait > 0:
            cmd_args.extend(["--manual-wait-seconds", str(manual_wait)])

    async def _upload_verified_products(result_data: dict[str, Any]) -> dict[str, int]:
        urls = result_data.get("all_urls") or []
        if not isinstance(urls, list):
            return {"urls": 0, "reported": 0, "errors": 0}

        urls_norm = [str(u).strip() for u in urls if str(u).strip()]
        if not urls_norm:
            return {"urls": 0, "reported": 0, "errors": 0}

        reported = 0
        errors = 0
        for target_url in urls_norm:
            idem = f"discover-{cmd_id}-{uuid.uuid4().hex}"
            try:
                from app.worker_normal_playwright import scrape_products_from_url

                res = await scrape_products_from_url(target_url)
                collected_at = _now_iso()
                payload = {
                    "idempotency_key": idem,
                    "url": target_url,
                    "productos": res.productos,
                    "fuente": res.fuente,
                    "error": res.error,
                    "collected_at": collected_at,
                }
                try:
                    await _report_normal(
                        client,
                        idempotency_key=idem,
                        url=target_url,
                        productos=res.productos,
                        fuente=res.fuente,
                        error=res.error,
                        collected_at=collected_at,
                    )
                except Exception:
                    _spool_append("normal", payload)
                reported += 1
            except Exception:
                errors += 1
                collected_at = _now_iso()
                payload = {
                    "idempotency_key": idem,
                    "url": target_url,
                    "productos": [],
                    "fuente": "discover_verification",
                    "error": "discover_verification_upload_error",
                    "collected_at": collected_at,
                }
                try:
                    await _report_normal(
                        client,
                        idempotency_key=idem,
                        url=target_url,
                        productos=[],
                        fuente="discover_verification",
                        error="discover_verification_upload_error",
                        collected_at=collected_at,
                    )
                except Exception:
                    _spool_append("normal", payload)

        return {"urls": len(urls_norm), "reported": reported, "errors": errors}

    launched_chrome: asyncio.subprocess.Process | None = None
    proc: asyncio.subprocess.Process | None = None
    started_at = _now_iso()
    stdout_text = ""
    stderr_text = ""
    exit_code: int | None = None
    try:
        launched_chrome = await _ensure_debug_chrome()

        proc = await asyncio.create_subprocess_exec(
            *cmd_args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(), timeout=3600  # máx 1 hora
        )
        exit_code = proc.returncode
        stdout_text = (stdout_bytes or b"").decode("utf-8", errors="replace")
        stderr_text = (stderr_bytes or b"").decode("utf-8", errors="replace")

        log_path = _write_discover_log(
            cmd_id=cmd_id,
            url=url,
            cmd_args=[str(x) for x in cmd_args],
            started_at=started_at,
            finished_at=_now_iso(),
            exit_code=exit_code,
            stdout_text=stdout_text,
            stderr_text=stderr_text,
            note="process_finished",
        )

        # exit code 2 = CAPTCHA abort
        if exit_code == 2:
            await _command_done(
                client, cmd_id, status="done",
                result={
                    "state": "captcha_abort",
                    "url": url,
                    "stdout": stdout_text[-2000:],
                    "discover_log_file": str(log_path),
                },
            )
            return

        if exit_code != 0:
            await _command_done(
                client, cmd_id, status="failed",
                error=(
                    f"web_scraper.py salió con código {exit_code}\n"
                    f"{stderr_text[-1000:]}\n"
                    f"Log: {log_path}"
                ),
            )
            return

        # Intentar parsear el JSON de resultado del stdout o buscar el archivo JSON generado
        result_data: dict[str, Any] = {"state": "done", "url": url}
        import re
        # Caso 1: scraper con --no-persist-state imprime "KS_DISCOVER_RESULT: {...}"
        ks_result_match = re.search(r"KS_DISCOVER_RESULT: (.+)", stdout_text)
        if ks_result_match:
            try:
                result_data.update(json.loads(ks_result_match.group(1)))
            except Exception:
                pass
        # Caso 2: scraper escribió el JSON a disco (sin --no-persist-state)
        json_match = re.search(r"Resultado guardado en: (.+\.json)", stdout_text)
        if json_match:
            json_path = Path(json_match.group(1).strip())
            if json_path.exists():
                with open(json_path, "r", encoding="utf-8") as f:
                    result_data.update(json.load(f))

        # Subir productos detectados durante la fase de verificación URL a la cola normal
        # (si no hay conexión, se guardan en spool y se reintentan automáticamente).
        upload_summary = await _upload_verified_products(result_data)
        result_data["verification_products_upload"] = upload_summary
        result_data["state"] = "done"
        result_data["discover_log_file"] = str(log_path)

        await _command_done(client, cmd_id, status="done", result=result_data)

    except asyncio.TimeoutError:
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
        log_path = _write_discover_log(
            cmd_id=cmd_id,
            url=url,
            cmd_args=[str(x) for x in cmd_args],
            started_at=started_at,
            finished_at=_now_iso(),
            exit_code=None,
            stdout_text=stdout_text,
            stderr_text=stderr_text,
            note="timeout",
        )
        await _command_done(
            client,
            cmd_id,
            status="failed",
            error=f"Timeout: discover tardó más de 1 hora\nLog: {log_path}",
        )
    except Exception as exc:
        log_path = _write_discover_log(
            cmd_id=cmd_id,
            url=url,
            cmd_args=[str(x) for x in cmd_args],
            started_at=started_at,
            finished_at=_now_iso(),
            exit_code=exit_code,
            stdout_text=stdout_text,
            stderr_text=stderr_text,
            note=f"exception: {exc}",
        )
        await _command_done(client, cmd_id, status="failed", error=f"{exc}\nLog: {log_path}")
    finally:
        if launched_chrome is not None:
            try:
                launched_chrome.terminate()
                await asyncio.wait_for(launched_chrome.wait(), timeout=10)
            except Exception:
                try:
                    launched_chrome.kill()
                except Exception:
                    pass


async def _execute_mode(
    client: httpx.AsyncClient,
    mode: str,
    cfg: DeviceConfig,
    *,
    normal_queue: asyncio.Queue[dict[str, Any]],
    amazon_queue: asyncio.Queue[dict[str, Any]],
    stop_event: asyncio.Event | None = None,
    runtime_state: dict[str, Any] | None = None,
    task_registry: dict[str, set[asyncio.Task[Any]]] | None = None,
) -> dict[str, Any]:
    max_urls = _env_int("KS_WORKER_MAX_URLS_PER_CYCLE", 2000)
    max_products = _env_int("KS_WORKER_MAX_PRODUCTS_PER_CYCLE", 2000)

    def _runtime_cfg() -> DeviceConfig:
        candidate = runtime_state.get("cfg") if isinstance(runtime_state, dict) else None
        return candidate if isinstance(candidate, DeviceConfig) else cfg

    result: dict[str, Any] = {"mode": mode}
    if mode in {"amazon", "both"}:
        result["amazon"] = await _run_cycle_amazon(
            client,
            concurrency=max(1, int(cfg.amazon_processes or 1)),
            slot_capacity=max(1, int(_runtime_cfg().amazon_capacity_max or cfg.amazon_capacity_max or cfg.amazon_processes or 1)),
            max_items=max_products,
            queue=amazon_queue,
            stop_event=stop_event,
            desired_concurrency_getter=lambda: max(0, int(_runtime_cfg().amazon_processes or 0)) if _runtime_cfg().enabled and _runtime_cfg().mode in {"amazon", "both"} else 0,
            task_registry=task_registry.get("amazon") if isinstance(task_registry, dict) else None,
        )
    if mode in {"normal", "both"}:
        result["normal"] = await _run_cycle_normal(
            client,
            concurrency=max(1, int(cfg.normal_concurrency or 1)),
            slot_capacity=max(1, int(_runtime_cfg().normal_capacity_max or cfg.normal_capacity_max or cfg.normal_concurrency or 1)),
            max_items=max_urls,
            queue=normal_queue,
            stop_event=stop_event,
            desired_concurrency_getter=lambda: max(0, int(_runtime_cfg().normal_concurrency or 0)) if _runtime_cfg().enabled and _runtime_cfg().mode in {"normal", "both"} else 0,
            task_registry=task_registry.get("normal") if isinstance(task_registry, dict) else None,
        )
    return result


async def _prefetch_normal(
    client: httpx.AsyncClient,
    q: asyncio.Queue[dict[str, Any]],
    *,
    target: int,
    cfg: "DeviceConfig | None" = None,
) -> None:
    while q.qsize() < target:
        try:
            url = await _next_url(client, cfg)
        except Exception:
            return
        if not url:
            return
        q.put_nowait({"url": url, "idempotency_key": uuid.uuid4().hex, "fetched_at": _now_iso()})


async def _prefetch_amazon(client: httpx.AsyncClient, q: asyncio.Queue[dict[str, Any]], *, target: int) -> None:
    while q.qsize() < target:
        try:
            prod = await _next_product(client)
        except Exception:
            return
        if not prod:
            return
        prod = dict(prod)
        prod["idempotency_key"] = uuid.uuid4().hex
        prod["fetched_at"] = _now_iso()
        q.put_nowait(prod)


async def main() -> int:
    lock_path = _acquire_worker_lock()
    if lock_path is None:
        print("[worker] Ya hay otra instancia activa. Saliendo.")
        return 0

    base_url = _server_url()
    key = _device_key()

    run_once = os.getenv("KS_WORKER_RUN_ONCE", "0").strip().lower() in {"1", "true", "yes", "y"}
    local_worker_revision = _compute_local_worker_revision()

    # Autodetección: algunos despliegues exponen FastAPI bajo /api (nginx).
    # Importante: no abortar el worker por fallos transitorios (DNS/arranque del backend).
    candidates: list[str] = [base_url]
    if base_url.endswith("/api"):
        candidates.append(base_url[: -len("/api")])
    else:
        candidates.append(base_url + "/api")

    async def _connect_client() -> httpx.AsyncClient:
        probe_attempts = max(1, _env_int("KS_WORKER_CONNECT_ATTEMPTS", 5))
        sleep_base = float(os.getenv("KS_WORKER_CONNECT_SLEEP_SEC", "2").strip() or "2")
        timeout = httpx.Timeout(60.0, connect=20.0)

        last_err: Exception | None = None
        while True:
            for cand in candidates:
                for attempt in range(1, probe_attempts + 1):
                    test_client: httpx.AsyncClient | None = None
                    try:
                        test_client = httpx.AsyncClient(
                            base_url=cand,
                            headers={"X-Worker-Key": key},
                            timeout=timeout,
                        )
                        await _get_config(test_client)
                        return test_client
                    except Exception as e:
                        last_err = e
                        if test_client is not None:
                            try:
                                await test_client.aclose()
                            except Exception:
                                pass
                        print(f"[worker] Intento {attempt}/{probe_attempts} fallido ({cand}): {type(e).__name__}: {e}")
                        # backoff corto antes de reintentar (evita crash-loop)
                        await asyncio.sleep(min(10.0, sleep_base * attempt))

            # Si ninguna URL respondió, esperar un poco y volver a intentar.
            print(f"[worker] No se pudo conectar. Reintentando en 30s... (ultimo error: {last_err})")
            await asyncio.sleep(30.0)

            # Para no silenciar bugs permanentes: si el error es HTTP 401, no va a mejorar.
            if isinstance(last_err, httpx.HTTPStatusError) and last_err.response.status_code == 401:
                raise RuntimeError(
                    f"No se pudo autenticar con el backend (X-Worker-Key inválida). SERVER_URL candidates={candidates}. Error: {last_err}"
                )

    print("[worker] Conectando con el servidor...")
    client = await _connect_client()
    print("[worker] Conectado OK")

    # Comprobacion de update al arrancar: UNA VEZ antes del bucle principal.
    try:
        print("[worker] Comprobando actualizaciones...")
        startup_cfg = await _get_config(client)
        startup_rev = str(getattr(startup_cfg, "worker_runtime_revision", None) or "").strip()
        startup_url = str(getattr(startup_cfg, "worker_update_url", None) or "").strip() or None
        if startup_rev and startup_rev != local_worker_revision:
            print(f"[worker] Actualizacion disponible ({local_worker_revision} -> {startup_rev})")
            print("[worker] Descargando actualizacion...")
            loop = asyncio.get_event_loop()
            updated = await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    lambda: _attempt_self_update(reason=f"startup:{startup_rev}", update_url=startup_url),
                ),
                timeout=60.0,
            )
            if updated:
                print("[worker] Actualizacion aplicada, reiniciando...")
                _release_worker_lock(lock_path)
                raise SystemExit(_UPDATE_EXIT_CODE)
            print("[worker] No se pudo actualizar, continuando con version actual")
        else:
            print(f"[worker] Version actual: {local_worker_revision} (al dia)")
    except SystemExit:
        raise
    except asyncio.TimeoutError:
        print("[worker] Timeout descargando actualizacion, continuando con version actual")
    except Exception as _startup_upd_err:
        print(f"[worker] Comprobacion de actualizacion fallo: {_startup_upd_err}")

    # Nota: en httpx, si usas el cliente antes de `async with`, el cliente queda "abierto" y
    # volver a entrar al context manager lanza `Cannot open a client instance more than once.`.
    # Aquí mantenemos el cliente vivo durante toda la ejecución y lo cerramos al salir.
    try:
        normal_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        amazon_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        last_cfg: DeviceConfig | None = None
        heartbeat_sec = max(5, _env_int("KS_WORKER_HEARTBEAT_SEC", 15))
        heartbeat_task: asyncio.Task[None] | None = None
        stop_event = asyncio.Event()
        active_cycle_tasks: dict[str, set[asyncio.Task[Any]]] = {"normal": set(), "amazon": set()}
        active_command_ids: set[int] = set()
        runtime_state: dict[str, Any] = {
            "cfg": None,
            "draining_stop": False,
            "pending_update_revision": None,
            "next_update_retry_at": 0.0,
        }

        def _flag_update_if_needed(cfg: DeviceConfig | None) -> None:
            if not isinstance(cfg, DeviceConfig):
                return
            server_rev = str(getattr(cfg, "worker_runtime_revision", None) or "").strip()
            if not server_rev or server_rev == local_worker_revision:
                return
            if runtime_state.get("pending_update_revision") != server_rev:
                runtime_state["pending_update_revision"] = server_rev
                runtime_state["next_update_retry_at"] = 0.0

        def _active_scraper_counts() -> tuple[int, int]:
            return (len(active_cycle_tasks["normal"]), len(active_cycle_tasks["amazon"]))

        async def _heartbeat_loop() -> None:
            nonlocal last_cfg
            # Heartbeat en background para que siga actualizando métricas aunque
            # estemos dentro de ciclos largos de scraping.
            while True:
                try:
                    active_normal, active_amazon = _active_scraper_counts()
                    heartbeat_command_ids = sorted(active_command_ids)
                    await _send_heartbeat(
                        client,
                        active_normal_scrapers=active_normal,
                        active_amazon_scrapers=active_amazon,
                        active_command_ids=heartbeat_command_ids,
                    )
                except Exception:
                    pass
                try:
                    refreshed_cfg = await _get_config(client)
                    last_cfg = refreshed_cfg
                    runtime_state["cfg"] = refreshed_cfg
                    _flag_update_if_needed(refreshed_cfg)
                except Exception:
                    pass
                await asyncio.sleep(heartbeat_sec)

        # Arrancar el heartbeat en background (una sola vez).
        heartbeat_task = asyncio.create_task(_heartbeat_loop())
        print("[worker] Listo. Esperando trabajo...")

        async def _maintenance_tick(cfg: DeviceConfig) -> None:
            # Los updates solo se aplican al arrancar (ver bloque startup arriba).

            # Reenvío de reportes pendientes (si vuelve la conexión)
            try:
                await _spool_flush(client)
            except Exception:
                pass

            # Comandos puntuales: permitir responder incluso cuando está "off" o durmiendo
            try:
                cmd = await _get_next_command(client)
            except Exception:
                cmd = None

            if not cmd:
                return

            cmd_id = int(cmd["id"])
            cmd_name = str(cmd.get("command") or "")

            async def _run_background_command(command_id: int, awaitable: Any) -> None:
                active_command_ids.add(command_id)
                try:
                    await awaitable
                finally:
                    active_command_ids.discard(command_id)

            if cmd_name == "discover_provider":
                url_to_discover = str(cmd.get("payload", {}).get("url") or cmd.get("url") or "")
                if not url_to_discover:
                    raise RuntimeError("discover_provider: falta el campo 'url' en el comando")
                # Lanzar en background para no bloquear el loop principal.
                asyncio.create_task(
                    _run_background_command(cmd_id, _run_discover_provider(client, cmd_id, url_to_discover)),
                    name=f"discover_{cmd_id}",
                )
                # El task en background reportará el estado final (done/failed).
                return

            active_command_ids.add(cmd_id)
            try:
                if cmd_name == "run_normal_once":
                    res = await _execute_mode(
                        client,
                        "normal",
                        cfg,
                        normal_queue=normal_queue,
                        amazon_queue=amazon_queue,
                        stop_event=stop_event,
                        runtime_state=runtime_state,
                        task_registry=active_cycle_tasks,
                    )
                elif cmd_name == "run_amazon_once":
                    res = await _execute_mode(
                        client,
                        "amazon",
                        cfg,
                        normal_queue=normal_queue,
                        amazon_queue=amazon_queue,
                        stop_event=stop_event,
                        runtime_state=runtime_state,
                        task_registry=active_cycle_tasks,
                    )
                elif cmd_name == "run_both_once":
                    res = await _execute_mode(
                        client,
                        "both",
                        cfg,
                        normal_queue=normal_queue,
                        amazon_queue=amazon_queue,
                        stop_event=stop_event,
                        runtime_state=runtime_state,
                        task_registry=active_cycle_tasks,
                    )
                elif cmd_name == "stop_now":
                    runtime_state["draining_stop"] = True
                    stop_event.set()
                    res = {"stopped": True}
                elif cmd_name == "update_worker":
                    res = {"update_requested": True}
                    await _command_done(client, cmd_id, status="done", result=res)
                    cfg_candidate = runtime_state.get("cfg") if isinstance(runtime_state, dict) else None
                    update_url = cfg_candidate.worker_update_url if isinstance(cfg_candidate, DeviceConfig) else None
                    if _attempt_self_update(reason=f"command:{cmd_id}", update_url=update_url):
                        raise SystemExit(_UPDATE_EXIT_CODE)
                    return
                else:
                    raise RuntimeError(f"Comando desconocido: {cmd_name}")

                await _command_done(client, cmd_id, status="done", result=res)
            except Exception as e:
                await _command_done(client, cmd_id, status="failed", error=str(e))
            finally:
                active_command_ids.discard(cmd_id)

        async def _sleep_with_maintenance(total_sec: int, cfg: DeviceConfig) -> None:
            remaining = max(0, int(total_sec))
            while remaining > 0:
                await _maintenance_tick(cfg)
                await asyncio.sleep(1)
                remaining -= 1

        while True:
            # 0) Mantenimiento: heartbeat + flush + comandos
            if last_cfg is not None:
                await _maintenance_tick(last_cfg)

            # 1) Config (si no hay conexión, usar la última config conocida)
            try:
                cfg = await _get_config(client)
                last_cfg = cfg
                runtime_state["cfg"] = cfg
                _flag_update_if_needed(cfg)
            except Exception:
                if last_cfg is None:
                    await asyncio.sleep(5)
                    continue
                cfg = last_cfg

            # 2) Precargar trabajo para poder seguir si cae el servidor
            _concurrency_now = max(1, int(cfg.normal_concurrency or 1))
            _amazon_now = max(1, int(cfg.amazon_processes or 1))
            prefetch_normal = _env_int("KS_WORKER_PREFETCH_NORMAL", min(500, _concurrency_now * 3))
            prefetch_amazon = _env_int("KS_WORKER_PREFETCH_AMAZON", min(200, _amazon_now * 3))
            if cfg.enabled and cfg.mode in {"normal", "both"}:
                await _prefetch_normal(client, normal_queue, target=prefetch_normal, cfg=cfg)
            if cfg.enabled and cfg.mode in {"amazon", "both"}:
                await _prefetch_amazon(client, amazon_queue, target=prefetch_amazon)

            # 1) Comandos puntuales en cola (panel)
            await _maintenance_tick(cfg)
            if run_once:
                return 0

            # 2) Modo continuo según config
            if runtime_state.get("draining_stop"):
                await _sleep_with_maintenance(1, cfg)
                continue

            if not cfg.enabled or cfg.mode in {"", "off"}:
                if run_once:
                    return 0
                # Aprovechar el sleep para auto-actualizar si hay revisión pendiente
                pending_rev = runtime_state.get("pending_update_revision")
                retry_at = runtime_state.get("next_update_retry_at", 0.0)
                if pending_rev and time.monotonic() >= retry_at:
                    print(f"[worker] Auto-update en modo off ({local_worker_revision} -> {pending_rev})")
                    cfg_now = runtime_state.get("cfg") if isinstance(runtime_state, dict) else None
                    update_url_now = cfg_now.worker_update_url if isinstance(cfg_now, DeviceConfig) else None
                    loop = asyncio.get_event_loop()
                    try:
                        updated = await asyncio.wait_for(
                            loop.run_in_executor(
                                None,
                                lambda: _attempt_self_update(reason=f"auto:{pending_rev}", update_url=update_url_now),
                            ),
                            timeout=120.0,
                        )
                    except asyncio.TimeoutError:
                        updated = False
                        print("[worker] Auto-update timeout")
                    if updated:
                        _release_worker_lock(lock_path)
                        raise SystemExit(_UPDATE_EXIT_CODE)
                    runtime_state["next_update_retry_at"] = time.monotonic() + 300.0
                print(f"[worker] Modo: {cfg.mode or 'off'} — esperando activacion en el panel...")
                await _sleep_with_maintenance(max(5, int(cfg.sleep_seconds or 60)), cfg)
                continue

            cycle_processed = 0
            cycle_result: dict[str, Any] = {}
            n_scrapers = max(0, int(cfg.normal_concurrency or 0)) if cfg.mode in {"normal", "both"} else 0
            n_amazon = max(0, int(cfg.amazon_processes or 0)) if cfg.mode in {"amazon", "both"} else 0
            _abiertos = []
            if n_scrapers:
                _abiertos.append(f"{n_scrapers} scraper{'s' if n_scrapers != 1 else ''}")
            if n_amazon:
                _abiertos.append(f"{n_amazon} proceso{'s' if n_amazon != 1 else ''} Amazon")
            print(f"[worker] Trabajando -> {' | '.join(_abiertos) or 'sin slots activos'}")
            try:
                cycle_result = await _execute_mode(
                    client,
                    cfg.mode,
                    cfg,
                    normal_queue=normal_queue,
                    amazon_queue=amazon_queue,
                    stop_event=stop_event,
                    runtime_state=runtime_state,
                    task_registry=active_cycle_tasks,
                )
                cycle_processed = (
                    int((cycle_result.get("normal") or {}).get("processed") or 0)
                    + int((cycle_result.get("amazon") or {}).get("processed") or 0)
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

            if run_once:
                return 0

            # Auto-update entre ciclos: si hay revisión pendiente y no hay scrapers activos, actualizar ahora.
            pending_rev = runtime_state.get("pending_update_revision")
            retry_at = runtime_state.get("next_update_retry_at", 0.0)
            if pending_rev and time.monotonic() >= retry_at:
                active_n, active_a = _active_scraper_counts()
                if active_n == 0 and active_a == 0:
                    print(f"[worker] Auto-update entre ciclos ({local_worker_revision} -> {pending_rev})")
                    cfg_now = runtime_state.get("cfg") if isinstance(runtime_state, dict) else None
                    update_url_now = cfg_now.worker_update_url if isinstance(cfg_now, DeviceConfig) else None
                    loop = asyncio.get_event_loop()
                    try:
                        updated = await asyncio.wait_for(
                            loop.run_in_executor(
                                None,
                                lambda: _attempt_self_update(reason=f"auto:{pending_rev}", update_url=update_url_now),
                            ),
                            timeout=120.0,
                        )
                    except asyncio.TimeoutError:
                        updated = False
                        print("[worker] Auto-update timeout")
                    if updated:
                        _release_worker_lock(lock_path)
                        raise SystemExit(_UPDATE_EXIT_CODE)
                    # Reintentar en 5 minutos si falla
                    runtime_state["next_update_retry_at"] = time.monotonic() + 300.0

            # Si el ciclo procesó trabajo, reiniciar inmediatamente sin dormir.
            # Solo dormimos cuando no había nada que hacer, para no martillar el servidor.
            proc_n = int((cycle_result.get("normal") or {}).get("processed") or 0)
            proc_a = int((cycle_result.get("amazon") or {}).get("processed") or 0)
            cola_n = normal_queue.qsize()
            cola_a = amazon_queue.qsize()
            if cycle_processed == 0:
                print(
                    f"[worker] Sin trabajo ahora ({n_scrapers} scraper / {n_amazon} Amazon abiertos), "
                    f"reintento en {cfg.sleep_seconds}s"
                )
                await _sleep_with_maintenance(max(5, int(cfg.sleep_seconds or 60)), cfg)
            else:
                _hecho = []
                if proc_n:
                    _hecho.append(f"{proc_n} productos (normal)")
                if proc_a:
                    _hecho.append(f"{proc_a} comparaciones (Amazon)")
                print(
                    f"[worker] OK -> {' | '.join(_hecho)} | "
                    f"en cola: {cola_n} URLs, {cola_a} Amazon"
                )
    finally:
        if heartbeat_task is not None:
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except BaseException:
                pass
        try:
            await client.aclose()
        except Exception:
            pass
        _release_worker_lock(lock_path)

    return 0


if __name__ == "__main__":
    try:
        sys.exit(int(asyncio.run(main()) or 0))
    except (KeyboardInterrupt, asyncio.CancelledError):
        sys.exit(0)
    except SystemExit as _e:
        sys.exit(int(getattr(_e, "code", 0) or 0))
