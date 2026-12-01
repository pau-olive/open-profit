# Docker maintenance (auto-cleanup)

Este proyecto puede saturar disco por:
- cachés de build de Docker,
- logs de jobs (`scraper_job_*.log`, `amazon_job_*.log`),
- `kingstar_ui.log` creciendo sin límite,
- backups ZIP acumulados en `/app/logs/backups`.

Para evitarlo, el `docker-compose.yml` incluye:
- Rotación de logs del motor Docker por contenedor (`json-file` con `max-size`/`max-file`).
- Un servicio `docker_cleanup` que ejecuta prune periódico de build cache y artefactos seguros no usados.
- Un servicio `log_cleanup` que limpia logs de jobs, recorta `kingstar_ui.log` y aplica retención a backups ZIP.

## Qué limpia (y qué NO)

Limpia (con filtro `until`):
- Build cache (builder)
- Contenedores parados (opcional por flag)
- Redes no usadas (opcional por flag)
- Imágenes dangling (opcional por flag)

Limpia (por retención en `/app/logs`):
- Logs `scraper_job_*.log` y `amazon_job_*.log` antiguos
- Backups ZIP sobrantes por conteo
- `kingstar_ui.log` (recorte cuando supera tamaño máximo)

NO limpia:
- Volúmenes Docker (por tanto **NO borra** `postgres_data` ni datos persistentes)
- Caché de modelos (`hf_cache`)

Limita crecimiento de logs Docker (del motor):
- `backend`, `kingstar_postgres`, `pgadmin` rotan `docker logs` para evitar que crezcan indefinidamente.

## Activación

Los servicios `docker_cleanup` y `log_cleanup` van **por defecto** cuando haces:

- `docker compose up -d`

## Ajustes

Variables (opcionales):
- `DOCKER_CLEANUP_INTERVAL_SEC` (por defecto `86400` = 1 día)
- `DOCKER_CLEANUP_UNTIL_HOURS` (por defecto `168` = 7 días)
- `DOCKER_CLEANUP_PRUNE_CONTAINERS` (por defecto `1`)
- `DOCKER_CLEANUP_PRUNE_NETWORKS` (por defecto `1`)
- `DOCKER_CLEANUP_PRUNE_DANGLING_IMAGES` (por defecto `1`)

- `LOG_CLEANUP_INTERVAL_SEC` (por defecto `21600` = 6 horas)
- `LOG_CLEANUP_JOB_LOG_RETENTION_HOURS` (por defecto `72`)
- `LOG_CLEANUP_BACKUP_RETENTION_COUNT` (por defecto `5`)
- `LOG_CLEANUP_UI_MAX_MB` (por defecto `200`)
- `LOG_CLEANUP_UI_KEEP_MB` (por defecto `50`)

Ejemplo (limpiar cada 6 horas y retener 3 días):
- `DOCKER_CLEANUP_INTERVAL_SEC=21600 DOCKER_CLEANUP_UNTIL_HOURS=72 docker compose up -d`

Ejemplo (logs de jobs 48h, dejar 10 backups y recortar UI log a 120MB->30MB):
- `LOG_CLEANUP_JOB_LOG_RETENTION_HOURS=48 LOG_CLEANUP_BACKUP_RETENTION_COUNT=10 LOG_CLEANUP_UI_MAX_MB=120 LOG_CLEANUP_UI_KEEP_MB=30 docker compose up -d`

## Limpieza manual inmediata (segura)

Si ya tienes el disco inflado, puedes ejecutar una pasada puntual:

- `docker compose exec -T docker_cleanup sh -c 'docker builder prune -af --filter "until=72h"; docker container prune -f --filter "until=72h"; docker network prune -f --filter "until=72h"; docker image prune -f --filter "until=72h"'`
- `docker compose exec -T log_cleanup sh -c 'RET_MIN=$((72*60)); find /logs -maxdepth 1 -type f -name "scraper_job_*.log" -mmin +$RET_MIN -delete; find /logs -maxdepth 1 -type f -name "amazon_job_*.log" -mmin +$RET_MIN -delete; ls -1t /logs/backups/*.zip 2>/dev/null | tail -n +6 | xargs -r rm -f'`

## Pararlo

- `docker compose stop docker_cleanup log_cleanup`
- `docker compose rm -f docker_cleanup log_cleanup`

Si quieres que no arranque nunca, comenta los servicios `docker_cleanup`/`log_cleanup` en `docker-compose.yml`.
