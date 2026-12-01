<p align="center"><img src="docs/cover.png" alt="Open Profit" width="100%"></p>

# Open Profit

SaaS para vendedores de Amazon: rastrea tiendas online, empareja cada producto con su ficha en 10 mercados europeos de Amazon y te dice cuáles dejan beneficio vendiendo por FBA o FBM, con contabilidad y panel de administración incluidos.

![Licencia MIT](https://img.shields.io/badge/licencia-MIT-38bdf8)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab)
![FastAPI](https://img.shields.io/badge/FastAPI-0.116-009688)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15-336791)
![Estado](https://img.shields.io/badge/estado-en%20producci%C3%B3n-22c55e)

## Qué hace

- **Buscador de productos rentables**: compara el precio de cada producto de proveedor con su precio en Amazon (ES, DE, FR, IT, UK, NL, PL, SE, BE y TR) y filtra por región, proveedor, ROI, beneficio y ventas estimadas.
- **Calculadoras FBA y FBM**: comisión por referencia con mínimo, tarifa de logística FBA según tamaño y peso, coste de envío propio, ROI y margen; el mismo cálculo en backend y en la web pública.
- **Estimación de ventas**: convierte el BSR en ventas al mes con tablas por mercado y categoría, autocalibradas con el distintivo de compras de Amazon y con correcciones del usuario.
- **Inventario y vigilancia**: listas FBA/FBM por usuario, comprobación diaria de precios y disponibilidad en cada mercado, avisos cuando baja el precio o se agota.
- **Contabilidad para vendedores**: liquidaciones de Amazon, gastos con IVA, saldo pendiente, copias diarias automáticas y facturas en PDF.
- **Scraping distribuido**: un worker en Docker o Windows (Playwright, Chrome real o Scrapling) pide trabajo al servidor, reporta resultados con recibos idempotentes y guarda en cola local si se cae la red. El panel de administración reparte la carga por demanda.

## Capturas

Todas salen del modo demo (`docker compose up`) con datos inventados.

| Buscador | Vista de una comparación |
|---|---|
| ![Buscador](docs/screenshots/01-buscador.png) | ![Comparación](docs/screenshots/02-comparacion.png) |

| Inventario FBA | Contabilidad |
|---|---|
| ![FBA](docs/screenshots/03-fba.png) | ![Contabilidad](docs/screenshots/04-contabilidad.png) |

| Web pública: calculadora FBA | Web pública: portada |
|---|---|
| ![Calculadora](docs/screenshots/05-calculadora-fba.png) | ![Portada](docs/screenshots/06-landing.png) |

| Panel admin: productos por tienda | Panel admin: métricas de negocio |
|---|---|
| ![Webs](docs/screenshots/07-panel-webs.png) | ![CEO](docs/screenshots/08-panel-ceo.png) |

## Arquitectura

```mermaid
flowchart LR
  subgraph Clientes
    W[Web y app<br/>frontend/prueba]
    P[Panel admin<br/>frontend/backend-panel]
    X[Extensión de Chrome]
  end
  W -- /api --> B
  P -- proxy --> B
  X --> B
  B[Backend FastAPI<br/>auth, rentabilidad, listas,<br/>contabilidad, API pública] --> DB[(PostgreSQL)]
  B -- trabajos y comandos --> K[Workers distribuidos<br/>Docker / Windows]
  K -- heartbeat y resultados --> B
  K -- Playwright / Chrome --> T[Tiendas online]
  K -- Playwright --> A[Amazon x10 mercados]
  B --- M[Modelo semántico<br/>sentence-transformers]
```

- **Backend** (`backend/app`): FastAPI asíncrono con SQLAlchemy 2 y asyncpg. Usuarios con fastapi-users (JWT y cookie, login por correo o usuario), roles y planes, middlewares de seguridad (cabeceras, límite de tamaño, rate limit de login, hosts de confianza). Unas 32.000 líneas de Python.
- **Emparejado de productos**: prefiltro por texto (SequenceMatcher, EAN, reglas de palabras) y decisión final con un modelo `sentence-transformers` ajustado con pares de productos (`backend/modelo_matching`).
- **Workers** (`distributed-worker`): runtime independiente del backend; se autentica con una clave por dispositivo, recibe comandos (modo, concurrencia, orden de URLs, actualización de su propio código) y sube resultados por lotes.
- **Frontend** (`frontend/prueba`): HTML y JavaScript sin framework, servido como estático con un proxy `/api` hacia el backend. **Panel admin** (`frontend/backend-panel`): 14 pestañas de monitorización, usuarios, planes, cupones, copias de seguridad y logs.

## Tecnologías

- Python 3, FastAPI, SQLAlchemy 2 (async), asyncpg, Alembic, fastapi-users, Pydantic
- PostgreSQL 15
- Playwright, Patchright/Scrapling, Selenium (tiendas difíciles), FlareSolverr
- sentence-transformers y PyTorch (CPU) para el emparejado de productos
- WeasyPrint para facturas en PDF
- HTML, CSS y JavaScript sin framework; Chart.js
- Docker y Docker Compose; PowerShell para el worker nativo de Windows
- pytest

## Puesta en marcha

### Modo demo (recomendado para verlo)

Requisitos: Docker con Docker Compose.

```bash
git clone https://github.com/pau-olive/open-profit.git
cd open-profit
docker compose up --build
```

La primera vez tarda un par de minutos en construir la imagen. Después:

| Qué | URL | Usuario | Contraseña |
|---|---|---|---|
| Web y app del vendedor | http://localhost:8080 | `demo` | `demo-open-profit` |
| Panel de administración | http://localhost:8765 | `admin` | `admin-open-profit` |

En la web entra en **Acceder al panel** (o directamente en http://localhost:8080/login.html). Si esos puertos están ocupados: `OP_WEB_PORT=9080 OP_PANEL_PORT=9765 docker compose up --build`.

El modo demo (`KS_DEMO_MODE=1`) usa una imagen ligera sin PyTorch ni navegadores, crea al arrancar 18 productos, tiendas, ASIN, precios por mercado, historiales, listas, contabilidad, workers y métricas inventados, y no lanza ningún scraper. Las tiendas usan dominios `.example`, que no existen. Para empezar de cero: `docker compose down -v`.

### Tests

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-demo.txt pytest
python -m pytest -q
```

### Instalación completa (producción)

1. Copia `.env.example` a `backend/.env` y rellena `DATABASE_URL`, `SECRET_KEY` y, si quieres correo, los datos SMTP.
2. Instala `backend/requirements.txt` (incluye PyTorch CPU y los navegadores) o construye `backend/Dockerfile`.
3. Entrena o copia el modelo de emparejado en `backend/modelo_matching/product-matcher-mpnet` (`finetune_products.py` parte de `dataset.jsonl`).
4. Crea el primer administrador: `python scripts/create_admin.py --email tu@correo.com`.
5. Arranca `uvicorn app.main:app`, sirve `frontend/prueba` detrás de un proxy que mande `/api/` al backend y registra workers desde el panel (ver `distributed-worker/README.md`).

## Uso

- **Buscar productos**: en el Buscador elige región y proveedor y pulsa **Buscar**. Cada tarjeta muestra el producto en la tienda y en Amazon, la bandera de cada mercado donde está a la venta, el desglose FBM/FBA y las ventas estimadas.
- **Pasar a inventario**: desde una comparación, **FBA** o **FBM** la mueve a tu lista, donde puedes activar la vigilancia diaria de precios.
- **Contabilidad**: añade ingresos, gastos y ventas por liquidación y mercado; el resumen calcula saldo disponible, pendiente de Amazon e IVA.
- **API pública** (planes de pago): crea una clave `pk_...` en tu cuenta y consulta `GET /api/v1/productos`.

```bash
# Ejemplo con el modo demo en marcha
TOKEN=$(curl -s -X POST http://localhost:8080/api/auth/bearer/login \
  -d 'username=demo&password=demo-open-profit' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
curl -s "http://localhost:8080/api/comparaciones-rentables?limite=2" -H "Authorization: Bearer $TOKEN"
```

## Estructura del repositorio

```
backend/
  app/                  FastAPI: main.py, models.py, auth, seguridad, scrapers, rentabilidad, ventas
    routers/            Endpoints REST por dominio (cuenta, contabilidad, facturas, workers, API keys...)
    demo_seed.py        Datos inventados del modo demo
  alembic/              Migraciones
  modelo_matching/      Modelo semántico de emparejado y su entrenamiento
  scrapers_tiendas/     Scrapers específicos de algunas tiendas
  tests/                Pruebas de la lógica de cálculo
  Dockerfile            Imagen completa (navegadores + PyTorch)
  Dockerfile.demo       Imagen ligera del modo demo
distributed-worker/     Worker remoto (Docker o Windows nativo) y validador de selectores
frontend/
  prueba/               Web pública y app del vendedor (HTML + JS)
  backend-panel/        Panel de administración
  chrome-extension/     Extensión que analiza la rentabilidad mientras navegas por una tienda
docker-compose.yml      Stack del modo demo
docs/                   Portada y capturas
```

## Decisiones técnicas

- **Workers que piden trabajo en vez de recibirlo.** El scraping pesado se hace en PCs con IP residencial; el servidor solo reparte. Los workers se autentican con una clave por dispositivo (solo se guarda el hash), reciben comandos con *lease* para que dos no hagan lo mismo, y los resultados llevan un identificador de recibo para que un reintento no duplique datos. Si se cae la red, guardan en una cola local y la vacían al volver.
- **Emparejado en dos fases.** Comparar cada producto con decenas de resultados de Amazon con un modelo es caro; primero un prefiltro barato (similitud de texto, EAN, palabras obligatorias o prohibidas) descarta la mayoría, y solo los que pasan van al modelo `sentence-transformers` ajustado con pares reales de productos.
- **Rentabilidad determinista y compartida.** `rentabilidad_calculator.py` es una función pura (comisión con mínimo, tarifa FBA por tamaño y peso, ROI mínimo y beneficio mínimo) y el frontend replica la misma fórmula, así el número que ve el usuario al cambiar un precio coincide con el que guardó el backend.
- **Ventas estimadas por BSR con calibración.** No hay API gratuita de ventas, así que se usan tablas BSR a ventas por mercado y categoría, corregidas con el distintivo "más de N comprados" de Amazon y con los datos que introduce el propio vendedor; la interfaz enseña un rango y la confianza, no un número falso.
- **Modo demo de verdad.** Con `KS_DEMO_MODE=1` el mismo backend arranca sin PyTorch ni navegadores (comparador sustituido por similitud de texto) y se siembra con datos inventados, para poder enseñarlo sin claves ni scraping.

## Estado y siguientes pasos

Funciona en producción en open-profit.com; este repositorio es una copia limpia del código, sin datos, modelos entrenados ni historial.

Pendiente:

- `main.py` tiene unas 6.000 líneas: hay que repartirlo en routers como el resto.
- La cobertura de tests es baja (solo lógica de cálculo); faltan tests de API contra una base de datos de pruebas.
- Las migraciones de Alembic están por detrás de los modelos; hoy las tablas se crean con `create_all` al arrancar.
- Algunos botones de solo icono de la interfaz siguen usando emojis; los textos ya no.
- El modo demo no ejecuta el scraping ni el modelo semántico: para eso hace falta la instalación completa.

## Licencia

MIT. Ver [LICENSE](LICENSE).

## Autor

Pau Olivé - https://pau-olive.github.io - https://github.com/pau-olive
