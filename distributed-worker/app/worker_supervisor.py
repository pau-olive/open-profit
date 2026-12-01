"""
Supervisor que lanza y vigila subprocesos remote_worker con KS_PROVIDER_FILTER.

Lee /worker/config para saber cuántos scrapers y /links/proveedores para los dominios.
Reparte los scrapers entre proveedores. Cada 30s reconcilia el estado.
"""
from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
from dataclasses import dataclass, field

import httpx

_SERVER_URL = (os.getenv("SERVER_URL") or os.getenv("KS_SERVER_URL") or "").rstrip("/")
_DEVICE_KEY = (os.getenv("DEVICE_KEY") or os.getenv("KS_DEVICE_KEY") or "").strip()
_RECONCILE_INTERVAL = max(10, int(os.getenv("KS_SUPERVISOR_INTERVAL", "30")))
_MIN_PER_PROVIDER = max(1, int(os.getenv("KS_SUPERVISOR_MIN_PER_PROVIDER", "1")))

_STOP = False


def _mark_stop(*_: object) -> None:
    global _STOP
    _STOP = True


for _s in ("SIGTERM", "SIGINT", "SIGBREAK"):
    _sig = getattr(signal, _s, None)
    if _sig:
        try:
            signal.signal(_sig, _mark_stop)
        except Exception:
            pass


@dataclass
class _WorkerProc:
    provider: str  # "" = sin filtro (amazon o genérico)
    kind: str      # "normal" | "amazon"
    proc: subprocess.Popen = field(repr=False)

    def alive(self) -> bool:
        return self.proc.poll() is None

    def kill(self) -> None:
        try:
            self.proc.terminate()
        except Exception:
            pass


def _cleanup_stale_locks() -> None:
    """Elimina lock files de workers de sesiones anteriores al arrancar."""
    import pathlib
    import tempfile
    tmpdir = pathlib.Path(tempfile.gettempdir())
    for lock in tmpdir.glob("rw_*.lock"):
        try:
            lock.unlink()
        except Exception:
            pass


# slot counter por (provider, kind) — garantiza lock file estable y predecible
_slot_counters: dict[tuple[str, str], int] = {}


def _next_slot(provider: str, kind: str) -> int:
    key = (provider, kind)
    _slot_counters[key] = _slot_counters.get(key, 0) + 1
    return _slot_counters[key]


def _build_env(provider: str, kind: str, slot: int) -> dict[str, str]:
    import pathlib
    import tempfile
    env = os.environ.copy()
    if provider:
        env["KS_PROVIDER_FILTER"] = provider
    else:
        env.pop("KS_PROVIDER_FILTER", None)
    safe_prov = (provider or "all").replace(".", "_").replace("/", "_")
    lock_name = f"rw_{kind}_{safe_prov}_{slot}.lock"
    env["KS_WORKER_LOCK_FILE"] = str(pathlib.Path(tempfile.gettempdir()) / lock_name)
    if kind == "amazon":
        env["KS_WORKER_FORCE_MODE"] = "amazon"
    else:
        env.pop("KS_WORKER_FORCE_MODE", None)
    return env


def _launch(provider: str, kind: str) -> _WorkerProc:
    slot = _next_slot(provider, kind)
    env = _build_env(provider, kind, slot)
    label = f"[{kind}:{provider or 'all'}]"
    print(f"[supervisor] lanzando worker {label} slot={slot}", flush=True)
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.remote_worker"],
        env=env,
    )
    return _WorkerProc(provider=provider, kind=kind, proc=proc)


async def _fetch_config(client: httpx.AsyncClient) -> dict:
    r = await client.get("/worker/config")
    r.raise_for_status()
    return (r.json() or {}).get("device") or {}


async def _fetch_providers(client: httpx.AsyncClient, cfg: dict) -> list[str]:
    """Obtiene la lista de proveedores según el modo de orden configurado en el device.

    - url_order_mode=demand  → usa demand_providers ya calculados por el servidor (con filtro de región)
    - url_order_mode=manual  → consulta /links/proveedores sin ordenación por demanda
    """
    url_order_mode = str(cfg.get("url_order_mode") or "manual").lower()
    device_region = (cfg.get("region") or "").strip().lower() or None

    # Modo demand: el servidor ya calculó y ordenó los proveedores por demanda+región
    if url_order_mode == "demand":
        demand_providers = cfg.get("demand_providers") or []
        if demand_providers:
            print(
                f"[supervisor] modo=demand region={device_region or 'todas'} "
                f"→ {len(demand_providers)} proveedores ordenados por demanda: {demand_providers[:5]}",
                flush=True,
            )
            return [str(p).strip().lower() for p in demand_providers if p]

    # Modo manual o fallback: consultar /links/proveedores
    try:
        params: dict = {}
        if device_region:
            params["region"] = device_region
        r = await client.get("/links/proveedores", params=params)
        r.raise_for_status()
        items = (r.json() or {}).get("proveedores") or []
        providers = [str(p["dominio"]).strip().lower() for p in items if p.get("dominio")]
        print(
            f"[supervisor] modo=manual region={device_region or 'todas'} "
            f"→ {len(providers)} proveedores",
            flush=True,
        )
        return providers
    except Exception as exc:
        print(f"[supervisor] no se pudieron obtener proveedores: {exc}", flush=True)
        return []


def _desired_workers(cfg: dict, providers: list[str]) -> list[tuple[str, str]]:
    """Devuelve lista de (provider, kind) que deberían estar corriendo."""
    mode = str(cfg.get("mode") or "off").lower()
    enabled = bool(cfg.get("enabled", True))

    if not enabled or mode == "off":
        return []

    wanted: list[tuple[str, str]] = []

    if mode in {"normal", "both"}:
        n_normal = max(0, int(cfg.get("normal_concurrency") or 1))
        if providers and n_normal > 0:
            # Distribuir exactamente n_normal workers entre proveedores (round-robin)
            for i in range(n_normal):
                wanted.append((providers[i % len(providers)], "normal"))
        elif n_normal > 0:
            for _ in range(n_normal):
                wanted.append(("", "normal"))

    if mode in {"amazon", "both"}:
        n_amazon = max(0, int(cfg.get("amazon_processes") or 1))
        if providers and n_amazon > 0:
            # Distribuir exactamente n_amazon workers entre proveedores (round-robin)
            for i in range(n_amazon):
                wanted.append((providers[i % len(providers)], "amazon"))
        elif n_amazon > 0:
            for _ in range(n_amazon):
                wanted.append(("", "amazon"))

    return wanted


def _reconcile(running: list[_WorkerProc], wanted: list[tuple[str, str]]) -> list[_WorkerProc]:
    """Ajusta la lista de procesos para que coincida con wanted. Devuelve la nueva lista."""

    # limpiar muertos
    alive = [w for w in running if w.alive()]
    dead = len(running) - len(alive)
    if dead:
        print(f"[supervisor] {dead} worker(s) murieron, se reemplazarán", flush=True)

    # contar activos por (provider, kind)
    from collections import Counter
    active: Counter[tuple[str, str]] = Counter((w.provider, w.kind) for w in alive)
    needed: Counter[tuple[str, str]] = Counter(wanted)

    result = list(alive)

    # matar sobrantes
    for key, excess in (active - needed).items():
        killed = 0
        for w in reversed(result):
            if killed >= excess:
                break
            if (w.provider, w.kind) == key:
                w.kill()
                result.remove(w)
                killed += 1
        if killed:
            print(f"[supervisor] detenidos {killed} workers {key}", flush=True)

    # lanzar faltantes
    for key, missing in (needed - active).items():
        for _ in range(missing):
            result.append(_launch(key[0], key[1]))

    return result


async def _supervisor_loop() -> None:
    headers = {"X-Worker-Key": _DEVICE_KEY} if _DEVICE_KEY else {}
    running: list[_WorkerProc] = []

    async with httpx.AsyncClient(base_url=_SERVER_URL, headers=headers, timeout=30) as client:
        while not _STOP:
            try:
                cfg = await _fetch_config(client)
                providers = await _fetch_providers(client, cfg)
                wanted = _desired_workers(cfg, providers)

                mode = cfg.get("mode", "off")
                url_order_mode = cfg.get("url_order_mode", "manual")
                region = cfg.get("region") or "todas"
                print(
                    f"[supervisor] config → mode={mode} order={url_order_mode} region={region} "
                    f"normal={cfg.get('normal_concurrency')} amazon={cfg.get('amazon_processes')} "
                    f"proveedores={providers[:5]} → {len(wanted)} workers deseados",
                    flush=True,
                )

                running = _reconcile(running, wanted)

            except Exception as exc:
                print(f"[supervisor] error en reconciliación: {exc}", flush=True)

            # esperar intervalo, saliendo si llega señal de stop
            for _ in range(_RECONCILE_INTERVAL):
                if _STOP:
                    break
                await asyncio.sleep(1)

    # apagado: matar todos
    print("[supervisor] apagando todos los workers...", flush=True)
    for w in running:
        w.kill()
    # esperar hasta 10s a que terminen
    for _ in range(10):
        if not any(w.alive() for w in running):
            break
        await asyncio.sleep(1)
    print("[supervisor] apagado completo.", flush=True)


if __name__ == "__main__":
    if not _SERVER_URL:
        print("[supervisor] ERROR: SERVER_URL no definido", file=sys.stderr)
        sys.exit(1)
    _cleanup_stale_locks()
    asyncio.run(_supervisor_loop())
