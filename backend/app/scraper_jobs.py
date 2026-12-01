"""
Gestor de trabajos de scraping con control de procesos
Permite ejecutar múltiples scrapers en paralelo con control total
"""

import uuid
import asyncio
import subprocess
import os
import signal
import psutil
from typing import Dict, Optional, IO
from enum import Enum
from dataclasses import dataclass
from datetime import datetime

from app.capacity_utils import estimate_capacity_limits
from app.local_job_control import clear_stop_request, request_stop, stop_file_path

class JobStatus(str, Enum):
    """Estados posibles de un trabajo de scraping"""
    PENDING = "pending"
    RUNNING = "running"
    STOPPING = "stopping"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass
class ScraperJob:
    """Representa un trabajo de scraping"""
    job_id: str
    num_scrapers: int
    status: JobStatus
    process: Optional[subprocess.Popen] = None
    processes: Optional[list] = None  # Lista de procesos cuando num_scrapers > 1
    log_file: Optional[str] = None
    log_handle: Optional[IO] = None
    log_handles: Optional[list] = None  # Lista de handles cuando num_scrapers > 1
    created_at: datetime = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error: Optional[str] = None
    env_overrides: Optional[dict[str, str]] = None
    
    def __post_init__(self):
        if self.created_at is None:
            self.created_at = datetime.utcnow()
        if self.processes is None:
            self.processes = []
        if self.log_handles is None:
            self.log_handles = []


class ScraperJobManager:
    """Gestor de trabajos de scraping con control de concurrencia"""
    
    def __init__(self, max_concurrent: int = 12):
        """
        Inicializa el gestor
        
        Args:
            max_concurrent: Máximo número de scrapers simultáneos permitidos
        """
        self.jobs: Dict[str, ScraperJob] = {}
        self.max_concurrent = max_concurrent
        self.active_count = 0
        self.lock = asyncio.Lock()
    
    def _kill_process_tree(self, pid: int, timeout: int = 5):
        """
        Mata un proceso y todos sus procesos hijos (Chrome, Playwright, etc.)
        SIN ESPERAR - solo envía señales
        
        Args:
            pid: Process ID del proceso padre
            timeout: No usado, mantenido por compatibilidad
        """
        try:
            parent = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return  # Ya no existe
        
        # Obtener todos los hijos recursivamente
        children = []
        try:
            children = parent.children(recursive=True)
        except psutil.NoSuchProcess:
            pass
        
        # Enviar SIGKILL directamente a todos (sin esperar)
        for child in children:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        
        try:
            parent.kill()
        except psutil.NoSuchProcess:
            pass
        
        # Intentar matar por grupo de sesión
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
            return psutil.pid_exists(pid)
    
    async def create_job(self, num_scrapers: int, *, env_overrides: Optional[dict[str, str]] = None) -> str:
        """
        Crea un nuevo trabajo de scraping
        
        Args:
            num_scrapers: Número de scrapers a ejecutar
            
        Returns:
            job_id del trabajo creado
        """
        # Validar límites
        if num_scrapers > self.max_concurrent:
            raise ValueError(
                f"No se pueden ejecutar {num_scrapers} scrapers. "
                f"Límite máximo: {self.max_concurrent}"
            )
        
        async with self.lock:
            job_id = str(uuid.uuid4())
            job = ScraperJob(
                job_id=job_id,
                num_scrapers=num_scrapers,
                status=JobStatus.PENDING,
                env_overrides=dict(env_overrides or {}),
            )
            self.jobs[job_id] = job
            return job_id
    
    async def start_job(self, job_id: str) -> Dict:
        """
        Inicia un trabajo de scraping
        
        Args:
            job_id: ID del trabajo a iniciar
            
        Returns:
            Información del trabajo iniciado
        """
        async with self.lock:
            if job_id not in self.jobs:
                raise ValueError(f"Job {job_id} no encontrado")
            
            job = self.jobs[job_id]
            
            if job.status != JobStatus.PENDING:
                raise ValueError(f"Job {job_id} no está en estado PENDING")
            
            if self.active_count + job.num_scrapers > self.max_concurrent:
                raise ValueError(
                    f"No hay recursos suficientes. "
                    f"Activos: {self.active_count}, Disponibles: {self.max_concurrent - self.active_count}"
                )
            
            try:
                # Lanzar el proceso de scraping
                # En Windows: sin xvfb-run
                # En Linux: con xvfb-run
                import platform
                
                os.makedirs("/app/logs", exist_ok=True)
                clear_stop_request(job_id)
                stop_file = str(stop_file_path(job_id))
                
                # Lanzar num_scrapers procesos independientes (cada uno procesa 1 URL)
                for i in range(job.num_scrapers):
                    if platform.system() == "Windows":
                        comando = ["python", "-m", "app.run_scraper_batch", "1"]
                    else:
                        comando = ["xvfb-run", "-a", "python", "-m", "app.run_scraper_batch", "1"]

                    env = os.environ.copy()
                    env["KS_JOB_ID"] = job_id
                    env["KS_GRACEFUL_STOP_FILE"] = stop_file
                    for key, value in (job.env_overrides or {}).items():
                        env[str(key)] = str(value)
                    
                    log_path = f"/app/logs/scraper_job_{job_id}_{i}.log"
                    log_handle = open(log_path, "ab", buffering=0)
                    job.log_handles.append(log_handle)

                    # Usar start_new_session para crear grupo de procesos independiente
                    proc = subprocess.Popen(
                        comando,
                        stdout=log_handle,
                        stderr=log_handle,
                        cwd="/app",
                        env=env,
                        start_new_session=True  # Crea grupo de procesos para poder matar todo el árbol
                    )
                    job.processes.append(proc)
                
                # Mantener compatibilidad: primer proceso en job.process
                if job.processes:
                    job.process = job.processes[0]
                    job.log_file = f"/app/logs/scraper_job_{job_id}_0.log"
                    job.log_handle = job.log_handles[0] if job.log_handles else None
                
                job.status = JobStatus.RUNNING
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
                job.status = JobStatus.FAILED
                job.error = str(e)
                raise
    
    async def stop_job(self, job_id: str) -> Dict:
        return await self.stop_job_with_options(job_id, graceful_only=False)

    async def stop_job_with_options(self, job_id: str, *, graceful_only: bool) -> Dict:
        """
        Detiene un trabajo de scraping
        
        Args:
            job_id: ID del trabajo a detener
            
        Returns:
            Información del trabajo detenido
        """
        async with self.lock:
            if job_id not in self.jobs:
                raise ValueError(f"Job {job_id} no encontrado")
            
            job = self.jobs[job_id]
            
            if job.status not in [JobStatus.RUNNING, JobStatus.PAUSED, JobStatus.STOPPING]:
                raise ValueError(f"Job {job_id} no está en ejecución")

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
                job.status = JobStatus.STOPPING
                return {
                    "job_id": job_id,
                    "status": job.status,
                    "stopped_processes": len(pids),
                    "stopped_processes_alive": alive_before_stop,
                    "graceful_only": True,
                }
            self._wait_for_stop(pids, int(os.getenv("KS_LOCAL_STOP_GRACE_SECONDS", "180") or "180"))
            

            for proc in job.processes:
                try:
                    self._kill_process_tree(proc.pid)
                except Exception as e:
                    job.error = str(e)
            
            # Compatibilidad con proceso único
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
            
            job.status = JobStatus.STOPPED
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
    
    async def pause_job(self, job_id: str) -> Dict:
        """
        Pausa un trabajo de scraping
        
        Args:
            job_id: ID del trabajo a pausar
            
        Returns:
            Información del trabajo pausado
        """
        async with self.lock:
            if job_id not in self.jobs:
                raise ValueError(f"Job {job_id} no encontrado")
            
            job = self.jobs[job_id]
            
            if job.status != JobStatus.RUNNING:
                raise ValueError(f"Job {job_id} no está en ejecución")
            
            if job.process:
                # En sistemas UNIX: SIGSTOP pausa, SIGCONT reanuda
                import signal
                try:
                    job.process.send_signal(signal.SIGSTOP)
                    job.status = JobStatus.PAUSED
                except Exception as e:
                    job.error = str(e)
            
            return {
                "job_id": job_id,
                "status": job.status
            }
    
    async def resume_job(self, job_id: str) -> Dict:
        """
        Reanuda un trabajo de scraping pausado
        
        Args:
            job_id: ID del trabajo a reanudar
            
        Returns:
            Información del trabajo reanudado
        """
        async with self.lock:
            if job_id not in self.jobs:
                raise ValueError(f"Job {job_id} no encontrado")
            
            job = self.jobs[job_id]
            
            if job.status != JobStatus.PAUSED:
                raise ValueError(f"Job {job_id} no está pausado")
            
            if job.process:
                # En sistemas UNIX: reanuda el proceso
                import signal
                try:
                    job.process.send_signal(signal.SIGCONT)
                    job.status = JobStatus.RUNNING
                except Exception as e:
                    job.error = str(e)
            
            return {
                "job_id": job_id,
                "status": job.status
            }
    
    async def get_job_status(self, job_id: str) -> Dict:
        """
        Obtiene el estado de un trabajo
        
        Args:
            job_id: ID del trabajo
            
        Returns:
            Estado del trabajo
        """
        if job_id not in self.jobs:
            raise ValueError(f"Job {job_id} no encontrado")
        
        job = self.jobs[job_id]
        
        return {
            "job_id": job_id,
            "status": job.status,
            "num_scrapers": job.num_scrapers,
            "created_at": job.created_at.isoformat(),
            "started_at": job.started_at.isoformat() if job.started_at else None,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
            "error": job.error
        }
    
    async def get_all_jobs(self) -> Dict:
        """
        Obtiene el estado de todos los trabajos
        
        Returns:
            Lista de estados de trabajos
        """
        jobs_info = []
        for job_id, job in self.jobs.items():
            jobs_info.append({
                "job_id": job_id,
                "status": job.status,
                "num_scrapers": job.num_scrapers,
                "created_at": job.created_at.isoformat(),
                "started_at": job.started_at.isoformat() if job.started_at else None,
                "completed_at": job.completed_at.isoformat() if job.completed_at else None,
            })
        
        return {
            "active_count": self.active_count,
            "max_concurrent": self.max_concurrent,
            "jobs": jobs_info
        }
    
    async def stop_all_jobs(self) -> Dict:
        return await self.stop_all_jobs_with_options(graceful_only=False)

    async def stop_all_jobs_with_options(self, *, graceful_only: bool) -> Dict:
        """
        Detiene TODOS los trabajos de scraping activos.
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
                if job.status in [JobStatus.RUNNING, JobStatus.PAUSED, JobStatus.STOPPING]:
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
                            job.status = JobStatus.STOPPING
                            stopped_jobs.append(job_id)
                            continue
                        self._wait_for_stop(pids, int(os.getenv("KS_LOCAL_STOP_GRACE_SECONDS", "180") or "180"))

                        # Matar TODOS los procesos del job
                        for proc in job.processes:
                            try:
                                self._kill_process_tree(proc.pid)
                            except Exception as e:
                                errors.append(f"Job {job_id}: {str(e)}")
                        
                        # Compatibilidad con proceso único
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
                        
                        job.status = JobStatus.STOPPED
                        job.completed_at = datetime.utcnow()
                        stopped_jobs.append(job_id)
                        clear_stop_request(job_id)
                    except Exception as e:
                        errors.append(f"Job {job_id}: {str(e)}")
            
            # Resetear contador de activos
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
        Obtiene el número de scrapers actualmente corriendo.
        Verifica que los procesos realmente estén vivos.
        
        Returns:
            Número de scrapers activos
        """
        count = 0
        for job in self.jobs.values():
            if job.status in {JobStatus.RUNNING, JobStatus.PAUSED, JobStatus.STOPPING}:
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
                    job.status = JobStatus.STOPPED if job.status == JobStatus.STOPPING else JobStatus.COMPLETED
                    job.completed_at = datetime.utcnow()
                else:
                    count += procesos_vivos
        return count
    
    async def _monitor_job(self, job_id: str):
        """
        Monitorea un trabajo en ejecución de forma no-bloqueante
        
        Args:
            job_id: ID del trabajo a monitorear
        """
        job = self.jobs[job_id]
        
        try:
            # Esperar a que TODOS los procesos terminen SIN BLOQUEAR el event loop
            if job.processes:
                # Crear tasks para esperar a cada proceso
                async def wait_process(proc):
                    await asyncio.to_thread(proc.wait)
                
                await asyncio.gather(*[wait_process(p) for p in job.processes])
            elif job.process:
                # Compatibilidad con proceso único
                await asyncio.to_thread(job.process.wait)
            
            async with self.lock:
                if job.status == JobStatus.STOPPING:
                    job.status = JobStatus.STOPPED
                elif job.status in [JobStatus.RUNNING, JobStatus.PAUSED]:
                    job.status = JobStatus.COMPLETED
                job.completed_at = datetime.utcnow()
                self.active_count = max(0, self.active_count - job.num_scrapers)
                clear_stop_request(job_id)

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
        
        except Exception as e:
            async with self.lock:
                job.status = JobStatus.FAILED
                job.error = str(e)
                job.completed_at = datetime.utcnow()
                self.active_count = max(0, self.active_count - job.num_scrapers)
                clear_stop_request(job_id)


# Instancia global del gestor
def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(str(raw).strip())
        return value if value > 0 else default
    except Exception:
        return default


def _default_local_scraper_capacity() -> int:
    return int(estimate_capacity_limits(autodetect=True)["normal_max"])


scraper_job_manager = ScraperJobManager(
    max_concurrent=_env_int("KS_MAX_CONCURRENT_SCRAPERS", _default_local_scraper_capacity())
)
