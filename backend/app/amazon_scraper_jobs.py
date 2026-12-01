"""
Gestor de trabajos de Amazon scraping con control de procesos
Permite ejecutar múltiples amazon scrapers en paralelo con control total
"""

import uuid
import asyncio
import subprocess
import os
import signal
import psutil
from typing import Dict, Optional, IO, List
from enum import Enum
from dataclasses import dataclass, field
from datetime import datetime
import logging

from app.capacity_utils import estimate_capacity_limits
from app.local_job_control import clear_stop_request, request_stop, stop_file_path

logger = logging.getLogger(__name__)


class AmazonJobStatus(str, Enum):
    """Estados posibles de un trabajo de Amazon scraping"""
    PENDING = "pending"
    RUNNING = "running"
    STOPPING = "stopping"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass
class AmazonScraperJob:
    """Representa un trabajo de Amazon scraping"""
    job_id: str
    num_scrapers: int
    status: AmazonJobStatus
    modo_busqueda: str = "ambos"   # "ean", "nombre" o "ambos"
    proveedor_filtro: str = ""     # dominio exacto, p.ej. "mediamarkt.es" (vacío = todos)
    env_overrides: dict = field(default_factory=dict)  # env vars extra para el proceso hijo
    process: Optional[subprocess.Popen] = None
    processes: Optional[List] = None
    log_file: Optional[str] = None
    log_handle: Optional[IO] = None
    log_handles: Optional[List] = None
    created_at: datetime = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None
    
    def __post_init__(self):
        if self.created_at is None:
            self.created_at = datetime.utcnow()
        if self.processes is None:
            self.processes = []
        if self.log_handles is None:
            self.log_handles = []


class AmazonScraperJobManager:
    """Gestor de trabajos de Amazon scraping con control de concurrencia"""
    
    def __init__(self, max_concurrent: int = 6):
        """
        Inicializa el gestor de trabajos
        
        Args:
            max_concurrent: Número máximo de scrapers Amazon simultáneos (por defecto 5, menos que general)
        """
        self.max_concurrent = max_concurrent
        self.jobs: Dict[str, AmazonScraperJob] = {}
        self.active_count = 0
        self.lock = asyncio.Lock()
    
    def _kill_process_tree(self, pid: int, timeout: int = 5):
        """
        Mata un proceso y todos sus hijos de forma rápida sin esperar
        
        Args:
            pid: PID del proceso padre
            timeout: No usado, mantenido por compatibilidad
        """
        try:
            parent = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return
        except Exception:
            parent = None

        children = []
        if parent is not None:
            try:
                children = parent.children(recursive=True)
            except Exception:
                children = []

        for child in children:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
            except Exception:
                pass

        if parent is not None:
            try:
                parent.kill()
            except psutil.NoSuchProcess:
                pass
            except Exception:
                pass

        # Best-effort: intentar matar por grupo de sesión (Linux)
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def _request_graceful_stop(self, pid: int) -> None:
        try:
            if os.name == "nt":
                psutil.Process(pid).terminate()
            else:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
        except Exception:
            try:
                psutil.Process(pid).terminate()
            except Exception:
                pass

    def _wait_for_stop(self, pids: set[int], timeout_seconds: int) -> None:
        if timeout_seconds <= 0 or not pids:
            return
        try:
            procs = [psutil.Process(pid) for pid in pids if self._is_pid_alive(pid)]
        except Exception:
            procs = []
        if not procs:
            return
        try:
            psutil.wait_procs(procs, timeout=timeout_seconds)
        except Exception:
            pass

    def _is_pid_alive(self, pid: Optional[int]) -> bool:
        if not pid:
            return False
        try:
            proc = psutil.Process(pid)
            if not proc.is_running():
                return False
            try:
                return proc.status() != psutil.STATUS_ZOMBIE
            except Exception:
                return True
        except psutil.NoSuchProcess:
            return False
        except psutil.AccessDenied:
            return True
        except Exception:
            # Fallback conservador
            return psutil.pid_exists(pid)
    
    async def create_job(self, num_scrapers: int, modo_busqueda: str = "ambos", proveedor_filtro: str = "", env_overrides: dict | None = None) -> str:
        """
        Crea un nuevo trabajo de Amazon scraping.

        Args:
            num_scrapers: Número de scrapers Amazon a ejecutar.
            modo_busqueda: "ean" (solo EAN/ISBN), "nombre" (solo nombre+IA),
                           "ambos" (EAN primero, nombre como fallback).
            proveedor_filtro: Dominio exacto del proveedor, p.ej. "mediamarkt.es".
                              Vacío = todos los proveedores.
        Returns:
            job_id del trabajo creado
        """
        modo = modo_busqueda.strip().lower()
        if modo not in {"ean", "nombre", "ambos"}:
            raise ValueError(f"modo_busqueda inválido '{modo}'. Usa 'ean', 'nombre' o 'ambos'.")

        # Validar límites (Amazon es más pesado, limitamos la concurrencia)
        if num_scrapers > self.max_concurrent:
            raise ValueError(
                f"No se pueden ejecutar {num_scrapers} scrapers Amazon. "
                f"Límite máximo: {self.max_concurrent}"
            )

        async with self.lock:
            job_id = str(uuid.uuid4())
            job = AmazonScraperJob(
                job_id=job_id,
                num_scrapers=num_scrapers,
                status=AmazonJobStatus.PENDING,
                modo_busqueda=modo,
                proveedor_filtro=proveedor_filtro.strip(),
                env_overrides=dict(env_overrides) if env_overrides else {},
            )
            self.jobs[job_id] = job
            return job_id
    
    async def start_job(self, job_id: str) -> Dict:
        """
        Inicia un trabajo de Amazon scraping
        
        Args:
            job_id: ID del trabajo a iniciar
            
        Returns:
            Información del trabajo iniciado
        """
        async with self.lock:
            if job_id not in self.jobs:
                raise ValueError(f"Job Amazon {job_id} no encontrado")
            
            job = self.jobs[job_id]
            
            if job.status != AmazonJobStatus.PENDING:
                raise ValueError(f"Job Amazon {job_id} no está en estado PENDING")
            
            if self.active_count + job.num_scrapers > self.max_concurrent:
                raise ValueError(
                    f"No hay recursos suficientes para Amazon scraper. "
                    f"Activos: {self.active_count}, Disponibles: {self.max_concurrent - self.active_count}"
                )
            
            try:
                import platform
                
                os.makedirs("/app/logs", exist_ok=True)
                clear_stop_request(job_id)
                stop_file = str(stop_file_path(job_id))
                
                # Lanzar num_scrapers procesos independientes de Amazon
                import shutil
                _xvfb_env = os.getenv("KS_WORKER_XVFB", "1").strip()
                _use_xvfb = (
                    platform.system() != "Windows"
                    and _xvfb_env not in {"0", "false", "no"}
                    and shutil.which("xvfb-run") is not None
                    and shutil.which("xauth") is not None  # xvfb-run requiere xauth
                )
                for i in range(job.num_scrapers):
                    if _use_xvfb:
                        comando = ["xvfb-run", "-a", "python", "-m", "app.amazon_scraper"]
                    else:
                        comando = ["python", "-m", "app.amazon_scraper"]

                    env = os.environ.copy()
                    env["KS_JOB_ID"] = job_id
                    env["KS_GRACEFUL_STOP_FILE"] = stop_file
                    env["KS_BUSQUEDA_MODO"] = job.modo_busqueda
                    if job.proveedor_filtro:
                        env["KS_PROVEEDOR_FILTRO"] = job.proveedor_filtro
                    for k, v in (job.env_overrides or {}).items():
                        env[str(k)] = str(v)
                    
                    log_path = f"/app/logs/amazon_job_{job_id}_{i}.log"
                    log_handle = open(log_path, "ab", buffering=0)
                    job.log_handles.append(log_handle)

                    proc = subprocess.Popen(
                        comando,
                        stdout=log_handle,
                        stderr=log_handle,
                        cwd="/app",
                        env=env,
                        start_new_session=True
                    )
                    job.processes.append(proc)
                
                # Mantener compatibilidad
                if job.processes:
                    job.process = job.processes[0]
                    job.log_file = f"/app/logs/amazon_job_{job_id}_0.log"
                    job.log_handle = job.log_handles[0] if job.log_handles else None
                
                job.status = AmazonJobStatus.RUNNING
                job.started_at = datetime.utcnow()
                self.active_count += job.num_scrapers
                
                # Lanzar monitoreo asincrónico
                asyncio.create_task(self._monitor_job(job_id))
                
                return {
                    "job_id": job_id,
                    "status": job.status,
                    "num_scrapers": job.num_scrapers,
                    "processes_started": job.num_scrapers,
                    "started_at": job.started_at.isoformat()
                }
            
            except Exception as e:
                job.status = AmazonJobStatus.FAILED
                job.error = str(e)
                raise
    
    async def stop_job(self, job_id: str) -> Dict:
        return await self.stop_job_with_options(job_id, graceful_only=False)

    async def stop_job_with_options(self, job_id: str, *, graceful_only: bool) -> Dict:
        """
        Detiene un trabajo de Amazon scraping
        """
        async with self.lock:
            if job_id not in self.jobs:
                raise ValueError(f"Job Amazon {job_id} no encontrado")
            
            job = self.jobs[job_id]
            
            if job.status not in [AmazonJobStatus.RUNNING, AmazonJobStatus.PAUSED, AmazonJobStatus.STOPPING]:
                raise ValueError(f"Job Amazon {job_id} no está en ejecución")

            # Procesos objetivo (los que intentaremos detener) y cuántos estaban vivos
            pids: set[int] = set()
            for proc in (job.processes or []):
                pid = getattr(proc, "pid", None)
                if isinstance(pid, int) and pid > 0:
                    pids.add(pid)
            if job.process is not None and job.process not in (job.processes or []):
                pid = getattr(job.process, "pid", None)
                if isinstance(pid, int) and pid > 0:
                    pids.add(pid)

            alive_before_stop = 0
            for pid in pids:
                try:
                    if self._is_pid_alive(pid):
                        alive_before_stop += 1
                except Exception:
                    continue
            request_stop(job_id)
            for pid in pids:
                self._request_graceful_stop(pid)
            if graceful_only:
                job.status = AmazonJobStatus.STOPPING
                return {
                    "job_id": job_id,
                    "status": job.status,
                    "stopped_processes": len(pids),
                    "stopped_processes_alive": alive_before_stop,
                    "graceful_only": True,
                }
            self._wait_for_stop(pids, int(os.getenv("KS_LOCAL_STOP_GRACE_SECONDS", "180") or "180"))
            
            # Matar TODOS los procesos del job
            for proc in job.processes:
                try:
                    self._kill_process_tree(proc.pid)
                except Exception as e:
                    job.error = str(e)
            
            if job.process and job.process not in job.processes:
                try:
                    self._kill_process_tree(job.process.pid)
                except Exception as e:
                    job.error = str(e)

            # Cerrar todos los handles de log
            for handle in job.log_handles:
                try:
                    handle.close()
                except Exception:
                    pass
            if job.log_handle and job.log_handle not in job.log_handles:
                try:
                    job.log_handle.close()
                except Exception:
                    pass
            
            job.status = AmazonJobStatus.STOPPED
            job.completed_at = datetime.utcnow()
            self.active_count = max(0, self.active_count - job.num_scrapers)
            clear_stop_request(job_id)
            
            return {
                "job_id": job_id,
                "status": job.status,
                "stopped_processes": len(pids),
                "stopped_processes_alive": alive_before_stop,
                "completed_at": job.completed_at.isoformat()
            }
    
    async def get_job_status(self, job_id: str) -> Dict:
        """Obtiene el estado de un trabajo"""
        async with self.lock:
            if job_id not in self.jobs:
                raise ValueError(f"Job Amazon {job_id} no encontrado")
            
            job = self.jobs[job_id]
            return {
                "job_id": job.job_id,
                "status": job.status,
                "num_scrapers": job.num_scrapers,
                "modo_busqueda": job.modo_busqueda,
                "proveedor_filtro": job.proveedor_filtro or None,
                "created_at": job.created_at.isoformat() if job.created_at else None,
                "started_at": job.started_at.isoformat() if job.started_at else None,
                "completed_at": job.completed_at.isoformat() if job.completed_at else None,
                "error": job.error
            }
    
    async def get_all_jobs(self) -> Dict:
        """Lista todos los trabajos de Amazon scraping"""
        async with self.lock:
            return {
                "active_count": self.active_count,
                "max_concurrent": self.max_concurrent,
                "jobs": [
                    {
                        "job_id": job.job_id,
                        "status": job.status,
                        "num_scrapers": job.num_scrapers,
                        "modo_busqueda": job.modo_busqueda,
                        "proveedor_filtro": job.proveedor_filtro or None,
                        "created_at": job.created_at.isoformat() if job.created_at else None,
                        "started_at": job.started_at.isoformat() if job.started_at else None,
                        "completed_at": job.completed_at.isoformat() if job.completed_at else None
                    }
                    for job in self.jobs.values()
                ]
            }
    
    async def stop_all_jobs(self) -> Dict:
        return await self.stop_all_jobs_with_options(graceful_only=False)

    async def stop_all_jobs_with_options(self, *, graceful_only: bool) -> Dict:
        """
        Detiene TODOS los trabajos de Amazon scraping activos.
        Útil para controlar scrapers desde cualquier pestaña/dispositivo.
        
        Returns:
            Información sobre los trabajos detenidos
        """
        stopped_jobs = []
        errors = []
        stopped_processes = 0
        stopped_processes_alive = 0
        
        async with self.lock:
            for job_id, job in list(self.jobs.items()):
                if job.status in [AmazonJobStatus.RUNNING, AmazonJobStatus.PAUSED, AmazonJobStatus.STOPPING]:
                    try:
                        pids: set[int] = set()
                        for proc in (job.processes or []):
                            pid = getattr(proc, "pid", None)
                            if isinstance(pid, int) and pid > 0:
                                pids.add(pid)
                        if job.process is not None and job.process not in (job.processes or []):
                            pid = getattr(job.process, "pid", None)
                            if isinstance(pid, int) and pid > 0:
                                pids.add(pid)

                        stopped_processes += len(pids)
                        for pid in pids:
                            try:
                                if self._is_pid_alive(pid):
                                    stopped_processes_alive += 1
                            except Exception:
                                continue

                        request_stop(job_id)
                        for pid in pids:
                            self._request_graceful_stop(pid)
                        if graceful_only:
                            job.status = AmazonJobStatus.STOPPING
                            stopped_jobs.append(job_id)
                            continue
                        self._wait_for_stop(pids, int(os.getenv("KS_LOCAL_STOP_GRACE_SECONDS", "180") or "180"))

                        # Matar TODOS los procesos del job
                        for proc in job.processes:
                            try:
                                self._kill_process_tree(proc.pid)
                            except Exception as e:
                                errors.append(f"Job {job_id}: {str(e)}")
                        
                        if job.process and job.process not in job.processes:
                            try:
                                self._kill_process_tree(job.process.pid)
                            except Exception:
                                pass

                        # Cerrar handles de log
                        for handle in job.log_handles:
                            try:
                                handle.close()
                            except Exception:
                                pass
                        if job.log_handle and job.log_handle not in job.log_handles:
                            try:
                                job.log_handle.close()
                            except Exception:
                                pass
                        
                        job.status = AmazonJobStatus.STOPPED
                        job.completed_at = datetime.utcnow()
                        stopped_jobs.append(job_id)
                        clear_stop_request(job_id)
                    except Exception as e:
                        errors.append(f"Job {job_id}: {str(e)}")
            
            # Resetear contador
            if not graceful_only:
                self.active_count = 0
        
        return {
            "stopped_count": len(stopped_jobs),
            "stopped_processes": stopped_processes,
            "stopped_processes_alive": stopped_processes_alive,
            "stopped_jobs": stopped_jobs,
            "graceful_only": graceful_only,
            "errors": errors if errors else None
        }
    
    def get_running_count(self) -> int:
        """
        Obtiene el número de scrapers Amazon actualmente corriendo.
        Verifica que los procesos realmente estén vivos.
        """
        count = 0
        for job in self.jobs.values():
            if job.status in {AmazonJobStatus.RUNNING, AmazonJobStatus.PAUSED, AmazonJobStatus.STOPPING}:
                # Verificar que al menos un proceso esté realmente corriendo
                procesos_vivos = 0
                for proc in job.processes:
                    try:
                        if self._is_pid_alive(getattr(proc, "pid", None)):
                            procesos_vivos += 1
                    except Exception:
                        continue
                
                # Si no hay procesos vivos pero status es RUNNING, actualizar
                if procesos_vivos == 0:
                    job.status = AmazonJobStatus.STOPPED if job.status == AmazonJobStatus.STOPPING else AmazonJobStatus.COMPLETED
                    job.completed_at = datetime.utcnow()
                else:
                    count += procesos_vivos
        return count
    
    async def _monitor_job(self, job_id: str):
        """Monitorea un trabajo en ejecución de forma no-bloqueante"""
        job = self.jobs[job_id]
        
        try:
            if job.processes:
                async def wait_process(proc):
                    await asyncio.to_thread(proc.wait)
                
                await asyncio.gather(*[wait_process(p) for p in job.processes])
            elif job.process:
                await asyncio.to_thread(job.process.wait)
            
            async with self.lock:
                if job.status == AmazonJobStatus.STOPPING:
                    job.status = AmazonJobStatus.STOPPED
                elif job.status in [AmazonJobStatus.RUNNING, AmazonJobStatus.PAUSED]:
                    job.status = AmazonJobStatus.COMPLETED
                job.completed_at = datetime.utcnow()
                self.active_count = max(0, self.active_count - job.num_scrapers)
                clear_stop_request(job_id)

            for handle in job.log_handles:
                try:
                    handle.close()
                except Exception:
                    pass
            if job.log_handle and job.log_handle not in job.log_handles:
                try:
                    job.log_handle.close()
                except Exception:
                    pass
        
        except Exception as e:
            async with self.lock:
                job.status = AmazonJobStatus.FAILED
                job.error = str(e)
                job.completed_at = datetime.utcnow()
                self.active_count = max(0, self.active_count - job.num_scrapers)
                clear_stop_request(job_id)


# Instancia global del gestor de Amazon scrapers
def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(str(raw).strip())
        return value if value > 0 else default
    except Exception:
        return default


def _default_local_amazon_capacity() -> int:
    return int(estimate_capacity_limits(autodetect=True)["amazon_max"])


amazon_scraper_job_manager = AmazonScraperJobManager(
    max_concurrent=_env_int("KS_MAX_CONCURRENT_AMAZON_SCRAPERS", _default_local_amazon_capacity())
)
