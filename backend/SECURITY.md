# Seguridad (Backend + Nginx)

Este proyecto puede funcionar en local sin Nginx (frontend estático + backend directo) o publicado detrás de Nginx (HTTPS + proxy `/api/`).

Este documento resume las medidas básicas implementadas y las variables de entorno para endurecer en producción.

## Medidas implementadas

En el backend (FastAPI):

- **Security headers** (anti clickjacking, nosniff, etc.)
- **CORS** por defecto restringido a `localhost/127.0.0.1`
- **Límite de tamaño de request** (evita payloads enormes)
- **Rate-limit de login** (anti fuerza-bruta) en:
  - `POST /auth/bearer/login`
  - `POST /auth/cookie/login`
- **Trusted Hosts** opcional (defensa ante Host header attacks)

## Variables de entorno

Se configuran en `backend/.env` (o variables del sistema) y afectan al backend.

### CORS

- `KS_CORS_ALLOW_ORIGINS` (CSV)
  - Ej: `KS_CORS_ALLOW_ORIGINS=https://tu-dominio.com,https://www.tu-dominio.com`
- `KS_CORS_ALLOW_ORIGIN_REGEX`
  - Si no se define nada, el default permite solo localhost:
  - `^https?://(localhost|127\.0\.0\.1)(:\d+)?$`

### Trusted Hosts (recomendado en producción)

- `KS_ALLOWED_HOSTS` (CSV)
  - Si no se define, **no** se activa el middleware.
  - En producción, pon tu dominio/IP:
  - Ej: `KS_ALLOWED_HOSTS=tu-dominio.com,www.tu-dominio.com,IP_PUBLICA,IP_LAN`

### Rate limit login

- `KS_LOGIN_RL_WINDOW_SEC` (default 300)
- `KS_LOGIN_RL_MAX` (default 10)

Ejemplo: 10 intentos cada 5 minutos por IP.

### Tamaño máximo de petición

- `KS_MAX_REQUEST_BYTES` (default 1048576)

### Proxy headers (Nginx)

El rate-limit usa la IP real solo si:

- `KS_TRUST_PROXY_HEADERS=1`
- y el backend recibe la conexión desde `127.0.0.1/::1` (Nginx en el mismo host)

Así evitas que cualquiera por Internet pueda falsificar `X-Forwarded-For`.

### Cookies (si usas auth/cookie)

- `KS_COOKIE_SECURE=1` (recomendado con HTTPS)
- `KS_COOKIE_SAMESITE` (default `lax`)

## Recomendaciones de despliegue

- Publica solo Nginx al exterior (443/HTTPS) y deja el backend accesible solo desde el host o la red interna.
- Activa `KS_ALLOWED_HOSTS` y fija CORS a tu dominio si necesitas CORS.
- Si expones el backend directamente a Internet, no confíes en `X-Forwarded-*`.
