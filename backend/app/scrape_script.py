import json, sys, time, requests, os
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium_stealth import stealth
from bs4 import BeautifulSoup
import cloudscraper
from urllib.parse import urlparse
from app.scraper_graph import ejecutar_scraping_web
from playwright.async_api import async_playwright
from playwright.sync_api import sync_playwright
import asyncio
from app.models import ProductoScrapeado
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from datetime import datetime
from app.database import AsyncSessionLocal
from app.scraping_state import registrar_estado_scraping

import subprocess

def start_flaresolverr():
    try:
        print("[SCRAPER] Lanzando FlareSolverr desde Docker...")
        return subprocess.Popen(["curl", "-X", "POST", "http://flaresolverr:8191/v1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print(f"[SCRAPER] No se pudo iniciar FlareSolverr: {e}")
        return None
    
    


def _precio_y_moneda(texto_precio, proveedor):
    """(precio en EUR, importe original, moneda). El calculo de rentabilidad
    compara con Amazon en euros, asi que lo que no venga en euros se convierte
    aqui y se guarda el original para poder auditarlo. 15 de las tiendas
    configuradas facturan en SEK, GBP, HUF o CZK."""
    txt = str(texto_precio or "")
    if "disponible" in txt.lower():
        return 0.0, None, "EUR"
    bruto = parse_precio(txt)
    try:
        from app.moneda_utils import detectar_moneda, a_euros
    except Exception:
        try:
            from moneda_utils import detectar_moneda, a_euros
        except Exception:
            return bruto, None, "EUR"
    moneda = detectar_moneda(txt, proveedor)
    if moneda == "EUR":
        return bruto, None, "EUR"
    en_euros = a_euros(bruto, moneda)
    if en_euros is None:
        # Sin tipo de cambio no se inventa: 0.0 deja el producto fuera del
        # calculo en vez de colarlo con un importe de otra divisa.
        print(f"[MONEDA] {proveedor}: sin tipo de cambio para {moneda}, precio no convertido")
        return 0.0, bruto, moneda
    return en_euros, bruto, moneda

def _ean_utilizable(valor):
    """Solo deja entrar EAN que identifiquen el producto en Amazon.

    Medido el 2026-10-01: de 116.019 EAN en productos_scrapeados, 43.607 (37,6%)
    tenian el digito de control incorrecto -- 42.881 eran ids de 8 digitos de la
    URL de hornbach.se guardados como EAN-8 -- y 407 eran codigos internos de
    tienda (prefijos 02/04/20-29) que pueden casar con un articulo ajeno.
    """
    try:
        from app.ean_utils import normalizar_ean
    except Exception:
        try:
            from ean_utils import normalizar_ean
        except Exception:
            return (str(valor or "").strip() or None)
    return normalizar_ean(valor)

def parse_precio(precio_str: str) -> float:
    try:
        s = precio_str.replace("€", "").replace("EUR", "").strip()
        # Detectar formato: si hay coma Y punto, el último separador es el decimal
        has_comma = "," in s
        has_dot = "." in s
        if has_comma and has_dot:
            # Ej: "3.909,45" → coma es decimal; "3,909.45" → punto es decimal
            last_comma = s.rfind(",")
            last_dot = s.rfind(".")
            if last_comma > last_dot:
                # coma es separador decimal → eliminar puntos, reemplazar coma por punto
                s = s.replace(".", "").replace(",", ".")
            else:
                # punto es separador decimal → eliminar comas
                s = s.replace(",", "")
        elif has_comma:
            # solo coma: puede ser decimal o miles
            # Si hay exactamente 3 dígitos tras la coma → miles; si no → decimal
            parts = s.split(",")
            if len(parts) == 2 and len(parts[1]) == 3 and parts[1].isdigit():
                s = s.replace(",", "")  # coma de miles
            else:
                s = s.replace(",", ".")  # coma decimal
        elif has_dot:
            # solo punto: puede ser decimal o miles
            parts = s.split(".")
            if len(parts) == 2 and len(parts[1]) == 3 and parts[1].isdigit():
                s = s.replace(".", "")  # punto de miles
            # si no, es decimal: no tocar
        precio_numerico = "".join(c for c in s if c.isdigit() or c == ".")
        # Si quedaron múltiples puntos, eliminar todos salvo el último (fallback)
        if precio_numerico.count(".") > 1:
            partes = precio_numerico.rsplit(".", 1)
            precio_numerico = partes[0].replace(".", "") + "." + partes[1]
        return float(precio_numerico)
    except Exception:
        print(f"[ERROR] No se pudo convertir el precio '{precio_str}' → 0.0")
        return 0.0


def _first_selector_in_context(ctx, selector_or_list):
    if not selector_or_list:
        return None
    if isinstance(selector_or_list, list):
        for sel in selector_or_list:
            try:
                node = ctx.select_one(sel)
                if node is not None:
                    return node
            except Exception:
                continue
        return None
    try:
        return ctx.select_one(str(selector_or_list))
    except Exception:
        return None


def extraer_productos_en_pagina(driver, plan: dict, base_url: str | None = None) -> list[dict]:
    """Extrae productos usando el plan (selectores + apartados) desde el HTML actual.

    Devuelve una lista con: {nombre, precio, imagen, url, proveedor}.
    """
    html = getattr(driver, "page_source", "") or ""
    soup = BeautifulSoup(html, "html.parser")

    selectores = plan.get("selectores") or {}
    apartados = plan.get("apartados") or []
    if isinstance(apartados, str):
        apartados = [apartados]

    contenedores = []
    for sel in apartados:
        try:
            contenedores.extend(soup.select(sel))
        except Exception:
            continue

    # Fallback: si no hay apartados, intentamos en toda la página.
    if not contenedores:
        contenedores = [soup]

    try:
        from app.links_manager import detectar_proveedor_por_url
    except Exception:
        detectar_proveedor_por_url = None

    def proveedor_from_url(u: str) -> str:
        if detectar_proveedor_por_url is not None:
            try:
                p = detectar_proveedor_por_url(u)
                if p:
                    return str(p)
            except Exception:
                pass
        try:
            return urlparse(u).netloc.replace("www.", "")
        except Exception:
            return ""

    productos: list[dict] = []
    for cont in contenedores:
        nombre_node = _first_selector_in_context(cont, selectores.get("nombre"))
        precio_node = _first_selector_in_context(cont, selectores.get("precio"))
        img_node = _first_selector_in_context(cont, selectores.get("imagen"))
        url_node = _first_selector_in_context(cont, selectores.get("url"))

        nombre = (nombre_node.get_text(" ", strip=True) if nombre_node is not None else "").strip()
        precio = (precio_node.get_text(" ", strip=True) if precio_node is not None else "").strip() or "No disponible"

        imagen = ""
        if img_node is not None:
            imagen = (img_node.get("src") or img_node.get("data-src") or img_node.get("data-lazy") or "").strip()

        url_producto = ""
        if url_node is not None:
            url_producto = (url_node.get("href") or "").strip()
            # A veces el selector apunta a un h2 y el link está dentro
            if not url_producto:
                a = url_node.select_one("a[href]")
                if a is not None:
                    url_producto = (a.get("href") or "").strip()
        if base_url and url_producto and not url_producto.startswith("http"):
            try:
                from urllib.parse import urljoin

                url_producto = urljoin(base_url, url_producto)
            except Exception:
                pass

        # Si el nombre está en un <a>, intentar resolver url desde ahí
        if not url_producto and nombre_node is not None:
            try:
                if nombre_node.name == "a":
                    url_producto = (nombre_node.get("href") or "").strip()
                else:
                    a = nombre_node.select_one("a[href]")
                    if a is not None:
                        url_producto = (a.get("href") or "").strip()
                if base_url and url_producto and not url_producto.startswith("http"):
                    from urllib.parse import urljoin

                    url_producto = urljoin(base_url, url_producto)
            except Exception:
                pass

        if not nombre:
            continue

        prov = proveedor_from_url(base_url or url_producto or "")
        productos.append(
            {
                "nombre": nombre,
                "precio": precio,
                "imagen": imagen,
                "url": url_producto or (base_url or ""),
                "proveedor": prov,
            }
        )

    return productos




STATIC_PLAN_PATH = os.path.join(os.path.dirname(__file__), "static_scraping_plans.json")

def cargar_plan_estatico(url):
    try:
        dominio = urlparse(url).netloc.replace("www.", "")
        with open(STATIC_PLAN_PATH, "r", encoding="utf-8") as f:
            planes = json.load(f)
        if dominio in planes:
            print(f"[SCRAPER] Planificación estática encontrada para: {dominio}")
            return planes[dominio]
    except Exception as e:
        print(f"[SCRAPER] Error al cargar planificación estática: {e}")
    return None


# ─── Scripts por dominio (domain_configs) ─────────────────────────────────────
# El worker remoto ya ejecutaba estos scripts; el scraper del servidor solo leia
# static_scraping_plans.json (35 dominios), asi que no podia tocar las otras
# ~490 webs y una misma web se scrapeaba distinto segun quien la cogiera.
# Con esto cualquiera de los dos sirve para cualquier web. Que fuente se usa lo
# decide el panel (app/scraper_fuente.py).

async def cargar_script_dominio(url: str) -> str | None:
    """Script de domain_configs para el dominio de esa URL, o None."""
    try:
        from urllib.parse import urlparse
        from sqlalchemy import select
        from app.models import DomainConfig
    except Exception as exc:
        print(f"[SCRAPER] No se pudo consultar domain_configs: {exc}")
        return None

    dominio = urlparse(url).netloc.replace("www.", "").strip().lower()
    if not dominio:
        return None
    candidatos = [dominio]
    # Tiendas en subdominio: shop.tatino.es -> tatino.es
    partes = dominio.split(".")
    for i in range(1, max(len(partes) - 1, 1)):
        candidatos.append(".".join(partes[i:]))
    try:
        async with AsyncSessionLocal() as sesion:
            for cand in candidatos:
                fila = (await sesion.execute(
                    select(DomainConfig).where(DomainConfig.domain == cand)
                )).scalar_one_or_none()
                if fila is not None and str(fila.scrape_script or "").strip():
                    if cand != dominio:
                        print(f"[SCRAPER] Script de {cand} (dominio padre de {dominio})")
                    else:
                        print(f"[SCRAPER] Script propio encontrado para: {dominio}")
                    return fila.scrape_script
    except Exception as exc:
        print(f"[SCRAPER] Error leyendo domain_configs: {exc}")
    return None



def _limpiar_locks_xvfb_huerfanos() -> None:
    """Borra /tmp/.X<n>-lock de Xvfb que ya no existen (8/11/2026).

    Varios scripts de dominio (decathlon, pccomponentes, mediamarkt.de...) dan por
    buena la pantalla :98 si existe su lock; con un lock huérfano Chrome no abre y el
    script devuelve 0 productos."""
    import glob as _glob
    for lock in _glob.glob("/tmp/.X*-lock"):
        try:
            pid = int(open(lock).read().strip() or "0")
        except Exception:
            continue
        vivo = False
        if pid > 0:
            try:
                os.kill(pid, 0)
                vivo = True
            except ProcessLookupError:
                vivo = False
            except PermissionError:
                vivo = True
        if not vivo:
            n = os.path.basename(lock)[2:-5]
            for f in (lock, f"/tmp/.X11-unix/X{n}"):
                try:
                    os.remove(f)
                except OSError:
                    pass


async def ejecutar_script_dominio(script: str, url: str, timeout: int = 120) -> list[dict] | None:
    """Ejecuta el script en un subproceso y devuelve su lista de productos.

    Mismo contrato que el worker remoto: el script imprime JSON por stdout. Se
    lanza aislado para que un fallo suyo no tumbe el scraper, y con timeout para
    que un Playwright colgado no bloquee la cola.
    """
    import asyncio
    import re as _re
    import subprocess as _sp
    import sys as _sys
    import tempfile as _tf

    try:
        _limpiar_locks_xvfb_huerfanos()
    except Exception:
        pass
    fd, ruta = _tf.mkstemp(suffix=".py", prefix="ks_dom_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(script)
        proc = await asyncio.create_subprocess_exec(
            _sys.executable, ruta, url,
            stdout=_sp.PIPE, stderr=_sp.PIPE,
        )
        try:
            salida, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            print(f"[SCRAPER] El script de dominio agoto los {timeout}s")
            return None
        texto = (salida or b"").decode("utf-8", errors="ignore").strip()
        i = texto.find("[")
        if i < 0:
            msg = (err or b"").decode("utf-8", errors="ignore").strip()[-400:].replace("\n", " | ")
            print(f"[SCRAPER] El script no devolvio JSON. stderr: {msg}")
            return None
        datos = json.loads(texto[i:])
        return datos if isinstance(datos, list) else None
    except Exception as exc:
        print(f"[SCRAPER] Error ejecutando el script de dominio: {exc}")
        return None
    finally:
        try:
            os.remove(ruta)
        except OSError:
            pass

def obtener_html_cloudscraper(url):
    print("[SCRAPER] Intentando obtener HTML con Cloudscraper...")
    try:
        scraper = cloudscraper.create_scraper()
        response = scraper.get(url)
        if response.status_code == 200:
            print("[SCRAPER] Cloudscraper obtuvo respuesta 200")
            response.encoding = 'utf-8'  # Forzar UTF-8 para evitar mojibake en títulos con caracteres especiales
            return response.text
        else:
            print(f"[SCRAPER] Cloudscraper fallo con código {response.status_code}")
            return None
    except Exception as e:
        print(f"[SCRAPER] Error con Cloudscraper: {e}")
        return None

def obtener_html_tor(url):
    print("[SCRAPER] Intentando obtener HTML vía Tor...")
    proxies = {
        'http': 'socks5h://127.0.0.1:9050',
        'https': 'socks5h://127.0.0.1:9050'
    }
    try:
        response = requests.get(url, proxies=proxies, timeout=15)
        if response.status_code == 200:
            print("[SCRAPER] HTML recibido correctamente por Tor")
            response.encoding = 'utf-8'  # Forzar UTF-8 para evitar mojibake
            return response.text
        else:
            print(f"[SCRAPER] Tor devolvió código: {response.status_code}")
            return None
    except Exception as e:
        print(f"[SCRAPER] Error usando Tor: {e}")
        return None

def obtener_selectores_y_plan_con_html(url: str, html: str) -> dict:
    prompt_system = (
        "Eres un extractor experto de selectores de scraping web en formato CSS. "
        "Devuelve únicamente un JSON válido, sin comentarios, sin explicaciones. "
        "Estructura exacta: { 'selectores': {...}, 'scroll': true/false, 'click_mas': '...', 'apartados': [...] }. "
        "No pongas 'scroll', 'click_mas' ni 'apartados' dentro de 'selectores'."
    )
    prompt_user = f"""
    Analiza esta página {url} y responde solo con el JSON siguiente:
    {{
    "selectores": {{"nombre": "...", "precio": "...", "disponibilidad": "..."}},
  "scroll": true/false,
  "     click_mas": "...",
  " apartados": ["...", "..."]
}}  
        Devuélvelo sin explicaciones, solo el JSON.
    HTML:
{html[:6000]}
"""
    try:
        r = requests.post(
            "http://localhost:11434/api/chat",
            json={
                "model": "mistral",
                "stream": False,
                "messages": [
                    {"role": "system", "content": prompt_system},
                    {"role": "user", "content": prompt_user}
                ]
            }
        )
        data = r.json()
        content = data["message"]["content"]
        print("[DEBUG] Respuesta cruda de la IA:", content)

        try:
            plan = json.loads(content)
            if not all(k in plan for k in ["selectores", "scroll", "click_mas", "apartados"]):
                raise ValueError("Plan incompleto o mal estructurado")
            return plan
        except Exception as je:
            print(f"[ERROR] La IA devolvió un JSON inválido o incompleto: {je}")
            with open("error_respuesta_ia.txt", "w", encoding="utf-8") as f:
                f.write(content)
            return {}

    except Exception as e:
        print(f"[ERROR] Fallo al obtener planificación de la IA: {e}")
        return {}

async def extraer_con_playwright(plan):
    productos_en_memoria = []
    productos = []
    productos_en_memoria = []
    productos_en_memoria = []
    productos_en_memoria = []
    with sync_playwright() as p:

        browser = p.chromium.launch(headless=False, slow_mo=100)
        from pathlib import Path

        storage_path = Path("storage_state.json")

        if storage_path.exists():
            context = browser.new_context(storage_state=storage_path.read_text(encoding="utf-8"))
            print("[COOKIES] Sesión cargada desde storage_state.json")
        else:
            context = browser.new_context(
                storage_state=storage_path,
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                locale="es-ES",
                viewport={"width": 1280, "height": 800},
                extra_http_headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,image/apng,*/*;q=0.8",
                    "Accept-Encoding": "gzip, deflate, br",
                    "Accept-Language": "es-ES,es;q=0.9",
                    "Cache-Control": "max-age=0",
                    "Connection": "keep-alive",
                    "Referer": "https://www.fnac.es/",
                    "Sec-Fetch-Dest": "document",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-User": "?1",
                    "Upgrade-Insecure-Requests": "1"
                }
            )
            print("[COOKIES] No hay sesión previa. Se usará una nueva.")
        page = context.new_page()
        page.add_init_script("""
            // Oculta WebDriver
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });

            // Plugins falsos
            Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });

            // Idioma como navegador real
            Object.defineProperty(navigator, 'languages', { get: () => ['es-ES', 'es'] });

            // Plataforma y fabricante como Windows real
            Object.defineProperty(navigator, 'platform', { get: () => 'Win32' });
            Object.defineProperty(navigator, 'vendor', { get: () => 'Google Inc.' });

            // Chrome runtime simulado
            window.chrome = { runtime: {} };

            // Fingerprint WebGL simulado
            const getParameter = WebGLRenderingContext.prototype.getParameter;
            WebGLRenderingContext.prototype.getParameter = function(parameter) {
                if (parameter === 37445) return 'Intel Inc.';
                if (parameter === 37446) return 'Intel Iris OpenGL Engine';
                return getParameter.call(this, parameter);
            };

            // AudioContext fingerprint (opcional)
            const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
            const oscillator = audioCtx.createOscillator();
            oscillator.frequency.value = 440;
            oscillator.start(0);
        """)


        for pagina in plan.get("urls", []):
            print(f"[PLAYWRIGHT] Visitando {pagina}")
            page.goto(pagina, timeout=60000)
            print(f"[PLAYWRIGHT] URL actual: {page.url}")
            print("[PLAYWRIGHT] Esperando a que la página cargue completamente...")

            # Verificación de presencia de precio tras máximo 20 segundos
            precio_selectores = plan["selectores"].get("precio")
            print(f"[VERIFICACIÓN] Buscando selector de precio(s): {precio_selectores}")
            precio_visible = False
            for i in range(20):  # Esperar hasta 20s en intervalos de 1s

                if isinstance(precio_selectores, list):
                    for sel in precio_selectores:
                        if page.query_selector(sel):
                            precio_visible = True
                            print(f"[] Selector de precio detectado: {sel} (tras {i+1} intentos)")
                            break
                else:
                    if page.query_selector(precio_selectores):
                        precio_visible = True
                if precio_visible:
                    print(f"[VERIFICACIÓN] Precio detectado tras {i+1} segundos.")
                    break
                time.sleep(1)

            if not precio_visible:
                print("[] No se detectó ningún precio tras 20 segundos. Saltando página.")
                continue  # Pasar al siguiente enlace del plan
            for _ in range(3):
                page.mouse.wheel(0, 5000)
                time.sleep(1.5)
            print("[PLAYWRIGHT] Espera adicional para que cargue todo el contenido dinámico...")
            time.sleep(5)
            try:
                boton_cookies = page.query_selector("button#onetrust-accept-btn-handler")
                if boton_cookies:
                     print("[PLAYWRIGHT] Aceptando cookies...")
                     boton_cookies.click()
                     time.sleep(2)
            except Exception as e:
                        print(f"[PLAYWRIGHT] No se pudo aceptar cookies: {e}")
            try:
                page.wait_for_load_state("domcontentloaded", timeout=15000)
            except:
                print("[PLAYWRIGHT] Timeout esperando DOMContentLoaded, continuando...")
                time.sleep(3)

            if plan.get("scroll"):
                for _ in range(5):
                    page.mouse.wheel(0, 10000)
                    time.sleep(1.5)

            while True:
                items = await page.query_selector_all(plan["apartados"][0])
                print(f"[PLAYWRIGHT] Contenedores detectados: {len(items)}")
                for item in items:
                    try:
                        nombre = item.query_selector(plan["selectores"]["nombre"]).inner_text().strip()
                    except:
                        nombre = "Desconocido"
                    precio = "No disponible"
                    precios_selectores = plan["selectores"].get("precio")
                    if isinstance(precios_selectores, list):
                        for sel in precios_selectores:
                            try:
                                precio_raw = item.query_selector(sel)
                                if precio_raw:
                                    precio = precio_raw.inner_text().strip()
                                    break
                            except:
                                continue
                    else:
                        try:
                            precio = item.query_selector(precios_selectores).inner_text().strip()
                        except:
                            precio = "No disponible"
                    try:
                        imagen = item.query_selector(plan["selectores"].get("imagen", "img")).get_attribute("src")
                        if imagen and imagen.startswith("//"):
                            imagen = "https:" + imagen
                    except:
                        imagen = "No disponible"
                    try:
                        url_producto = item.query_selector(plan["selectores"].get("url")).get_attribute("href")
                        if url_producto and not url_producto.startswith("http"):
                            from urllib.parse import urlparse
                            dominio = urlparse(url).netloc
                            url_producto = f"https://{dominio}{url_producto}"
                    except:
                        url_producto = "No disponible"

                    productos.append({
                        "nombre": nombre,
                        "precio": precio,
                        "imagen": imagen,
                        "url": url_producto
                    })
                    from urllib.parse import urlparse
                    dominio = urlparse(url_producto).netloc.replace("www.", "")

                    # Guardar en la base de datos
                    productos_en_memoria.append({
                        "nombre": nombre,
                        "precio": precio,
                        "imagen": imagen,
                        "url": url_producto,
                        "proveedor": dominio
                    })
                
                    if len(productos) % 10 == 0:
                        print("[AUTO-GUARDADO] Guardando sesión...")
                        context.storage_state(path=storage_path)
                # Manejo de click_mas: selector definido o autodetectar
                click_selector = plan.get("click_mas")
                next_button = None

                if click_selector:
                    try:
                        next_button = page.query_selector(click_selector)
                    except:
                        pass
                else:
                    # Detección automática: buscar botones comunes
                    for texto in ["Cargar más", "Ver más", "Mostrar más", "Siguiente"]:
                        try:
                            next_button = page.query_selector(f'button:has-text("{texto}")')
                            if next_button:
                                print(f"[PLAYWRIGHT] Botón detectado automáticamente por texto: {texto}")
                                break
                        except:
                            continue
                if next_button:
                    old_url = page.url
                    old_url = page.url
                    print("[PLAYWRIGHT] Clic en botón siguiente...")
                    try:
                        next_button.click()
                        for _ in range(10):  # espera activa max 5 segundos
                            time.sleep(0.5)
                            new_url = page.url
                            if new_url != old_url:
                                break
                        else:
                            print("[PLAYWRIGHT] La URL no ha cambiado tras esperar. Finalizando bucle.")
                            break
                        print(f"[PLAYWRIGHT] Nueva URL tras clic: {new_url}")
                    except Exception as e:
                        print(f"[PLAYWRIGHT] Error al hacer clic en el botón: {e}")
                        break
        context.storage_state(path="storage_state.json")
        print("[COOKIES] Sesión guardada en storage_state.json")
        if productos_en_memoria:
            print(f"[] Se van a guardar {len(productos_en_memoria)} productos uno por uno.")

            from asyncio import new_event_loop, set_event_loop

            async def guardar_todos():
                for p in productos_en_memoria:
                    await guardar_producto_en_db({
                        "nombre": p["nombre"],
                        "precio": p["precio"],
                        "imagen": p["imagen"],
                        "url": p["url"]
                    }, proveedor=p["proveedor"])

            loop = new_event_loop()
            set_event_loop(loop)
            loop.run_until_complete(guardar_todos())
            loop.close()

            print("[DB] Proceso de guardado finalizado correctamente.")
        else:
            print("[] ¡productos_en_memoria está vacío! No hay nada que guardar.")

    return productos

async def ejecutar_scraping(url: str, instrucciones: str):
    dominio = urlparse(url).netloc.replace("www.", "")

    # ── Fuente de scraping: script del dominio o plan estatico ───────────────
    # Lo decide el panel (data/logs/scraper_settings.json). Por defecto "auto":
    # si el dominio tiene script en domain_configs se usa ese, porque esta
    # verificado web por web; si no, se cae al plan estatico de siempre.
    try:
        from app.scraper_fuente import cargar as _cargar_cfg, fuente_para as _fuente_para
    except Exception:
        try:
            from scraper_fuente import cargar as _cargar_cfg, fuente_para as _fuente_para
        except Exception:
            _cargar_cfg = None
            _fuente_para = None

    _fuente = _fuente_para(dominio) if _fuente_para else "plan"
    if _fuente in ("auto", "script"):
        _script = await cargar_script_dominio(url)
        if _script:
            _tope = (_cargar_cfg() or {}).get("timeout_script", 120) if _cargar_cfg else 120
            print(f"[SCRAPER] Fuente '{_fuente}': ejecutando el script de {dominio}")
            _prods = await ejecutar_script_dominio(_script, url, timeout=_tope)
            if _prods:
                _ts = datetime.utcnow()
                _validos = 0
                for _pr in _prods:
                    if not isinstance(_pr, dict):
                        continue
                    _nom = str(_pr.get("nombre", "") or "").strip()
                    _pre = str(_pr.get("precio", "") or "").strip()
                    _lnk = str(_pr.get("url", "") or "").strip()
                    if not (_nom and _pre and _lnk.startswith("http")):
                        continue
                    await guardar_producto_en_db(
                        {
                            "nombre": _nom,
                            "precio": _pre,
                            "imagen": str(_pr.get("imagen", "") or ""),
                            "url": _lnk,
                            "ean": _pr.get("ean", ""),
                        },
                        proveedor=dominio,
                        fecha_scraping=_ts,
                    )
                    _validos += 1
                print(f"[SCRAPER] {_validos} productos guardados vía script de dominio")
                return {"productos": _prods, "fuente": "script", "guardados": _validos}
            print(f"[SCRAPER] El script de {dominio} no devolvio productos")
            if _fuente == "script":
                return {"error": f"El script de {dominio} no devolvio productos", "fuente": "script"}
        elif _fuente == "script":
            return {"error": f"No hay script en domain_configs para {dominio}", "fuente": "script"}

    plan = cargar_plan_estatico(url)

    if dominio == "carrefour.es":
        if not plan:
            return {"error": "No hay plan estático para Carrefour"}
        print("[SCRAPER] Usando Playwright para Carrefour")
        return await ejecutar_scraping_una_pagina(url, instrucciones)

    print("[SCRAPER] Iniciando FlareSolverr...")
    flaresolverr_proc = start_flaresolverr()
    print("[SCRAPER] FlareSolverr iniciado.")

    options = uc.ChromeOptions()
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--start-maximized")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
    options.headless = False
    options.binary_location = "/usr/bin/google-chrome"
    # 8/11/2026: uc descarga el ChromeDriver más nuevo (v157) y no casa con el Chrome
    # instalado (v147) -> "session not created". Se fija a la versión mayor instalada.
    _chrome_major = None
    try:
        import re as _re, subprocess as _sp
        _v = _sp.run(["/usr/bin/google-chrome", "--version"], capture_output=True, text=True, timeout=15).stdout
        _m = _re.search(r"(\d+)\.", _v)
        _chrome_major = int(_m.group(1)) if _m else None
    except Exception:
        _chrome_major = None
    # Varios scrapers en paralelo se pisaban el driver parcheado de uc; se crea de uno
    # en uno con un candado de fichero (user_multi_procs de uc 3.5.5 falla sin caché).
    import fcntl as _fcntl
    with open("/tmp/ks_uc_driver.lock", "w") as _lk:
        _fcntl.flock(_lk, _fcntl.LOCK_EX)
        try:
            # Carpeta del driver propia por proceso: uc borra su binario al cerrar y,
            # compartido, mataba (segfault) el Chrome de otro scraper. 8/11/2026.
            try:
                from undetected_chromedriver.patcher import Patcher as _UcPatcher
                _UcPatcher.data_path = f"/tmp/uc_driver_{os.getpid()}"
                os.makedirs(_UcPatcher.data_path, exist_ok=True)
            except Exception:
                pass
            driver = uc.Chrome(options=options, version_main=_chrome_major)
        finally:
            _fcntl.flock(_lk, _fcntl.LOCK_UN)

    try:
        stealth(driver,
                languages=["es-ES", "es"],
                vendor="Google Inc.",
                platform="Win32",
                webgl_vendor="Intel Inc.",
                renderer="Intel Iris OpenGL Engine",
                fix_hairline=True)

        print("[SCRAPER] Abriendo página en navegador UC...")
        driver.get(url)
        time.sleep(50)

        html = driver.page_source
        print("[DEBUG] HTML enviado a la IA (recortado):\n", html[:2000])

        if "challenge" in html or "verificación" in html.lower():
            print("[ERROR] Bloqueo detectado en Selenium. Intentando Cloudscraper...")
            html = obtener_html_cloudscraper(url)
            if html:
                plan = plan or obtener_selectores_y_plan_con_html(url, html)
                if plan:
                    return ejecutar_scraping_web(url, instrucciones)
                else:
                    return {"error": "Cloudscraper no generó plan"}

            print("[ERROR] Cloudscraper falló. Probando Tor...")
            html = obtener_html_tor(url)
            if html:
                plan = plan or obtener_selectores_y_plan_con_html(url, html)
                if plan:
                    return ejecutar_scraping_web(url, instrucciones)
                else:
                    return {"error": "Tor no generó plan"}

            print("[ERROR] Todos los métodos fallaron. Usando scraper alternativo.")
            return ejecutar_scraping_web(url, instrucciones)

        plan = plan or obtener_selectores_y_plan_con_html(url, html)
        if not plan or "selectores" not in plan:
            return {"error": "No se pudo obtener planificación de la IA"}

        print("[DEBUG] Plan de scraping:", json.dumps(plan, indent=2))
        productos = []
        urls = plan.get("urls") or [url]
        for pagina in urls:
            print(f"[SCRAPER] Visitando página del plan: {pagina}")
            driver.get(pagina)
            time.sleep(3)
            productos.extend(extraer_productos_en_pagina(driver, plan, base_url=pagina))

        print(f"[LOG] Total de productos recopilados: {len(productos)}")
        return {"productos": productos, "fuente": "selenium_uc"}

    except Exception as e:
        print(f"[ERROR] Fallo en scraping: {str(e)}")
        # En modo worker remoto (HTTP) no siempre hay BD disponible.
        if os.getenv("KS_REMOTE_WORKER", "0").strip().lower() not in {"1", "true", "yes", "y"}:
            try:
                await registrar_estado_scraping(url=url, estado="fallido", error=str(e))
            except Exception:
                pass
        return {"error": str(e), "url": url}

    finally:
        driver.quit()
        if flaresolverr_proc:
            flaresolverr_proc.terminate()
            print("[SCRAPER] FlareSolverr detenido.")

if __name__ == "__main__":
    import asyncio

    if len(sys.argv) < 3:
        print(json.dumps({"error": "URL e instrucciones requeridas"}))
    else:
        url = sys.argv[1]
        instrucciones = sys.argv[2]

        async def run():
            resultado = await ejecutar_scraping(url, instrucciones)
            print(json.dumps(resultado, indent=2))

        asyncio.run(run())
async def ejecutar_scraping_una_pagina(url: str, instrucciones: str):
    productos_en_memoria = []
    from urllib.parse import urlparse
    from playwright.async_api import async_playwright

    plan = cargar_plan_estatico(url)
    if not plan or "selectores" not in plan or "apartados" not in plan:
        return {"error": "No hay plan válido para esta URL"}

    productos = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=100)
        page = await browser.new_page()
        print(f"[SCRAPER] Abriendo página: {url}")
        await page.goto(url, timeout=60000)
        await page.wait_for_load_state("domcontentloaded")
        time.sleep(1.5)

        # Simulación de scroll irregular
        for i in range(6):
            scroll_y = 200 + (i * 100)
            await page.mouse.wheel(0, scroll_y)
            print(f"[SIMULACIÓN] Scroll hacia abajo {scroll_y}px")
            time.sleep(1.2)

        # Simular pequeños movimientos del ratón
        for _ in range(5):
            x = 200 + (_ * 20)
            y = 300 + (_ * 15)
            await page.mouse.move(x, y)
            print(f"[SIMULACIÓN] Movimiento del ratón a ({x}, {y})")
            time.sleep(0.5)

        # Clic en zona segura (no enlaces)
        try:
            print("[SIMULACIÓN] Clic en zona aleatoria segura")
            await page.mouse.click(50, 150)
            time.sleep(0.8)
        except:
            pass

        # Simular pulsación de tecla hacia abajo
        try:
            await page.keyboard.press("ArrowDown")
            await page.keyboard.press("ArrowDown")
            await page.keyboard.press("ArrowUp")
            print("[SIMULACIÓN] Pulsaciones de flechas simuladas")
            time.sleep(1)
        except:
            pass
        import random
        for _ in range(5):
            x, y = random.randint(100, 800), random.randint(100, 600)
            await page.mouse.move(x, y)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=10000)
            print("[SCRAPER] DOM cargado.")
        except:
            print("[SCRAPER] Timeout esperando DOMContentLoaded.")

        # Aceptar cookies
        try:
            btn = await page.query_selector("button#onetrust-accept-btn-handler")
            if btn:
                print("[SCRAPER] Aceptando cookies.")
                await btn.click()
                time.sleep(1.5)
        except:
            print("[SCRAPER] No se detectó botón de cookies.")
        
        time.sleep(random.uniform(0.5, 1.2))

        # Scroll adicional
        precio_selectores = plan["selectores"].get("precio")
        print(f"[VERIFICACIÓN] Buscando selector de precio(s): {precio_selectores}")
        precio_visible = False

        for i in range(20):  # Hasta 20 segundos
            if isinstance(precio_selectores, list):
                for sel in precio_selectores:
                    if await page.query_selector(sel):
                        precio_visible = True
                        print(f"[] Selector de precio detectado: {sel} (tras {i+1} intentos)")
                        break
            else:
                if page.query_selector(precio_selectores):
                    precio_visible = True
                    print(f"[] Selector de precio detectado: {precio_selectores} (tras {i+1} intentos)")

            if precio_visible:
                print(f"[VERIFICACIÓN] Precio detectado tras {i+1} segundos.")
                break
            time.sleep(1)

        if not precio_visible:
            print("[] No se detectó ningún precio tras 20 segundos. Cancelando scraping.")
            await browser.close()
            return {"productos": [], "fuente": "playwright", "url": url}

        # Scroll adicional
        print("[SCRAPER] Haciendo scroll para cargar contenido dinámico.")
        if plan.get("scroll", False):
            print("[SCRAPER] Bajando lentamente...")
            for i in range(10):
                await page.mouse.wheel(0, 500) # Scroll más suave
                print(f"[SCROLL ↓] Paso {i+1}")
                time.sleep(1.2)
            time.sleep(2)
        print("[SCRAPER] Scroll completo.")

            #print("[SCRAPER] Subiendo lentamente...")
            #for i in range(10):
                #page.mouse.wheel(0, -500)
                #print(f"[SCROLL ↑] Paso {i+1}")
                #time.sleep(1.2)
            #time.sleep(2)
        print("[SCRAPER] Scroll completo.")
        
        # Tiempo extra de seguridad
        
        print("[SCRAPER] Esperando tiempo adicional por seguridad...")
        time.sleep(1.5)

        # Verificación de presencia de precio antes de continuar
        precio_selectores = plan["selectores"].get("precio")
        print(f"[VERIFICACIÓN] Buscando selector de precio(s): {precio_selectores}")
        precio_visible = False

        for i in range(20):  # Hasta 20 segundos
            if isinstance(precio_selectores, list):
                for sel in precio_selectores:
                    if await page.query_selector(sel):
                        precio_visible = True
                        print(f"[] Selector de precio detectado: {sel} (tras {i+1} intentos)")
                        break
            else:
                if page.query_selector(precio_selectores):
                    precio_visible = True
                    print(f"[] Selector de precio detectado: {precio_selectores} (tras {i+1} intentos)")

            if precio_visible:
                print(f"[VERIFICACIÓN] Precio detectado tras {i+1} segundos.")
                break
            else:
                if page.query_selector(precio_selectores):
                    precio_visible = True
                    print(f"[] Selector de precio detectado: {precio_selectores} (tras {i+1} intentos)")
            if precio_visible:
                print(f"[VERIFICACIÓN] Precio detectado tras {i+1} segundos.")
                break
            time.sleep(1)

        if not precio_visible:
            print("[] No se detectó ningún precio tras 20 segundos. Cancelando scraping.")
            browser.close()
            return {"productos": [], "fuente": "playwright", "url": url}

        # Extraer productos
        items = await page.query_selector_all(plan["apartados"][0])
        print(f"[SCRAPER] Contenedores encontrados: {len(items)}")

        print(f"[SCRAPER] Contenedores encontrados: {len(items)}")

        from urllib.parse import urlparse
        # Importar la función para detectar proveedor
        from app.links_manager import detectar_proveedor_por_url

        for item in items:
            try:
                nombre_element = await item.query_selector(plan["selectores"]["nombre"])
                nombre = await nombre_element.inner_text() if nombre_element else "Desconocido"
            except:
                nombre = "Desconocido"

            precio = "No disponible"
            precios_selectores = plan["selectores"].get("precio")
            if isinstance(precios_selectores, list):
                for sel in precios_selectores:
                    try:
                        precio_raw = await item.query_selector(sel)
                        if precio_raw:
                            precio = await precio_raw.inner_text()
                            break
                    except:
                        continue
            else:
                try:
                    precio_element = await item.query_selector(precios_selectores)
                    precio = await precio_element.inner_text() if precio_element else "No disponible"
                except:
                    precio = "No disponible"
            try:
                imagen_element = await item.query_selector(plan["selectores"].get("imagen", "img"))
                imagen = await imagen_element.get_attribute("src") if imagen_element else "No disponible"
                if imagen and imagen.startswith("//"):
                    imagen = "https:" + imagen
            except:
                imagen = "No disponible"

            try:
                url_element = await item.query_selector(plan["selectores"].get("url"))
                url_producto = await url_element.get_attribute("href") if url_element else "No disponible"
                if url_producto and not url_producto.startswith("http"):
                    dominio = urlparse(url).netloc
                    url_producto = f"https://{dominio}{url_producto}"
            except:
                url_producto = "No disponible"

            productos.append({
                "nombre": nombre,
                "precio": precio,
                "imagen": imagen,
                "url": url_producto
            })
            from urllib.parse import urlparse
            
            # Detectar el proveedor usando la función de links_manager
            proveedor_detectado = detectar_proveedor_por_url(url) or urlparse(url).netloc.replace("www.", "")
            
            productos_en_memoria.append({
                "nombre": nombre,
                "precio": precio,
                "imagen": imagen,
                "url": url_producto,
                "proveedor": proveedor_detectado
            })
            

        browser.close()
    if productos_en_memoria:
        print(f"[] Se van a guardar {len(productos_en_memoria)} productos uno por uno.")
        import asyncio

        async def guardar_todos():
            for p in productos_en_memoria:
                await guardar_producto_en_db({
                    "nombre": p["nombre"],
                    "precio": p["precio"],
                    "imagen": p["imagen"],
                    "url": p["url"]
                }, proveedor=p["proveedor"])

        import asyncio
        loop = asyncio.get_event_loop()
        if loop.is_running():
            task = loop.create_task(guardar_todos())
            await asyncio.sleep(0.1)  # pequeña pausa para evitar colisiones
        else:
            loop.run_until_complete(guardar_todos())
        
        print("[DB] Proceso de guardado finalizado correctamente.")
    else:
        print("[] productos_en_memoria está vacío. No se guardó nada.")

    return {"productos": productos, "fuente": "playwright", "url": url}
async def guardar_producto_en_db(
    producto: dict,
    proveedor: str = "",
    *,
    fecha_scraping: datetime | None = None,
):
    print(f"[DEBUG] Intentando guardar: {producto['nombre']} | {producto['url']}")
    async with AsyncSessionLocal() as session:
        try:
            ts = fecha_scraping or datetime.utcnow()
            stmt = select(ProductoScrapeado).where(ProductoScrapeado.url_proveedor == producto["url"])
            result = await session.execute(stmt)
            existente = result.scalars().first()

            if existente:
                actualizado = False

                if "disponible" in producto["precio"].lower():
                    nuevo_precio = 0.0
                else:
                    nuevo_precio = parse_precio(producto["precio"])
                if (
                    existente.nombre != producto["nombre"]
                    or existente.imagen_url != producto["imagen"]
                    or existente.precio_proveedor != nuevo_precio
                ):
                    print(f"[] Producto existente pero con cambios. Actualizando: {producto['nombre']}")
                    existente.nombre = producto["nombre"]
                    existente.imagen_url = producto["imagen"]
                    existente.precio_proveedor = nuevo_precio
                    existente.fecha_scraping = ts
                    actualizado = True

                # Actualizar EAN si ahora lo tenemos y antes no
                nuevo_ean = (producto.get("ean") or "").strip() or None
                if nuevo_ean and not existente.ean:
                    existente.ean = nuevo_ean
                    actualizado = True

                if actualizado:
                    await session.commit()
                    print(f"[] Producto actualizado: {producto['nombre']}")
                else:
                    print(f"[SKIP] Producto ya estaba actualizado: {producto['nombre']}")
                return

            # Evitar duplicados por nombre: si ya existe uno con URL más directa, no insertar
            stmt_dup = select(ProductoScrapeado).where(
                ProductoScrapeado.proveedor == proveedor,
                ProductoScrapeado.nombre == producto["nombre"],
            )
            res_dup = await session.execute(stmt_dup)
            existente_dup = res_dup.scalars().first()
            if existente_dup:
                # Si la URL existente es más directa (sin parámetros de página/categoría), no insertar
                url_nueva = producto["url"]
                url_exist = existente_dup.url_proveedor or ""
                nueva_es_directa = "?" not in url_nueva and "/page" not in url_nueva
                exist_es_directa = "?" not in url_exist and "/page" not in url_exist
                if exist_es_directa or not nueva_es_directa:
                    print(f"[SKIP] Producto duplicado por nombre, ya existe: {producto['nombre']}")
                    return
                # La nueva URL es más directa: actualizar la URL
                existente_dup.url_proveedor = url_nueva
                existente_dup.imagen_url = producto["imagen"]
                _p_eur, _p_orig, _mon = _precio_y_moneda(producto["precio"], proveedor)
                existente_dup.precio_proveedor = _p_eur
                existente_dup.precio_original = _p_orig
                existente_dup.moneda = _mon
                existente_dup.fecha_scraping = ts
                await session.commit()
                print(f"[] URL actualizada a directa: {producto['nombre']}")
                return

            print(f"[DEBUG] Guardando en DB: {producto}")
            _precio_eur, _precio_orig, _moneda = _precio_y_moneda(producto["precio"], proveedor)
            nuevo = ProductoScrapeado(
                nombre=producto["nombre"],
                imagen_url=producto["imagen"],
                url_proveedor=producto["url"],
                precio_proveedor=_precio_eur,
                precio_original=_precio_orig,
                moneda=_moneda,
                proveedor=proveedor,
                fecha_scraping=ts,
                created_at=ts,
                ean=_ean_utilizable(producto.get("ean")),
            )

            session.add(nuevo)
            await session.commit()
            print(f"[] Producto guardado: {producto['nombre']}")

        except Exception as e:
            print("[ERROR DB]", e)
            await session.rollback()  # Rollback obligatorio en caso de error
