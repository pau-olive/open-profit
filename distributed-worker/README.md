# Open Profit Distributed Worker

Este directorio contiene el runtime de los workers remotos. El worker no levanta FastAPI: se autentica contra el servidor por HTTP, pide trabajo, ejecuta scraping y reporta resultados.

Soporta dos formas de despliegue y ya no depende de que exista la carpeta `backend` al lado:

- Docker/Linux o Docker Desktop con `distributed-worker/docker-compose.yml`
- Windows nativo con `run-worker.ps1` y Chrome local

## Qué ejecuta

- Scraper normal de URLs de proveedor
- Comparador Amazon
- Discover provider, incluido en la imagen ligera y en el runtime Windows

## Requisitos

- El servidor Open Profit debe ser accesible desde red.
- Necesitas una `DEVICE_KEY` creada en Ajustes → Monitorización → Dispositivos.
- Copia `distributed-worker/data/static_scraping_plans.json` desde el servidor si no existe.
- El worker debe abrir un túnel SSH reverso para soporte remoto desde el servidor (por defecto obligatorio: `KS_WORKER_REQUIRE_SSH_TUNNEL=1`).
	Al configurar `SERVER_URL` con la IP del servidor, el setup autocompleta `KS_WORKER_SSH_HOST` y un `KS_WORKER_SSH_REMOTE_PORT` estable por dispositivo.
	Nota: este requisito aplica a workers externos; el `local_worker` del stack backend lo lleva desactivado.

No hace falta acceso directo a Postgres. Si el backend está publicado bajo `/api`, el setup lo detecta automáticamente.

## Docker/Linux

Configuración asistida:

- `chmod +x setup-worker.sh`
- `./setup-worker.sh`
- `./setup-worker.sh --run`

El setup crea o actualiza `distributed-worker/.env` y valida `GET /worker/config`.

Arranque manual:

- `docker compose up -d --build`

Limpieza automática incluida (worker distribuido):

- `worker_cleanup`: limpia logs viejos, recorta logs grandes y borra temporales de `spool`.
- `worker_docker_cleanup`: prunea build cache, contenedores parados, redes e imágenes no usadas.

Variables opcionales en `.env`:

- `KS_WORKER_CLEANUP_INTERVAL_SEC` (default `21600`)
- `KS_WORKER_LOG_RETENTION_DAYS` (default `7`)
- `KS_WORKER_SPOOL_RETENTION_DAYS` (default `14`)
- `KS_WORKER_MAX_LOG_MB` (default `200`)
- `KS_WORKER_KEEP_LOG_MB` (default `50`)
- `KS_WORKER_DOCKER_CLEANUP_INTERVAL_SEC` (default `86400`)
- `KS_WORKER_DOCKER_CLEANUP_UNTIL_HOURS` (default `168`)
- `KS_WORKER_CLEANUP_ON_UPDATE` (default `1`, ejecuta cleanup cuando el servidor lanza `update_worker`)

Variables de túnel SSH en `.env` (soporte remoto):

- `KS_WORKER_REQUIRE_SSH_TUNNEL` (default `1`, si no hay túnel el worker no arranca)
- `KS_WORKER_SSH_AUTO_HOST_FROM_SERVER_URL` (default `1`, usa automáticamente la IP/host de `SERVER_URL` para el túnel)
- `KS_WORKER_SSH_HOST` (host SSH al que se conecta el worker)
- `KS_WORKER_SSH_USER` (usuario SSH)
- `KS_WORKER_SSH_PORT` (default `222`)
- `KS_WORKER_SSH_REMOTE_PORT` (puerto remoto que publicará acceso al worker)
- `KS_WORKER_SSH_LOCAL_PORT` (default `222`, puerto local a exponer)
- `KS_WORKER_SSH_REMOTE_BIND_HOST` (default `127.0.0.1`)
- `KS_WORKER_SSH_STRICT_HOST_KEY_CHECKING` (default `accept-new`)
- `KS_WORKER_SSH_SERVER_ALIVE_INTERVAL` (default `30`)
- `KS_WORKER_SSH_SERVER_ALIVE_COUNT_MAX` (default `3`)
- `KS_WORKER_SSH_KEY_PATH` (opcional, ruta a clave privada)

Por defecto el compose usa:

- `SERVER_URL=http://host.docker.internal:8000` si no lo defines en `.env`
- `KS_DISCOVER_CDP_HOST=host.docker.internal`
- `KS_WORKER_XVFB=0`
- `KS_WORKER_COMMAND_LEASE_SEC=180` implícito si no lo defines

En Linux remoto normal cambia `SERVER_URL` a `http://IP_DEL_SERVIDOR:8000` o `http://IP_DEL_SERVIDOR:3000/api`.

## Windows nativo

Úsalo cuando quieras que el worker abra Chrome instalado en el propio PC.

Configuración asistida:

- `powershell -ExecutionPolicy Bypass -File setup-worker.ps1`
- `powershell -ExecutionPolicy Bypass -File setup-worker.ps1 -Run`

El setup de Windows ahora:

- crea o actualiza `distributed-worker/.env.windows`
- prepara `distributed-worker/.venv`
- instala `requirements.worker.txt`
- valida conectividad con el servidor
- comprueba si Chrome está instalado
- solicita y guarda configuración del túnel SSH reverso

Arranque manual:

- `powershell -ExecutionPolicy Bypass -File run-worker.ps1`

El arranque Windows ejecuta cleanup ligero por defecto antes de lanzar el worker.
Para desactivarlo: `KS_WORKER_STARTUP_CLEANUP=0` en `.env.windows`.
También ejecuta cleanup cuando el servidor manda `update_worker` (código 42).
Para desactivarlo: `KS_WORKER_CLEANUP_ON_UPDATE=0`.

Limpieza manual en Windows:

- Simulación: `powershell -ExecutionPolicy Bypass -File cleanup-worker.ps1 -DryRun`
- Aplicar: `powershell -ExecutionPolicy Bypass -File cleanup-worker.ps1`

Limpieza manual en Linux/macOS:

- `chmod +x cleanup-worker.sh`
- Simulación: `./cleanup-worker.sh --dry-run`
- Aplicar: `./cleanup-worker.sh`

Recomendación importante: usa una `DEVICE_KEY` distinta a la del worker Docker para que Windows y Docker no se pisen el mismo `WorkerDevice`.

## Discover en Docker

El runtime ligero ya incluye `validator/web_scraper.py` y `validator/manual_capture_runtime.py`.

Para discover dentro de contenedor:

- el Chrome visible suele vivir en el host
- expón CDP en el host
- deja `KS_DISCOVER_CDP_HOST=host.docker.internal` o cámbialo al host correcto

## Worker local del servidor

El stack principal en `backend/docker-compose.yml` levanta `local_worker` por defecto. Ya no depende de copiar manualmente una key a `backend/.env.local-worker`: el backend genera y comparte la clave mediante `/keys/device_key.txt`.

## Independencia del worker

La carpeta `distributed-worker/` ya incluye su propio runtime mínimo:

- `app/remote_worker.py`
- `app/worker_browser.py`
- `app/worker_normal_playwright.py`
- `app/worker_runtime_manifest.py`
- `validator/web_scraper.py`
- `validator/manual_capture_runtime.py`

Puedes copiar `distributed-worker/` sola a otro servidor. Solo necesitas mantener dentro de esa carpeta:

- `.env` o `.env.windows`
- `data/static_scraping_plans.json`
- `logs/` y `spool/` si quieres conservar estado local

## Operativa

- El servidor asigna trabajo con locks para evitar colisiones entre dispositivos.
- Los reportes usan recibos idempotentes, así que el worker puede reenviar tras cortes de red sin duplicar inserts.
- Si el servidor no responde, el worker guarda los reportes en spool y los reintenta cuando vuelve la conectividad.
- Los comandos del panel (`run_*`, `discover_provider`, `update_worker`) mantienen lease vivo por heartbeat; si un worker cae y deja un comando en `sent`, el backend lo reencola automáticamente tras agotar `KS_WORKER_COMMAND_LEASE_SEC`.

