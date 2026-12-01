# Monitor del host real

Cuando el backend corre dentro de Docker, `psutil` ve la memoria y CPU del contenedor, no necesariamente las del PC anfitrión. Para que el monitor de `Local` enseñe los valores reales del host, el backend lee `backend/host_metrics.json` y lo prioriza sobre las métricas del contenedor.

## Formato esperado

El archivo `backend/host_metrics.json` debe contener al menos:

```json
{
	"source": "windows-host",
	"captured_at": "2026-03-09T02:05:21.151697+00:00",
	"cpu_percent": 3.0,
	"cpu_cores": 16,
	"ram_percent": 73.19,
	"ram_used_mb": 23350,
	"ram_total_mb": 31905
}
```

## Recolector portable

Script principal:

- `backend/update_host_metrics.py`

Este script funciona en Windows, Linux y macOS siempre que se ejecute con un Python que tenga `psutil`.

Ejemplo una sola vez:

```bash
python backend/update_host_metrics.py
```

Ejemplo en bucle:

```bash
python backend/update_host_metrics.py --watch --interval 5
```

## Windows

Se mantiene el wrapper:

- `backend/update-host-metrics.ps1`

Uso:

```powershell
powershell -ExecutionPolicy Bypass -File .\backend\update-host-metrics.ps1 -Watch
```

## Linux y macOS

Wrapper shell:

- `backend/update-host-metrics.sh`

Uso:

```bash
chmod +x backend/update-host-metrics.sh
./backend/update-host-metrics.sh
```

## Backend

El backend lee por defecto:

- `KS_HOST_METRICS_FILE=/app/host_metrics.json`

TTL por defecto:

- `KS_HOST_METRICS_TTL_SEC=20`

Si el archivo no existe o está caducado, el backend vuelve a las métricas del contenedor.

## Worker general local persistente

El runtime general local ya no depende de lanzar jobs efímeros una y otra vez desde el reconciliador. Cuando `Local` tiene objetivo general mayor que `0`, el backend arranca workers persistentes que:

- se mantienen vivos aunque terminen una vuelta completa
- vuelven a empezar cuando toca una nueva vuelta
- respetan la parada elegante mediante el flag de stop existente
- descansan entre ciclos con el `sleep_seconds` calculado por automatización

Variables internas usadas por ese modo:

- `KS_PERSISTENT_WORKER=1`
- `KS_PERSISTENT_LOOP_SLEEP_SECONDS=<sleep_seconds actual>`
- `KS_PERSISTENT_IDLE_SLEEP_SECONDS=<espera corta cuando no hay trabajo>`

## Reglas multiumbral

La automatización del monitor usa bandas explícitas de carga basadas en el máximo entre CPU y RAM del host:

- `<58%`: estable, permite recuperar capacidad gradualmente
- `58-65%`: cautela, evita subir agresivamente y reduce si cae el throughput
- `66-77%`: presión, recorta fino y aumenta espera
- `78-89%`: crítico, recorta más rápido
- `>=90%`: emergencia, recorte fuerte inmediato

Estas bandas se combinan con:

- objetivos por perfil (`ligero`, `medio`, `alto`, `extremo`)
- histéresis por `cooldown_seconds`
- señal de throughput reciente para distinguir carga útil de degradación real
