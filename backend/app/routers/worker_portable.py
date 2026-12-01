"""Endpoints para descargar el worker portable de Windows con clave inyectada."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_async_session
from app.models import WorkerDevice
from app.routers.admin_users import require_admin
from app.worker_update_settings import (
    save_worker_update_settings,
    load_worker_update_settings,
)
from app.worker_runtime_manifest import compute_worker_runtime_revision

router = APIRouter(tags=["worker-portable"])

_BASE_ZIP_PATH = Path(os.getenv("KS_WORKER_PORTABLE_BASE_ZIP", "/app/data/worker-portable/worker-win-base.zip"))
_CODE_ZIP_PATH = Path(os.getenv("KS_WORKER_CODE_ZIP", "/app/data/worker-portable/worker-code-update.zip"))

# Archivos del worker a incluir en el ZIP portable (rutas dentro del contenedor)
_WORKER_FILES = [
    "remote_worker.py",
    "worker_browser.py",
    "worker_normal_playwright.py",
    "worker_runtime_manifest.py",
    "worker_supervisor.py",
    "scrapling_fase0.py",
    "__init__.py",
]
_WORKER_APP_SRC  = Path(os.getenv("KS_WORKER_APP_SRC",  "/app/app"))
_WORKER_VAL_DIR  = Path(os.getenv("KS_WORKER_VAL_DIR",  "/app/../distributed-worker/validator"))

# run-worker-portable.ps1 equivalente al run-worker.ps1 del worker local
_PS1_TEMPLATE = r"""param([switch]$RunOnce)
$ErrorActionPreference = 'Stop'
if ($null -ne (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue)) {
    $PSNativeCommandUseErrorActionPreference = $false
}

function Import-EnvFile([string]$path) {
    if (-not (Test-Path $path)) { return }
    Get-Content $path | ForEach-Object {
        $line = [string]$_
        if ($line -match '^\s*#' -or $line -notmatch '=') { return }
        $name, $value = $line -split '=', 2
        if (-not $name) { return }
        $cleanName = $name.Trim().Trim([char]0xFEFF)
        $safeValue = if ($null -eq $value) { '' } else { $value.Trim() }
        [Environment]::SetEnvironmentVariable($cleanName, $safeValue, 'Process')
    }
}

function Get-EnvInt([string]$Name, [int]$Default) {
    $raw = [Environment]::GetEnvironmentVariable($Name, 'Process')
    if ([string]::IsNullOrWhiteSpace($raw)) { return $Default }
    try { return [int]$raw } catch { return $Default }
}

function Get-EnvBool([string]$Name, [bool]$Default) {
    $raw = [Environment]::GetEnvironmentVariable($Name, 'Process')
    if ([string]::IsNullOrWhiteSpace($raw)) { return $Default }
    $v = $raw.Trim().ToLowerInvariant()
    if ($v -in @('1', 'true', 'yes', 'y', 'on')) { return $true }
    if ($v -in @('0', 'false', 'no', 'n', 'off')) { return $false }
    return $Default
}

$WorkerDir    = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe    = Join-Path $WorkerDir "python\python.exe"
$SitePackages = Join-Path $WorkerDir "site-packages"
$EnvFile      = Join-Path $WorkerDir ".env.windows"
$LogDir       = Join-Path $WorkerDir "logs"

Import-EnvFile $EnvFile

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

# Python embedded ignora PYTHONPATH — hay que parchear el archivo ._pth para
# incluir WorkerDir (donde esta app/) y site-packages.
# Lo hacemos una sola vez: si las rutas ya estan en el .pth, no tocamos nada.
$PythonDir = Join-Path $WorkerDir "python"
$PthFile = Get-ChildItem -Path $PythonDir -Filter "python*._pth" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($PthFile) {
    $pthContent = Get-Content -LiteralPath $PthFile.FullName -Raw -ErrorAction SilentlyContinue
    $needsWorkerDir = $pthContent -notlike "*$WorkerDir*"
    if ($needsWorkerDir) {
        $extra = "`r`n# Added by run-worker-portable.ps1`r`n$WorkerDir`r`n$SitePackages`r`n"
        Add-Content -LiteralPath $PthFile.FullName -Value $extra -NoNewline
        Write-Host "[worker] sys.path parchado en $($PthFile.Name)" -ForegroundColor Gray
    }
}

$env:PYTHONWARNINGS     = "ignore::DeprecationWarning"
$env:KS_WORKER_PORTABLE = "1"
# Ampliar heap de Node.js para el driver de Playwright (evita OOM con muchos Chromiums)
$env:NODE_OPTIONS       = "--max-old-space-size=8192"

# Rutas de navegadores — usar la del ZIP
$BrowsersPath = Join-Path $WorkerDir "browsers"
$env:PLAYWRIGHT_BROWSERS_PATH = $BrowsersPath
$env:PATCHRIGHT_BROWSERS_PATH = $BrowsersPath

$env:KS_WORKER_LOCK_FILE = Join-Path $LogDir "remote_worker.lock"

if ($RunOnce) {
    [Environment]::SetEnvironmentVariable('KS_WORKER_RUN_ONCE', '1', 'Process')
}

if (-not (Test-Path $PythonExe)) {
    Write-Host "ERROR: No se encontro python\python.exe" -ForegroundColor Red
    Write-Host "Asegurate de haber descomprimido el ZIP completo." -ForegroundColor Yellow
    pause; exit 1
}

$DeviceKey = [Environment]::GetEnvironmentVariable('DEVICE_KEY', 'Process')
if ([string]::IsNullOrWhiteSpace($DeviceKey) -or $DeviceKey -eq '__PLACEHOLDER__') {
    Write-Host "ERROR: DEVICE_KEY no configurada en .env.windows" -ForegroundColor Red
    pause; exit 1
}

$ServerUrl = [Environment]::GetEnvironmentVariable('SERVER_URL', 'Process')
if ([string]::IsNullOrWhiteSpace($ServerUrl) -or $ServerUrl -eq '__PLACEHOLDER__') {
    Write-Host "ERROR: SERVER_URL no configurada en .env.windows" -ForegroundColor Red
    pause; exit 1
}

Write-Host "Worker Open Profit (portable)" -ForegroundColor Cyan
Write-Host "Servidor: $ServerUrl" -ForegroundColor Gray
Write-Host "Python:   $PythonExe" -ForegroundColor Gray
Write-Host ""

# Si ya hay worker Python activo, cerrarlo antes de arrancar uno nuevo
$existingWorkers = @(
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Name -in @('python.exe', 'pythonw.exe') -and
            $_.CommandLine -like '*-m app.remote_worker*' -and
            $_.CommandLine -like "*$WorkerDir*"
        }
)
if ($existingWorkers.Count -gt 0) {
    $pids = ($existingWorkers | Select-Object -ExpandProperty ProcessId) -join ', '
    Write-Host "[worker] Cerrando instancia anterior (PID: $pids)..." -ForegroundColor Yellow
    $existingWorkers | ForEach-Object {
        try { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } catch {}
    }
    Start-Sleep -Seconds 2
}

# Cleanup al arrancar
$cleanupEnabled = Get-EnvBool -Name 'KS_WORKER_STARTUP_CLEANUP' -Default $true
$cleanupOnUpdate = Get-EnvBool -Name 'KS_WORKER_CLEANUP_ON_UPDATE' -Default $true

function Invoke-WorkerCleanup([string]$Reason = 'startup') {
    if (-not $cleanupEnabled) { return }
    $cleanupScript = Join-Path $WorkerDir 'cleanup-worker.ps1'
    if (Test-Path $cleanupScript) {
        Write-Host "[worker] Ejecutando cleanup ($Reason)..."
        & $cleanupScript `
            -WorkerRoot $WorkerDir `
            -LogRetentionDays (Get-EnvInt -Name 'KS_WORKER_LOG_RETENTION_DAYS' -Default 7) `
            -SpoolTempRetentionDays (Get-EnvInt -Name 'KS_WORKER_SPOOL_RETENTION_DAYS' -Default 14) `
            -MaxLogMB (Get-EnvInt -Name 'KS_WORKER_MAX_LOG_MB' -Default 200) `
            -KeepLogMB (Get-EnvInt -Name 'KS_WORKER_KEEP_LOG_MB' -Default 50)
    }
}

Invoke-WorkerCleanup -Reason 'startup'

# Instalar navegadores si no existen (primer arranque)
$ChromiumReady = $false
if (Test-Path $BrowsersPath) {
    $ChromiumReady = (Get-ChildItem -Path $BrowsersPath -Filter "headless_shell.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1) -ne $null
    if (-not $ChromiumReady) {
        $ChromiumReady = (Get-ChildItem -Path $BrowsersPath -Filter "chrome.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1) -ne $null
    }
}
if (-not $ChromiumReady) {
    Write-Host "Instalando navegadores (primera vez, puede tardar unos minutos)..." -ForegroundColor Yellow
    Push-Location $WorkerDir
    & $PythonExe -m playwright install chromium 2>&1 | ForEach-Object { Write-Host $_ }
    & $PythonExe -m patchright install chromium 2>&1 | ForEach-Object { Write-Host $_ }
    Pop-Location
    Write-Host "Navegadores instalados." -ForegroundColor Green
}

# Mutex global para evitar instancias duplicadas
$mutexName = 'Global\OpenProfitRemoteWorkerPortable'
$mutex = New-Object System.Threading.Mutex($false, $mutexName)
$hasLock = $false

try {
    $hasLock = $mutex.WaitOne(0)
    if (-not $hasLock) {
        Write-Host "[worker] Ya hay una instancia en ejecucion. No se inicia otra."
        exit 0
    }

    Set-Location $WorkerDir

    while ($true) {
        try {
            Push-Location $WorkerDir
            & $PythonExe -m app.remote_worker
            $exitCode = $LASTEXITCODE
        } catch {
            Write-Host "Error iniciando worker: $_" -ForegroundColor Red
            $exitCode = 1
        } finally {
            Pop-Location
        }

        if ($RunOnce) { break }

        if ($exitCode -eq 42) {
            Write-Host "[worker] Update solicitado por servidor. Reiniciando worker..." -ForegroundColor Yellow
            if ($cleanupOnUpdate) { Invoke-WorkerCleanup -Reason 'server-update' }
            Start-Sleep -Seconds 2
            continue
        }

        if ($exitCode -eq 0) { break }

        # OOM de Node.js/Playwright — reinicio inmediato sin espera larga
        if ($exitCode -eq 3 -or $exitCode -eq 134 -or $exitCode -eq 139) {
            Write-Host "[worker] OOM detectado (codigo $exitCode). Reiniciando en 3s..." -ForegroundColor Yellow
            Start-Sleep -Seconds 3
            continue
        }

        Write-Host "[worker] Proceso termino con codigo $exitCode. Reintento en 5s..." -ForegroundColor Yellow
        Start-Sleep -Seconds 5
    }
} finally {
    if ($hasLock) {
        try { $mutex.ReleaseMutex() } catch {}
    }
    $mutex.Dispose()
}
"""


def _hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _public_server_url() -> str:
    return os.getenv("KS_PUBLIC_URL", "https://open-profit.com/api").rstrip("/")


_REQUIREMENTS_PATH = Path(os.getenv("KS_WORKER_REQUIREMENTS", "/app/data/worker-portable/requirements.worker.txt"))
_PACKAGES_STATE_PATH = Path(os.getenv("KS_WORKER_PACKAGES_STATE", "/app/data/worker-portable/packages-state.json"))


def _parse_requirements(text: str) -> dict[str, str]:
    """Parsea un requirements.txt y devuelve {nombre_normalizado: línea_original}."""
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z0-9_.\-]+)", line)
        if m:
            name = m.group(1).lower().replace("-", "_")
            result[name] = line
    return result


_CLEANUP_PS1_CANDIDATES = [
    Path("/app/app/cleanup-worker.ps1"),
    Path("/app/../distributed-worker/cleanup-worker.ps1"),
    Path("/app/cleanup-worker.ps1"),
]

_ENV_WINDOWS_TEMPLATE = """\
# Worker Open Profit — configuracion generada automaticamente
# DEVICE_KEY y SERVER_URL se inyectan al descargar desde el panel
SERVER_URL=__PLACEHOLDER__
DEVICE_KEY=__PLACEHOLDER__

# Modo headless con Playwright (Chromium incluido en el ZIP)
KS_WORKER_BROWSER_MODE=playwright
KS_WORKER_HEADLESS=1
KS_WORKER_PORTABLE=1

# Rutas de navegadores (el PS1 las sobreescribe con rutas absolutas)
PLAYWRIGHT_BROWSERS_PATH=.\\browsers
PATCHRIGHT_BROWSERS_PATH=.\\browsers

# Sin tunel SSH por defecto (conexion directa)
KS_WORKER_REQUIRE_SSH_TUNNEL=0

# Discover manual (captura Chrome local si esta disponible)
KS_DISCOVER_MANUAL_CAPTURE=1
KS_DISCOVER_MANUAL_WAIT_SECONDS=3600

# Limpieza automatica de logs al arrancar
KS_WORKER_STARTUP_CLEANUP=1
KS_WORKER_LOG_RETENTION_DAYS=7
KS_WORKER_MAX_LOG_MB=200
KS_WORKER_KEEP_LOG_MB=50
"""


def _collect_worker_files(src_dir: Path, val_dir: Path) -> list[tuple[str, bytes]]:
    """Devuelve lista de (zip_path, bytes) con app/, validator/ y scripts PS1."""
    entries: list[tuple[str, bytes]] = []
    for fname in _WORKER_FILES:
        src_file = src_dir / fname
        if src_file.exists():
            entries.append((f"app/{fname}", src_file.read_bytes()))
    for candidate_val in (val_dir, Path("/app/../distributed-worker/validator").resolve(), Path("/app/validator")):
        if candidate_val.exists():
            for src_file in sorted(candidate_val.rglob("*.py")):
                rel = "validator/" + src_file.relative_to(candidate_val).as_posix()
                entries.append((rel, src_file.read_bytes()))
            break
    # Incluir cleanup-worker.ps1
    for candidate in _CLEANUP_PS1_CANDIDATES:
        p = candidate.resolve()
        if p.exists():
            entries.append(("cleanup-worker.ps1", p.read_bytes()))
            break
    return entries


# Dependencias transitivas que deben estar siempre en el ZIP aunque no estén en requirements.worker.txt
_IMPLICIT_DEPS = [
    "httpcore",   # requerido por httpx
    "h11",        # requerido por httpcore
    "sniffio",    # requerido por anyio/httpx
]


def _missing_implicit_deps(base_zip: Path) -> list[str]:
    """Devuelve los _IMPLICIT_DEPS que no están en site-packages/ del ZIP."""
    present: set[str] = set()
    with zipfile.ZipFile(base_zip, "r") as z:
        for item in z.infolist():
            if item.filename.startswith("site-packages/"):
                top = item.filename[len("site-packages/"):].split("/")[0]
                if top:
                    present.add(top.lower().replace("-", "_"))
    return [d for d in _IMPLICIT_DEPS if d.lower().replace("-", "_") not in present]


def _download_wheels(packages: list[str], dest_dir: Path) -> list[str]:
    """Descarga wheels win_amd64 para los paquetes indicados. Devuelve lista de errores."""
    errors: list[str] = []
    for pkg in packages:
        try:
            subprocess.run(
                [sys.executable, "-m", "pip", "download",
                 "--platform", "win_amd64",
                 "--python-version", "311",
                 "--only-binary=:all:",
                 "--no-deps",
                 "-d", str(dest_dir),
                 pkg],
                check=True, capture_output=True, timeout=120,
            )
        except subprocess.CalledProcessError as e:
            # Intentar sin --no-deps como fallback
            try:
                subprocess.run(
                    [sys.executable, "-m", "pip", "download",
                     "--platform", "win_amd64",
                     "--python-version", "311",
                     "--only-binary=:all:",
                     "-d", str(dest_dir),
                     pkg],
                    check=True, capture_output=True, timeout=120,
                )
            except Exception:
                errors.append(f"{pkg}: {e.stderr.decode(errors='replace')[-200:]}")
    return errors


def _extract_wheels_to(wheels_dir: Path, dest_dir: Path) -> None:
    """Extrae todos los .whl de wheels_dir en dest_dir."""
    for wheel in wheels_dir.glob("*.whl"):
        import zipfile as zf
        with zf.ZipFile(wheel) as wz:
            wz.extractall(dest_dir)


def _get_packages_in_zip(base_zip: Path) -> set[str]:
    """Devuelve el conjunto de carpetas de primer nivel dentro de site-packages/ en el ZIP."""
    pkgs: set[str] = set()
    with zipfile.ZipFile(base_zip, "r") as z:
        for item in z.infolist():
            if item.filename.startswith("site-packages/"):
                rest = item.filename[len("site-packages/"):]
                part = rest.split("/")[0]
                if part:
                    pkgs.add(part)
    return pkgs


def _inject_site_packages_into_zip(base_zip: Path, src_dir: Path, remove_names: list[str]) -> None:
    """Actualiza el ZIP base: elimina paquetes de remove_names e inyecta site-packages/ de src_dir."""
    tmp_path = base_zip.with_suffix(".tmp")
    remove_prefixes = tuple(f"site-packages/{n}" for n in remove_names)
    try:
        with zipfile.ZipFile(base_zip, "r") as zin, \
             zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zout:
            for item in zin.infolist():
                if remove_prefixes and any(
                    item.filename == p or item.filename.startswith(p + "/")
                    for p in remove_prefixes
                ):
                    continue
                zout.writestr(item, zin.read(item.filename))
            # Añadir nuevos paquetes
            for f in sorted(src_dir.rglob("*")):
                if not f.is_file():
                    continue
                zip_path = "site-packages/" + f.relative_to(src_dir).as_posix()
                info = zipfile.ZipInfo(zip_path)
                info.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(info, f.read_bytes())
        tmp_path.replace(base_zip)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


@router.post("/worker-portable/update-code")
async def update_worker_code(_: Any = Depends(require_admin)):
    """Publica código + paquetes actualizados. Los workers portables se auto-actualizan al arrancar."""
    if not _BASE_ZIP_PATH.exists():
        raise HTTPException(status_code=503, detail="ZIP base no existe todavía.")

    src_dir = _WORKER_APP_SRC.resolve()
    val_dir = _WORKER_VAL_DIR.resolve()
    if not src_dir.exists():
        raise HTTPException(status_code=503, detail=f"Directorio fuente no encontrado: {src_dir}")

    worker_entries = _collect_worker_files(src_dir, val_dir)

    # ── Leer requirements actuales y estado anterior ─────────────────────────
    # Buscar requirements.worker.txt: primero en data/ (copiado manualmente), luego junto a app/
    req_src = _REQUIREMENTS_PATH if _REQUIREMENTS_PATH.exists() else src_dir.parent / "requirements.worker.txt"

    current_reqs: dict[str, str] = {}
    if req_src.exists():
        current_reqs = _parse_requirements(req_src.read_text())

    prev_state: dict[str, str] = {}
    if _PACKAGES_STATE_PATH.exists():
        try:
            prev_state = json.loads(_PACKAGES_STATE_PATH.read_text())
        except Exception:
            pass

    # Diff: paquetes añadidos/actualizados y eliminados
    added = {k: v for k, v in current_reqs.items() if prev_state.get(k) != v}
    removed = [k for k in prev_state if k not in current_reqs]

    # Excluir paquetes que no tienen wheel para win_amd64
    _NO_WIN_WHEEL = {"undetected_chromedriver", "selenium", "selenium_stealth"}
    added = {k: v for k, v in added.items() if k not in _NO_WIN_WHEEL}

    # Añadir dependencias implícitas que falten en el ZIP base
    for dep in _missing_implicit_deps(_BASE_ZIP_PATH):
        if dep not in added:
            added[dep] = dep

    # ── Descargar wheels de paquetes añadidos/actualizados ───────────────────
    wheels_dir = _CODE_ZIP_PATH.parent / "wheels-tmp"
    extract_dir = _CODE_ZIP_PATH.parent / "pkgs-tmp"
    shutil.rmtree(wheels_dir, ignore_errors=True)
    shutil.rmtree(extract_dir, ignore_errors=True)
    wheels_dir.mkdir(parents=True, exist_ok=True)
    extract_dir.mkdir(parents=True, exist_ok=True)

    pkg_errors: list[str] = []
    if added:
        pkg_errors = _download_wheels(list(added.values()), wheels_dir)
        _extract_wheels_to(wheels_dir, extract_dir)

    # ── Actualizar ZIP base (código + paquetes) ──────────────────────────────
    tmp_path = _BASE_ZIP_PATH.with_suffix(".tmp")
    try:
        with zipfile.ZipFile(_BASE_ZIP_PATH, "r") as zin, \
             zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zout:

            # Prefijos a saltar: código antiguo + paquetes eliminados + paquetes actualizados
            skip_code = ("app/", "validator/", "run-worker-portable.ps1", "cleanup-worker.ps1", ".env.windows")
            remove_sp = tuple(
                f"site-packages/{n}"
                for n in list(removed) + [k for k in added]
                # borrar versiones viejas de los paquetes que se actualizan
            )
            for item in zin.infolist():
                if any(item.filename == p or item.filename.startswith(p) for p in skip_code):
                    continue
                if remove_sp and any(
                    item.filename == p or item.filename.startswith(p + "/") or item.filename.startswith(p + "-")
                    for p in remove_sp
                ):
                    continue
                zout.writestr(item, zin.read(item.filename))

            # Escribir PS1, .env.windows y código actualizado
            ps1_info = zipfile.ZipInfo("run-worker-portable.ps1")
            ps1_info.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(ps1_info, _PS1_TEMPLATE.encode("utf-8"))
            env_info = zipfile.ZipInfo(".env.windows")
            env_info.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(env_info, _ENV_WINDOWS_TEMPLATE.encode("utf-8"))
            for zip_path, data in worker_entries:
                info = zipfile.ZipInfo(zip_path)
                info.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(info, data)

            # Escribir nuevos paquetes en site-packages/
            for f in sorted(extract_dir.rglob("*")):
                if not f.is_file():
                    continue
                zip_path = "site-packages/" + f.relative_to(extract_dir).as_posix()
                info = zipfile.ZipInfo(zip_path)
                info.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(info, f.read_bytes())

        tmp_path.replace(_BASE_ZIP_PATH)
    except Exception as e:
        tmp_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Error actualizando ZIP base: {e}")

    # ── Generar ZIP de código+paquetes para auto-update ──────────────────────
    code_buf = io.BytesIO()
    try:
        with zipfile.ZipFile(code_buf, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zcode:
            for zip_path, data in worker_entries:
                info = zipfile.ZipInfo(zip_path)
                info.compress_type = zipfile.ZIP_DEFLATED
                zcode.writestr(info, data)

            # Incluir paquetes nuevos en site-packages/
            for f in sorted(extract_dir.rglob("*")):
                if not f.is_file():
                    continue
                zip_path = "site-packages/" + f.relative_to(extract_dir).as_posix()
                info = zipfile.ZipInfo(zip_path)
                info.compress_type = zipfile.ZIP_DEFLATED
                zcode.writestr(info, f.read_bytes())

            # Incluir packages-remove.txt con paquetes a desinstalar
            if removed:
                remove_info = zipfile.ZipInfo("packages-remove.txt")
                remove_info.compress_type = zipfile.ZIP_DEFLATED
                # Incluir todas las variantes del nombre de cada paquete eliminado
                lines = []
                for name in removed:
                    lines.append(name)
                    lines.append(name.replace("_", "-"))
                    lines.append(name + "-")  # captura dist-info: httpx-0.28.1.dist-info
                zcode.writestr(remove_info, "\n".join(lines).encode("utf-8"))

            # Incluir PS1 actualizado — se sobreescribe en disco, toma efecto al próximo INICIAR.bat
            ps1_info = zipfile.ZipInfo("run-worker-portable.ps1")
            ps1_info.compress_type = zipfile.ZIP_DEFLATED
            zcode.writestr(ps1_info, _PS1_TEMPLATE.encode("utf-8"))

            # Incluir .env.windows actualizado (el worker lo sobreescribe preservando DEVICE_KEY/SERVER_URL)
            env_info = zipfile.ZipInfo(".env.windows")
            env_info.compress_type = zipfile.ZIP_DEFLATED
            zcode.writestr(env_info, _ENV_WINDOWS_TEMPLATE.encode("utf-8"))

            # Incluir requirements.worker.txt actualizado
            if req_src.exists():
                req_info = zipfile.ZipInfo("requirements.worker.txt")
                req_info.compress_type = zipfile.ZIP_DEFLATED
                zcode.writestr(req_info, req_src.read_bytes())

        _CODE_ZIP_PATH.parent.mkdir(parents=True, exist_ok=True)
        _CODE_ZIP_PATH.write_bytes(code_buf.getvalue())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error generando ZIP de código: {e}")

    # ── Guardar estado actual de paquetes ────────────────────────────────────
    _PACKAGES_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    _PACKAGES_STATE_PATH.write_text(json.dumps(current_reqs, ensure_ascii=False, indent=2))

    # Limpiar temporales
    shutil.rmtree(wheels_dir, ignore_errors=True)
    shutil.rmtree(extract_dir, ignore_errors=True)

    # ── Calcular revisión y publicar ─────────────────────────────────────────
    # Recargamos el módulo desde disco para que cambios en worker_runtime_manifest.py
    # (p.ej. nuevas dependencias) se reflejen sin reiniciar el servidor.
    import importlib
    import app.worker_runtime_manifest as _wrm_mod
    importlib.reload(_wrm_mod)
    new_revision = _wrm_mod.compute_worker_runtime_revision(src_dir / "worker_runtime_manifest.py")
    update_url = f"{_public_server_url()}/worker-portable/code-zip"
    save_worker_update_settings(published_version=new_revision, update_url=update_url)

    stat = _BASE_ZIP_PATH.stat()
    code_stat = _CODE_ZIP_PATH.stat()
    return {
        "ok": True,
        "base_zip_mb": round(stat.st_size / 1024 / 1024, 1),
        "code_zip_kb": round(code_stat.st_size / 1024, 1),
        "revision": new_revision,
        "update_url": update_url,
        "packages_added": list(added.keys()),
        "packages_removed": removed,
        "packages_errors": pkg_errors,
        "updated_at": datetime.now(tz=timezone.utc).isoformat(),
    }


@router.get("/worker-portable/code-zip")
async def download_code_zip(request: Request, session: AsyncSession = Depends(get_async_session)):
    """Sirve el ZIP ligero de actualización de código a los workers portables.
    Autenticado con Bearer token = DEVICE_KEY del worker."""
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")

    provided_key = auth[len("Bearer "):].strip()
    if not provided_key:
        raise HTTPException(status_code=401, detail="Unauthorized")

    key_hash = _hash_key(provided_key)
    res = await session.execute(select(WorkerDevice).where(WorkerDevice.access_key_hash == key_hash))
    device = res.scalar_one_or_none()
    if device is None:
        raise HTTPException(status_code=401, detail="Unauthorized")

    if not _CODE_ZIP_PATH.exists():
        raise HTTPException(status_code=404, detail="No hay ZIP de código disponible. Ejecuta 'Actualizar código' en el panel.")

    return StreamingResponse(
        io.BytesIO(_CODE_ZIP_PATH.read_bytes()),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="worker-code-update.zip"'},
    )


@router.get("/worker-portable/status")
async def portable_status(_: Any = Depends(require_admin)):
    if not _BASE_ZIP_PATH.exists():
        return {
            "ready": False,
            "message": "ZIP base no generado. Ejecuta scripts/build_worker_win_portable.sh en el servidor.",
        }
    stat = _BASE_ZIP_PATH.stat()
    return {
        "ready": True,
        "size_mb": round(stat.st_size / 1024 / 1024, 1),
        "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
        "path": str(_BASE_ZIP_PATH),
    }


@router.post("/worker-portable/regen/{device_id}")
async def regen_device_key(
    device_id: str,
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    res = await session.execute(select(WorkerDevice).where(WorkerDevice.id == device_id))
    device = res.scalar_one_or_none()
    if device is None:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado")

    new_key = secrets.token_urlsafe(32)
    device.access_key_hash = _hash_key(new_key)
    device.access_key_plain_temp = new_key
    device.access_key_plain_temp_expires = None  # sin expiración
    await session.commit()

    return {"access_key": new_key}


@router.get("/worker-portable/download/{device_id}")
async def download_portable(
    device_id: str,
    _: Any = Depends(require_admin),
    session: AsyncSession = Depends(get_async_session),
):
    if not _BASE_ZIP_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail="ZIP base no generado. Ejecuta scripts/build_worker_win_portable.sh en el servidor.",
        )

    res = await session.execute(select(WorkerDevice).where(WorkerDevice.id == device_id))
    device = res.scalar_one_or_none()
    if device is None:
        raise HTTPException(status_code=404, detail="Dispositivo no encontrado")

    now = datetime.utcnow()
    expires = device.access_key_plain_temp_expires

    key_expired = expires is not None and now > expires
    if not device.access_key_plain_temp or key_expired:
        raise HTTPException(
            status_code=409,
            detail="La clave temporal ha expirado o no existe. Usa 'Regenerar clave' para obtener una nueva.",
        )

    access_key = device.access_key_plain_temp
    server_url = _public_server_url()
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in device.name)

    zip_bytes = _inject_key_into_zip(_BASE_ZIP_PATH, access_key, server_url)

    # Activar modo normal + perfil ligero al descargar el portable
    device.mode = "normal"
    if device.automation_profile in ("off", "manual", "apagado"):
        device.automation_profile = "ligero"
    # Borra la clave temporal tras servir
    device.access_key_plain_temp = None
    device.access_key_plain_temp_expires = None
    await session.commit()

    filename = f"worker-{safe_name}-portable.zip"
    return StreamingResponse(
        io.BytesIO(zip_bytes),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _inject_key_into_zip(base_zip_path: Path, access_key: str, server_url: str) -> bytes:
    """Abre el ZIP base, inyecta la clave en .env.windows y devuelve el ZIP modificado como bytes."""
    out_buf = io.BytesIO()

    with zipfile.ZipFile(base_zip_path, "r") as zin:
        with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == ".env.windows":
                    content = data.decode("utf-8")
                    content = content.replace("DEVICE_KEY=__PLACEHOLDER__", f"DEVICE_KEY={access_key}")
                    content = content.replace("SERVER_URL=__PLACEHOLDER__", f"SERVER_URL={server_url}")
                    # El token de update es la misma DEVICE_KEY — el endpoint /worker-portable/code-zip lo valida
                    if "KS_WORKER_UPDATE_TOKEN" not in content:
                        content += f"\nKS_WORKER_UPDATE_TOKEN={access_key}\n"
                    data = content.encode("utf-8")
                    # Crear nuevo ZipInfo con los metadatos correctos para el archivo modificado
                    new_info = zipfile.ZipInfo(item.filename, date_time=item.date_time)
                    new_info.compress_type = zipfile.ZIP_DEFLATED
                    new_info.external_attr = item.external_attr
                    zout.writestr(new_info, data)
                else:
                    # Copiar el entry original sin recomprimir
                    zout.writestr(item, data)

    return out_buf.getvalue()
