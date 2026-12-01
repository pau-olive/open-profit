import csv
import asyncio
import os
import sys
import socket
import uuid
import signal

from app.scrape_script import ejecutar_scraping
from app.incidencias_manager import registrar_incidencia_url_eliminada
from app.links_manager import eliminar_url_por_valor
from app.local_job_control import stop_requested_from_env
from app.scraping_state import (
    init_scraper_urls_progress,
    obtener_urls_scrapeadas,
    claim_url,
    marcar_url_en_proceso,
    release_url,
    registrar_estado_scraping,
    registrar_progreso_url,
)

try:
    from app.ks_logs import ks_log  # type: ignore
except Exception:
    ks_log = None

_DEFAULT_CSV_PATH = os.path.join(os.path.dirname(__file__), "urls", "urls.csv")
CSV_PATH = os.getenv("KS_URLS_CSV_PATH", _DEFAULT_CSV_PATH)
# Si se define, solo se procesan URLs que contengan este fragmento de dominio
_PROVIDER_FILTER = (os.getenv("KS_PROVIDER_FILTER") or "").strip().lower()

# ID estable por proceso para locks distribuidos
SCRAPER_ID = os.getenv("KS_WORKER_ID") or f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
STOP_REQUESTED = False


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "y", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except Exception:
        return default


async def _sleep_interruptible(total_seconds: int) -> None:
    remaining = max(0, int(total_seconds or 0))
    while remaining > 0:
        if _should_stop():
            return
        await asyncio.sleep(1)
        remaining -= 1


def _mark_stop_requested(*_: object) -> None:
    global STOP_REQUESTED
    STOP_REQUESTED = True


def _should_stop() -> bool:
    return STOP_REQUESTED or stop_requested_from_env()


for _sig_name in ("SIGTERM", "SIGINT", "SIGBREAK"):
    _sig = getattr(signal, _sig_name, None)
    if _sig is None:
        continue
    try:
        signal.signal(_sig, _mark_stop_requested)
    except Exception:
        pass


def _filtrar_proveedores_lista(urls, extra=None):
    from urllib.parse import urlparse
    try:
        from app.links_manager import cargar_planes
        doms = {str(k).lower() for k in cargar_planes().keys()}
    except Exception:
        return urls
    doms |= {str(d).lower() for d in (extra or ())}
    if not doms:
        return urls
    out = []
    for u in urls:
        host = urlparse(u).netloc.lower().removeprefix("www.")
        if host in doms or any(host.endswith("." + d) for d in doms):
            out.append(u)
    return out


async def _dominios_con_script():
    """Dominios con script propio en domain_configs (~520 tiendas). 8/11/2026."""
    try:
        from sqlalchemy import select, func
        from app.database import AsyncSessionLocal
        from app.models import DomainConfig
        async with AsyncSessionLocal() as ses:
            res = await ses.execute(select(DomainConfig.domain).where(func.length(DomainConfig.scrape_script) > 20))
            return {str(d).lower() for d in res.scalars().all()}
    except Exception:
        return set()


def _intercalar_por_dominio(urls):
    """Reparte las URLs en round-robin por dominio (orden de dominios aleatorio por
    proceso) para que todos los proveedores avancen a la vez y varios scrapers no
    choquen con las mismas URLs. 8/11/2026."""
    import random
    from collections import OrderedDict
    from urllib.parse import urlparse

    grupos = OrderedDict()
    for u in urls:
        if not u or not str(u).lower().startswith(("http://", "https://")):
            continue
        dom = urlparse(u).netloc.lower().removeprefix("www.")
        grupos.setdefault(dom, []).append(u)
    listas = list(grupos.values())
    random.shuffle(listas)
    out = []
    i = 0
    while listas:
        nuevas = []
        for lst in listas:
            if i < len(lst):
                out.append(lst[i])
                nuevas.append(lst)
        listas = nuevas
        i += 1
    return out


async def procesar_urls(scraper_id, urls):
    for url in urls:
        if _should_stop():
            print(f"[{scraper_id}] Parada diferida solicitada; no se cogerán más URLs.")
            break
        print(f"\n[{scraper_id}] Scrapeando: {url}")
        try:
            # Lock distribuido: evita que dos workers procesen la misma URL.
            locked = await claim_url(url=url, scraper_id=SCRAPER_ID)
            if not locked:
                print(f"[{scraper_id}] ⏭️ URL ya reclamada por otro worker: {url}")
                continue

            await marcar_url_en_proceso(url=url)
            resultado = await ejecutar_scraping(url, instrucciones="extrae todos los productos visibles")

            productos = []
            error_msg = None
            fuente = None
            if isinstance(resultado, dict):
                productos = resultado.get("productos") or []
                error_msg = resultado.get("error")
                fuente = resultado.get("fuente")

            if ks_log is not None:
                ks_log(
                    "scraper_script",
                    "URL scrapeada",
                    level="WARNING" if error_msg else "INFO",
                    scraper_id=str(scraper_id),
                    url=url,
                    productos_encontrados=int(len(productos)),
                    fuente=fuente,
                    error=str(error_msg) if error_msg else None,
                )

            # Auto-limpieza: si hay error y no se pudo extraer ningún producto, eliminar URL y registrar incidencia.
            if error_msg and len(productos) == 0:
                try:
                    removed_info = eliminar_url_por_valor(url) if _env_flag("KS_AUTO_DELETE_FAILED_URLS", default=False) else {"removed": 0, "removed_urls": [], "total_urls": None, "url": url}
                except Exception as del_e:
                    removed_info = {"removed": 0, "removed_urls": [], "total_urls": None, "url": None}
                    error_msg = f"{error_msg} | (además, fallo al eliminar del CSV: {del_e})"

                await registrar_estado_scraping(url, estado="fallido", error=str(error_msg))
                await registrar_progreso_url(url=url, estado="fallido")

                await registrar_incidencia_url_eliminada(
                    url=url,
                    motivo=str(error_msg),
                    removed=int(removed_info.get("removed") or 0),
                    removed_urls=removed_info.get("removed_urls") or [],
                    scraper_id=str(scraper_id),
                    fuente=fuente,
                    productos=0,
                )

                if ks_log is not None:
                    ks_log(
                        "scraper_script",
                        "URL eliminada por incidencia (sin productos)",
                        level="ERROR",
                        scraper_id=str(scraper_id),
                        url=url,
                        productos_encontrados=0,
                        fuente=fuente,
                        motivo=str(error_msg),
                        removed=int(removed_info.get("removed") or 0),
                    )

                print(f"[{scraper_id}] URL eliminada por incidencia: {url} | motivo: {error_msg}")
                continue

            await registrar_estado_scraping(url, estado="completado")
            await registrar_progreso_url(url=url, estado="completado")
        except Exception as e:
            print(f"[{scraper_id}] Error en {url}: {e}")
            await registrar_estado_scraping(url, estado="fallido", error=str(e))
            await registrar_progreso_url(url=url, estado="fallido")

            # En excepciones no hay productos => también elimina y registra
            try:
                removed_info = eliminar_url_por_valor(url) if _env_flag("KS_AUTO_DELETE_FAILED_URLS", default=False) else {"removed": 0, "removed_urls": [], "total_urls": None, "url": url}
            except Exception as del_e:
                removed_info = {"removed": 0, "removed_urls": [], "total_urls": None, "url": None}
                e = Exception(f"{e} | (además, fallo al eliminar del CSV: {del_e})")

            await registrar_incidencia_url_eliminada(
                url=url,
                motivo=str(e),
                removed=int(removed_info.get("removed") or 0),
                removed_urls=removed_info.get("removed_urls") or [],
                scraper_id=str(scraper_id),
                productos=0,
            )

            if ks_log is not None:
                ks_log(
                    "scraper_script",
                    "Error scrapeando URL",
                    level="ERROR",
                    scraper_id=str(scraper_id),
                    url=url,
                    productos_encontrados=0,
                    motivo=str(e),
                    removed=int(removed_info.get("removed") or 0),
                )

        finally:
            # Siempre liberar el lock si lo teníamos
            try:
                await release_url(url=url, scraper_id=SCRAPER_ID)
            except Exception:
                pass
        if _should_stop():
            print(f"[{scraper_id}] URL actual finalizada; deteniendo scraper de forma elegante.")
            break


async def main(num_scrapers: int = 1):
    persistent_mode = _env_flag("KS_PERSISTENT_WORKER", default=False)
    idle_sleep_seconds = max(5, _env_int("KS_PERSISTENT_IDLE_SLEEP_SECONDS", 15))
    loop_sleep_seconds = max(0, _env_int("KS_PERSISTENT_LOOP_SLEEP_SECONDS", 0))
    reset_enabled = _env_flag("KS_RESET_WHEN_EMPTY", default=True)

    while not _should_stop():
        with open(CSV_PATH, newline='', encoding='utf-8') as csvfile:
            reader = csv.reader(csvfile)
            todas_las_urls = [row[0] for row in reader if row]

        if _PROVIDER_FILTER:
            todas_las_urls = [u for u in todas_las_urls if _PROVIDER_FILTER in u.lower()]
        elif _env_flag("KS_ONLY_LIST_PROVIDERS", default=True):
            # 8/11/2026: solo los proveedores de la lista del panel, no los cientos de
            # dominios de muestra que deja el descubridor en el CSV.
            # Lista del panel + todas las tiendas con script propio (domain_configs).
            todas_las_urls = _filtrar_proveedores_lista(todas_las_urls, extra=await _dominios_con_script())

        urls_scrapeadas = await obtener_urls_scrapeadas()
        urls_pendientes = [url for url in todas_las_urls if url not in urls_scrapeadas]

        if not _PROVIDER_FILTER and _env_flag("KS_URL_INTERLEAVE", default=True):
            urls_pendientes = _intercalar_por_dominio(urls_pendientes)

        reset_vuelta = False
        if not urls_pendientes:
            if reset_enabled:
                print("[] Reiniciando lista completa...")
                urls_pendientes = todas_las_urls
                if not _PROVIDER_FILTER and _env_flag("KS_URL_INTERLEAVE", default=True):
                    urls_pendientes = _intercalar_por_dominio(urls_pendientes)
                reset_vuelta = True
            elif persistent_mode:
                print(f"[⏳] Worker persistente sin URLs pendientes; reintentando en {idle_sleep_seconds}s...")
                await _sleep_interruptible(idle_sleep_seconds)
                continue
            else:
                print("[] No hay URLs pendientes (reset deshabilitado). Saliendo.")
                return

        total_urls = len(todas_las_urls)
        processed_estimate = 0 if reset_vuelta else max(0, total_urls - len(urls_pendientes))
        await init_scraper_urls_progress(
            total_urls=total_urls,
            processed_estimate=processed_estimate,
            reset=reset_vuelta,
        )

        print(f"[] Ejecutando {num_scrapers} scrapers...")
        grupos = [[] for _ in range(num_scrapers)]
        for i, url in enumerate(urls_pendientes):
            grupos[i % num_scrapers].append(url)

        tareas = []
        for i, grupo in enumerate(grupos):
            tareas.append(procesar_urls(f"SCRAPER-{i+1}", grupo))

        await asyncio.gather(*tareas)
        print("\nScraping completado por todos los scrapers.")

        if not persistent_mode or _should_stop():
            return

        if loop_sleep_seconds > 0:
            print(f"[] Worker persistente descansando {loop_sleep_seconds}s antes del siguiente ciclo...")
            await _sleep_interruptible(loop_sleep_seconds)


if __name__ == "__main__":
    num = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    asyncio.run(main(num_scrapers=num))
