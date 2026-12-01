import asyncio
import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.config import settings

router = APIRouter()
logger = logging.getLogger(__name__)


class ContactForm(BaseModel):
    name: str
    email: str
    phone: str
    message: str


def _send_smtp(form: ContactForm) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[OpenProfit] Nuevo contacto de {form.name}"
    msg["From"] = settings.smtp_user
    msg["To"] = settings.contact_to_email
    msg["Reply-To"] = form.email

    html = f"""
    <html><body style="font-family:sans-serif;color:#333;max-width:600px">
      <h2 style="color:#1a1a2e">Nuevo mensaje de contacto</h2>
      <table style="width:100%;border-collapse:collapse">
        <tr><td style="padding:8px;font-weight:bold;width:120px">Nombre</td><td style="padding:8px">{form.name}</td></tr>
        <tr style="background:#f5f5f5"><td style="padding:8px;font-weight:bold">Email</td><td style="padding:8px"><a href="mailto:{form.email}">{form.email}</a></td></tr>
        <tr><td style="padding:8px;font-weight:bold">Teléfono</td><td style="padding:8px">{form.phone}</td></tr>
      </table>
      <h3 style="margin-top:20px">Mensaje</h3>
      <p style="background:#f9f9f9;padding:16px;border-left:4px solid #6c63ff;border-radius:4px">{form.message}</p>
    </body></html>
    """
    msg.attach(MIMEText(html, "html"))

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        server.starttls()
        server.login(settings.smtp_user, settings.smtp_password)
        server.sendmail(settings.smtp_user, settings.contact_to_email, msg.as_string())


@router.post("/contact")
async def handle_contact_form(form_data: ContactForm):
    logger.info(f"Contacto de {form_data.name} ({form_data.email})")

    if not settings.smtp_user or not settings.smtp_password or not settings.contact_to_email:
        logger.error("SMTP no configurado — revisa SMTP_USER, SMTP_PASSWORD y CONTACT_TO_EMAIL en .env")
        raise HTTPException(status_code=503, detail="Servicio de email no disponible temporalmente")

    try:
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, _send_smtp, form_data)
        logger.info(f"Email de contacto enviado a {settings.contact_to_email}")
    except Exception as e:
        logger.error(f"Error enviando email de contacto: {e}")
        raise HTTPException(status_code=500, detail="No se pudo enviar el mensaje. Inténtalo de nuevo.")

    return {"status": "success", "message": "Mensaje recibido correctamente"}
