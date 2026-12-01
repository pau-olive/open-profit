"""
Envío de emails transaccionales de OpenProfit vía SMTP Ionos.
Cada función recibe los datos necesarios y envía el email directamente.
"""
import asyncio
import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional

from app.config import settings

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────
# CSS / variables compartidas
# ──────────────────────────────────────────────
_GREEN = "#1a7043"
_GREEN_DARK = "#155535"
_ACCENT = "#6c63ff"

_BASE_CSS = """
body{margin:0;padding:0;background:#f4f6f9;font-family:'Segoe UI',Arial,sans-serif;color:#222}
.wrap{max-width:580px;margin:32px auto;background:#fff;border-radius:14px;overflow:hidden;box-shadow:0 4px 24px rgba(0,0,0,.10)}
.header{background:linear-gradient(135deg,{GREEN} 0%,{GREEN_DARK} 100%);padding:28px 32px;text-align:center}
.header img{width:36px;height:36px;border-radius:8px;vertical-align:middle;margin-right:8px}
.header h1{color:#fff;font-size:1.35rem;margin:8px 0 0;letter-spacing:-.3px}
.header .sub{color:rgba(255,255,255,.75);font-size:.82rem;margin:4px 0 0}
.body{padding:28px 32px}
.alert-box{border-radius:10px;padding:16px 18px;margin-bottom:20px}
.alert-box.critical{background:#fff3f3;border-left:4px solid #e53e3e}
.alert-box.warning{background:#fffbeb;border-left:4px solid #d69e2e}
.alert-box.info{background:#ebf8ff;border-left:4px solid #3182ce}
.alert-box.success{background:#f0fff4;border-left:4px solid {GREEN}}
.alert-box h2{margin:0 0 6px;font-size:1.05rem}
.alert-box p{margin:0;font-size:.9rem;color:#444;line-height:1.5}
table.data{width:100%;border-collapse:collapse;margin:16px 0;font-size:.88rem}
table.data td{padding:9px 12px;border-bottom:1px solid #eee}
table.data td:first-child{font-weight:600;color:#555;width:42%}
.btn{display:inline-block;background:{GREEN};color:#fff!important;text-decoration:none;padding:11px 26px;border-radius:8px;font-weight:700;font-size:.92rem;margin-top:8px}
.footer{background:#f8fafb;padding:16px 32px;text-align:center;font-size:.75rem;color:#aaa;border-top:1px solid #eee}
.footer a{color:#aaa}
.price-row{display:flex;align-items:center;gap:12px;margin:14px 0}
.price-old{font-size:1rem;color:#999;text-decoration:line-through}
.price-arrow{color:#888;font-size:1.1rem}
.price-new{font-size:1.3rem;font-weight:800}
.price-new.up{color:#e53e3e}
.price-new.down{color:{GREEN}}
.badge{display:inline-block;padding:2px 10px;border-radius:20px;font-size:.72rem;font-weight:700;text-transform:uppercase;letter-spacing:.5px}
.badge.premium{background:#f0e6ff;color:#6c63ff}
.badge.pro{background:#fff3e0;color:#e65100}
""".replace("{GREEN}", _GREEN).replace("{GREEN_DARK}", _GREEN_DARK)


def _wrap(header_icon: str, header_title: str, header_sub: str, body_html: str, alert_type: str = "info") -> str:
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<style>{_BASE_CSS}</style></head>
<body><div class="wrap">
  <div class="header">
    <div style="font-size:2rem">{header_icon}</div>
    <h1>{header_title}</h1>
    <div class="sub">{header_sub}</div>
  </div>
  <div class="body">{body_html}</div>
  <div class="footer">
    Este email fue enviado por <strong>Open Profit</strong> ·
    <a href="https://open-profit.com">open-profit.com</a><br>
    Si no quieres recibir estas alertas, desactívalas desde tu perfil.
  </div>
</div></body></html>"""


# ──────────────────────────────────────────────
# Envío genérico
# ──────────────────────────────────────────────
def _send(to_email: str, subject: str, html: str, reply_to: Optional[str] = None) -> None:
    if not settings.smtp_user or not settings.smtp_password:
        logger.warning("SMTP no configurado — email no enviado")
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"Open Profit <{settings.smtp_user}>"
    msg["To"] = to_email
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.attach(MIMEText(html, "html", "utf-8"))

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
        s.starttls()
        s.login(settings.smtp_user, settings.smtp_password)
        s.sendmail(settings.smtp_user, to_email, msg.as_string())


async def _send_async(to_email: str, subject: str, html: str, reply_to: Optional[str] = None) -> None:
    try:
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, _send, to_email, subject, html, reply_to)
        logger.info(f"Email '{subject}' enviado a {to_email}")
    except Exception as e:
        logger.error(f"Error enviando email a {to_email}: {e}")


# ──────────────────────────────────────────────
# 1. Buy Box perdida
# ──────────────────────────────────────────────
async def email_perdida_buybox(
    to_email: str,
    username: str,
    producto: str,
    lista: str,
    seller_actual: str,
    asin: Optional[str] = None,
    marketplace: Optional[str] = "amazon.es",
) -> None:
    asin_link = ""
    if asin:
        url = f"https://www.{marketplace}/dp/{asin}"
        asin_link = f'<br><a href="{url}" class="btn" style="margin-top:16px">Ver en Amazon →</a>'

    body = f"""
    <div class="alert-box critical">
      <h2>Perdiste la Buy Box</h2>
      <p>Hola <strong>{username}</strong>, otro vendedor ha ganado la Buy Box en uno de tus productos.</p>
    </div>
    <table class="data">
      <tr><td>Producto</td><td>{producto}</td></tr>
      <tr><td>Lista</td><td>{lista}</td></tr>
      <tr><td>Vendedor actual</td><td><strong>{seller_actual}</strong></td></tr>
      <tr><td>Marketplace</td><td>{marketplace}</td></tr>
    </table>
    <p style="font-size:.88rem;color:#555">Revisa tu precio y stock en Seller Central para recuperar la Buy Box lo antes posible.</p>
    {asin_link}
    """
    html = _wrap("", "Perdiste la Buy Box", "Alerta de competencia", body, "critical")
    await _send_async(to_email, f"Perdiste la Buy Box — {producto[:50]}", html)


# ──────────────────────────────────────────────
# 2. Cambio de precio (Amazon o proveedor)
# ──────────────────────────────────────────────
async def email_precio_cambio(
    to_email: str,
    username: str,
    producto: str,
    lista: str,
    fuente: str,          # "amazon" | "proveedor"
    precio_old: float,
    precio_new: float,
    pct: float,
    comparacion_id: Optional[int] = None,
    asin: Optional[str] = None,
    marketplace: Optional[str] = "amazon.es",
) -> None:
    es_bajada = precio_new < precio_old
    emoji = "" if es_bajada else ""
    nivel = "warning" if not es_bajada else "info"
    price_cls = "down" if es_bajada else "up"
    tipo_texto = "Amazon" if fuente == "amazon" else "tu proveedor"

    detail_link = ""
    if asin and fuente == "amazon":
        url = f"https://www.{marketplace}/dp/{asin}"
        detail_link = f'<a href="{url}" class="btn">Ver en Amazon →</a>'

    body = f"""
    <div class="alert-box {nivel}">
      <h2>{emoji} Cambio de precio en {tipo_texto}</h2>
      <p>Hola <strong>{username}</strong>, el precio de un producto en <strong>{tipo_texto}</strong> ha cambiado.</p>
    </div>
    <table class="data">
      <tr><td>Producto</td><td>{producto}</td></tr>
      <tr><td>Lista</td><td>{lista}</td></tr>
      <tr><td>Fuente</td><td>{tipo_texto}</td></tr>
    </table>
    <div class="price-row">
      <span class="price-old">€{precio_old:.2f}</span>
      <span class="price-arrow">→</span>
      <span class="price-new {price_cls}">€{precio_new:.2f}</span>
      <span style="font-size:.85rem;color:#888">({pct:+.1f}%)</span>
    </div>
    {detail_link}
    """
    subject = f"{emoji} Precio {'bajó' if es_bajada else 'subió'} en {tipo_texto} — {producto[:45]}"
    html = _wrap(emoji, f"Precio cambió en {tipo_texto}", "Alerta de precio", body, nivel)
    await _send_async(to_email, subject, html)


# ──────────────────────────────────────────────
# 3. Producto no disponible
# ──────────────────────────────────────────────
async def email_no_disponible(
    to_email: str,
    username: str,
    producto: str,
    lista: str,
    fuente: str,          # "amazon" | "proveedor"
    asin: Optional[str] = None,
    marketplace: Optional[str] = "amazon.es",
) -> None:
    tipo_texto = "Amazon" if fuente == "amazon" else "tu proveedor"

    body = f"""
    <div class="alert-box critical">
      <h2>Producto no disponible en {tipo_texto}</h2>
      <p>Hola <strong>{username}</strong>, uno de tus productos ya no está disponible.</p>
    </div>
    <table class="data">
      <tr><td>Producto</td><td>{producto}</td></tr>
      <tr><td>Lista</td><td>{lista}</td></tr>
      <tr><td>Fuente</td><td>{tipo_texto}</td></tr>
    </table>
    <p style="font-size:.88rem;color:#555">
      Revisa el producto en Open Profit para más detalles y actualiza tu stock si es necesario.
    </p>
    <a href="https://open-profit.com" class="btn">Ir a Open Profit →</a>
    """
    html = _wrap("", f"No disponible en {tipo_texto}", "Alerta de stock", body, "critical")
    await _send_async(to_email, f"Producto no disponible en {tipo_texto} — {producto[:45]}", html)


# ──────────────────────────────────────────────
# 4. Compra / activación de plan completada
# ──────────────────────────────────────────────
async def email_plan_activado(
    to_email: str,
    username: str,
    plan: str,             # "premium" | "pro"
    plan_anterior: str,    # "gratis" | "premium"
) -> None:
    plan_cap = plan.capitalize()
    badge_cls = "pro" if plan == "pro" else "premium"

    features = {
        "premium": [
            "Scraping ilimitado de proveedores",
            "Comparaciones Amazon en 10 mercados EU",
            "Price check automático",
            "Alertas de precio y Buy Box por email",
            "API pública (pk_*)",
            "Contabilidad y facturas",
        ],
        "pro": [
            "Todo lo de Premium",
            "Workers distribuidos sin límite",
            "Priority support",
            "Acceso anticipado a nuevas funciones",
        ],
    }

    feat_html = "".join(
        f'<li style="padding:4px 0;font-size:.88rem">{f}</li>'
        for f in features.get(plan, [])
    )

    body = f"""
    <div class="alert-box success">
      <h2>¡Tu plan <span class="badge {badge_cls}">{plan_cap}</span> está activo!</h2>
      <p>Hola <strong>{username}</strong>, tu cuenta ha sido actualizada de <strong>{plan_anterior.capitalize()}</strong> a <strong>{plan_cap}</strong>. ¡Gracias por confiar en Open Profit!</p>
    </div>
    <p style="font-weight:700;margin:18px 0 8px;font-size:.92rem">Con tu plan {plan_cap} tienes acceso a:</p>
    <ul style="margin:0;padding-left:18px;list-style:none">{feat_html}</ul>
    <div style="margin-top:24px">
      <a href="https://open-profit.com" class="btn">Empezar ahora →</a>
    </div>
    <p style="font-size:.78rem;color:#aaa;margin-top:20px">
      Si tienes alguna duda, responde a este email o visita nuestra web.
    </p>
    """
    html = _wrap("", f"¡Bienvenido al plan {plan_cap}!", "Tu cuenta ha sido actualizada", body, "success")
    await _send_async(to_email, f"Plan {plan_cap} activado en tu cuenta de Open Profit", html)


# ──────────────────────────────────────────────
# 5. Bienvenida tras registro
# ──────────────────────────────────────────────
async def email_bienvenida(
    to_email: str,
    username: str,
) -> None:
    body = f"""
    <div class="alert-box success">
      <h2>¡Bienvenido a Open Profit, {username}!</h2>
      <p>Tu cuenta está lista. Empieza a analizar productos, comparar márgenes y gestionar tu negocio en Amazon desde un solo lugar.</p>
    </div>
    <p style="font-weight:700;margin:18px 0 8px;font-size:.92rem">¿Por dónde empezar?</p>
    <table class="data">
      <tr><td>1. Añade URLs</td><td>Importa URLs de tus proveedores en la pestaña URLs</td></tr>
      <tr><td>2. Lanza el scraper</td><td>Pulsa "Ejecutar scrapers" en el Monitor</td></tr>
      <tr><td>3. Revisa comparaciones</td><td>Encuentra productos rentables automáticamente</td></tr>
    </table>
    <div style="margin-top:20px">
      <a href="https://open-profit.com" class="btn">Abrir Open Profit →</a>
    </div>
    """
    html = _wrap("", "¡Bienvenido a Open Profit!", "Tu cuenta está lista", body, "success")
    await _send_async(to_email, "Bienvenido a Open Profit — tu cuenta está lista", html)
