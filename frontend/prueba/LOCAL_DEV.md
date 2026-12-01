# Frontend en local (sin Nginx)

Nginx se usa solo para HTTPS/dominio (publicación). Para el día a día puedes levantar solo el backend en Docker y servir el frontend con un servidor estático cualquiera.

## 1) Backend (Docker)

Desde `backend/`:
- `docker compose up -d kingstar_postgres backend`

Comprueba:
- `http://127.0.0.1:<KS_BACKEND_PORT>/docs` (por defecto 8000)

## 2) Frontend (sin Nginx)

Opción A (Python):
- `cd frontend/prueba`
- `python -m http.server 5500`
- Abrir: `http://127.0.0.1:5500/index.html`

Opción B (VS Code Live Server):
- Servir `frontend/prueba/index.html`

## Cómo funciona el backend URL

El frontend normalmente usa `/api` cuando hay Nginx (mismo origen).

Cuando NO hay Nginx, `auth.js` autodetecta que `/api/openapi.json` no existe y cambia automáticamente a:
- `http://127.0.0.1:<KS_BACKEND_PORT>`

El puerto lo puedes mantener sincronizado desde Ajustes → Panel → Debug:
- `Puertos Docker (host) → Backend API`

Si quieres forzar manualmente, en Ajustes → Panel → Debug puedes usar `Backend URL (solo UI)`.
