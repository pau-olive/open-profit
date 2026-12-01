from __future__ import annotations

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.exc import IntegrityError
from sqlalchemy import insert, delete

from app.database import AsyncSessionLocal, async_session_maker
from app.models import EstadoScraping, ScraperUrlsProgress, UrlEnProceso


async def _ensure_schema_created():
    """Crea tablas faltantes si el worker corre fuera del ciclo de startup de FastAPI.

    Esto es importante para procesos lanzados por el job manager (run_scraper_batch)
    donde `Base.metadata.create_all()` no se ejecuta automáticamente.
    """

    from app.database import Base, engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def registrar_estado_scraping(
    url: str,
    estado: str,
    error: str | None = None,
    *,
    fecha: datetime | None = None,
):
    """Registra estado por URL.

    La tabla tiene `url` como unique, así que hacemos upsert (update si ya existe).
    Esto evita errores cuando se reinicia la lista completa (vueltas).
    """

    async with AsyncSessionLocal() as session:
        try:
            existing = (
                await session.execute(select(EstadoScraping).where(EstadoScraping.url == url))
            ).scalar_one_or_none()

            ts = fecha or datetime.utcnow()

            if existing is None:
                session.add(
                    EstadoScraping(
                        url=url,
                        estado=estado,
                        error=error,
                        fecha=ts,
                    )
                )
            else:
                existing.estado = estado
                existing.error = error
                existing.fecha = ts

            await session.commit()
            print(f"[ESTADO] Guardado estado '{estado}' para {url}")
        except SQLAlchemyError as e:
            print(f"[ERROR] No se pudo registrar el estado de scraping: {e}")


async def obtener_urls_scrapeadas():
    async with async_session_maker() as session:
        result = await session.execute(
            select(EstadoScraping.url).where(EstadoScraping.estado.in_(["completado", "fallido"]))
        )
        return result.scalars().all()


async def init_scraper_urls_progress(
    *,
    total_urls: int,
    processed_estimate: int = 0,
    reset: bool = False,
    key: str = "general",
):
    """Inicializa o resetea el progreso agregado.

    - `processed_estimate`: útil si el scraper se reanuda y ya hay URLs completadas.
    - `reset=True`: se considera una "nueva vuelta".
    """

    async def _run_once(*, allow_retry: bool):
        now = datetime.utcnow()
        async with AsyncSessionLocal() as session:
            row = (
                await session.execute(select(ScraperUrlsProgress).where(ScraperUrlsProgress.key == key))
            ).scalar_one_or_none()

            if row is None:
                row = ScraperUrlsProgress(
                    key=key,
                    total_urls=max(0, int(total_urls or 0)),
                    processed_urls=max(0, int(processed_estimate or 0)),
                    ok_urls=0,
                    fail_urls=0,
                    vuelta_actual=1,
                    started_at=now,
                    updated_at=now,
                )
                session.add(row)
            else:
                if reset:
                    row.vuelta_actual = int(row.vuelta_actual or 0) + 1
                    row.processed_urls = 0
                    row.ok_urls = 0
                    row.fail_urls = 0
                    row.last_url = None
                    row.last_estado = None
                    row.started_at = now
                else:
                    # Evita ir hacia atrás si el estimate es menor.
                    row.processed_urls = max(int(row.processed_urls or 0), int(processed_estimate or 0))

                row.total_urls = max(0, int(total_urls or 0))
                if int(row.vuelta_actual or 0) <= 0:
                    row.vuelta_actual = 1

                row.updated_at = now

            await session.commit()

    try:
        await _run_once(allow_retry=True)
    except Exception:
        # Si falta la tabla (p.ej. nueva feature), crear esquema y reintentar.
        await _ensure_schema_created()
        await _run_once(allow_retry=False)


async def registrar_progreso_url(
    *,
    url: str,
    estado: str,
    key: str = "general",
):
    """Incrementa contadores y guarda última URL procesada."""

    async def _run_once(*, allow_retry: bool):
        now = datetime.utcnow()
        async with AsyncSessionLocal() as session:
            values = {
                "processed_urls": ScraperUrlsProgress.processed_urls + 1,
                "last_url": url,
                "last_estado": estado,
                "updated_at": now,
            }
            if estado == "completado":
                values["ok_urls"] = ScraperUrlsProgress.ok_urls + 1
            elif estado == "fallido":
                values["fail_urls"] = ScraperUrlsProgress.fail_urls + 1

            result = await session.execute(
                update(ScraperUrlsProgress)
                .where(ScraperUrlsProgress.key == key)
                .values(**values)
            )

            # Si no existe la fila aún, crearla y reintentar el update.
            if (result.rowcount or 0) == 0:
                session.add(
                    ScraperUrlsProgress(
                        key=key,
                        total_urls=0,
                        processed_urls=0,
                        ok_urls=0,
                        fail_urls=0,
                        vuelta_actual=1,
                        started_at=now,
                        updated_at=now,
                    )
                )
                await session.flush()
                await session.execute(
                    update(ScraperUrlsProgress)
                    .where(ScraperUrlsProgress.key == key)
                    .values(**values)
                )

            await session.commit()

    try:
        await _run_once(allow_retry=True)
    except Exception:
        await _ensure_schema_created()
        await _run_once(allow_retry=False)


async def marcar_url_en_proceso(*, url: str, key: str = "general"):
    """Actualiza la última URL y marca estado 'procesando' (sin incrementar contadores)."""

    async def _run_once(*, allow_retry: bool):
        now = datetime.utcnow()
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                update(ScraperUrlsProgress)
                .where(ScraperUrlsProgress.key == key)
                .values(last_url=url, last_estado="procesando", updated_at=now)
            )
            if (result.rowcount or 0) == 0:
                session.add(
                    ScraperUrlsProgress(
                        key=key,
                        total_urls=0,
                        processed_urls=0,
                        ok_urls=0,
                        fail_urls=0,
                        vuelta_actual=1,
                        last_url=url,
                        last_estado="procesando",
                        started_at=now,
                        updated_at=now,
                    )
                )
                await session.flush()
            await session.commit()

    try:
        await _run_once(allow_retry=True)
    except Exception:
        await _ensure_schema_created()
        await _run_once(allow_retry=False)


async def claim_url(*, url: str, scraper_id: str) -> bool:
    """Intenta reclamar una URL para procesarla (lock distribuido).

    Retorna True si se pudo reclamar, False si ya estaba reclamada.
    """

    async def _run_once(*, allow_retry: bool) -> bool:
        async with AsyncSessionLocal() as session:
            try:
                stmt = insert(UrlEnProceso).values(url=url, scraper_id=scraper_id, estado="procesando")
                await session.execute(stmt)
                await session.commit()
                return True
            except IntegrityError:
                await session.rollback()
                return False
            except Exception:
                await session.rollback()
                raise

    try:
        return await _run_once(allow_retry=True)
    except Exception:
        await _ensure_schema_created()
        return await _run_once(allow_retry=False)


async def obtener_urls_en_proceso() -> list[str]:
    """Devuelve las URLs actualmente bloqueadas en urls_en_proceso."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(UrlEnProceso.url))
        return result.scalars().all()


async def release_url(*, url: str, scraper_id: str) -> None:
    """Libera una URL previamente reclamada por este scraper."""

    async def _run_once(*, allow_retry: bool) -> None:
        async with AsyncSessionLocal() as session:
            try:
                stmt = delete(UrlEnProceso).where(
                    UrlEnProceso.url == url,
                    UrlEnProceso.scraper_id == scraper_id,
                )
                await session.execute(stmt)
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    try:
        await _run_once(allow_retry=True)
    except Exception:
        await _ensure_schema_created()
        await _run_once(allow_retry=False)
