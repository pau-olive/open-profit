"""Correo comercial desde el panel admin (8/11/2026).

- Servidores SMTP configurables (el de IONOS del .env se crea solo la 1.ª vez).
- Contactos con categoría (p. ej. «servicios») importables pegando líneas CSV.
- Campañas: asunto + HTML con {{nombre}}, {{empresa}}, {{email}}, {{baja_url}};
  se envían en segundo plano respetando el máximo por hora del servidor.
- Baja obligatoria (LSSI/RGPD): enlace en el pie + cabecera List-Unsubscribe.
  Quien se da de baja no vuelve a recibir nada de ninguna campaña.

Nada se envía solo: una campaña empieza únicamente al pulsar «Enviar» en el panel.
"""

from __future__ import annotations

import asyncio
import html as _html
import logging
import re
import secrets
import smtplib
import ssl
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, make_msgid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func, select, update
from sqlalchemy.orm import Mapped, mapped_column

from app.config import settings
from app.database import AsyncSessionLocal, Base
from app.routers.admin_users import require_admin

logger = logging.getLogger(__name__)

PUBLIC_URL = "https://open-profit.com"
EMAIL_RX = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[a-z]{2,}$", re.I)


# ── Modelos ──────────────────────────────────────────────────────────────────
class MailServer(Base):
    __tablename__ = "mail_servers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(80), nullable=False)
    host: Mapped[str] = mapped_column(String(200), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False, default=587)
    seguridad: Mapped[str] = mapped_column(String(10), nullable=False, default="starttls")  # starttls|ssl|none
    usuario: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    password: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    from_email: Mapped[str] = mapped_column(String(200), nullable=False)
    from_nombre: Mapped[str] = mapped_column(String(120), nullable=False, default="Open Profit")
    reply_to: Mapped[str | None] = mapped_column(String(200), nullable=True)
    max_por_hora: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class MailContact(Base):
    __tablename__ = "mail_contacts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), nullable=False, unique=True, index=True)
    nombre: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    empresa: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    categoria: Mapped[str] = mapped_column(String(60), nullable=False, default="servicios", index=True)
    baja: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    baja_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    baja_token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    origen: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class MailCampaign(Base):
    __tablename__ = "mail_campaigns"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(160), nullable=False)
    asunto: Mapped[str] = mapped_column(String(250), nullable=False)
    html: Mapped[str] = mapped_column(Text, nullable=False)
    server_id: Mapped[int] = mapped_column(ForeignKey("mail_servers.id"), nullable=False)
    categoria: Mapped[str] = mapped_column(String(60), nullable=False, default="servicios")  # "*" = todas
    estado: Mapped[str] = mapped_column(String(20), nullable=False, default="borrador")  # borrador|enviando|pausada|terminada
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enviados: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fallos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ultimo_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class MailSend(Base):
    __tablename__ = "mail_sends"
    __table_args__ = (UniqueConstraint("campaign_id", "contact_id", name="uq_mail_send"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("mail_campaigns.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("mail_contacts.id", ondelete="CASCADE"), index=True)
    estado: Mapped[str] = mapped_column(String(12), nullable=False)  # enviado|fallo
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


# ── SMTP ─────────────────────────────────────────────────────────────────────
def _baja_url(token: str) -> str:
    return f"{PUBLIC_URL}/mail/baja/{token}"


def _render(texto: str, c: MailContact | None, token: str) -> str:
    vals = {
        "nombre": _html.escape((c.nombre if c else "") or ""),
        "empresa": _html.escape((c.empresa if c else "") or ""),
        "email": _html.escape((c.email if c else "") or ""),
        "baja_url": _baja_url(token),
    }
    return re.sub(r"\{\{\s*(nombre|empresa|email|baja_url)\s*\}\}", lambda m: vals[m.group(1)], texto or "")


def _pie_baja(token: str) -> str:
    return (
        '<hr style="border:none;border-top:1px solid #e2e8f0;margin:28px 0 12px">'
        '<p style="font:12px/1.5 Arial,sans-serif;color:#64748b">Open Profit · open-profit.com<br>'
        "Recibes este correo porque tu empresa figura como contacto profesional. "
        f'<a href="{_baja_url(token)}" style="color:#64748b">Darme de baja</a></p>'
    )


def _texto_plano(h: str) -> str:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", h)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>|</li>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\n{3,}", "\n\n", _html.unescape(t)).strip()


def _smtp_send(srv: MailServer, to: str, asunto: str, cuerpo_html: str, baja_token: str | None) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = asunto
    msg["From"] = formataddr((srv.from_nombre or "Open Profit", srv.from_email))
    msg["To"] = to
    msg["Message-ID"] = make_msgid(domain=(srv.from_email.split("@")[-1] or "open-profit.com"))
    if srv.reply_to:
        msg["Reply-To"] = srv.reply_to
    if baja_token:
        msg["List-Unsubscribe"] = f"<{_baja_url(baja_token)}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.attach(MIMEText(_texto_plano(cuerpo_html), "plain", "utf-8"))
    msg.attach(MIMEText(cuerpo_html, "html", "utf-8"))

    ctx = ssl.create_default_context()
    if srv.seguridad == "ssl":
        s = smtplib.SMTP_SSL(srv.host, srv.port, timeout=30, context=ctx)
    else:
        s = smtplib.SMTP(srv.host, srv.port, timeout=30)
    try:
        s.ehlo()
        if srv.seguridad == "starttls":
            s.starttls(context=ctx)
            s.ehlo()
        if srv.usuario:
            s.login(srv.usuario, srv.password)
        s.sendmail(srv.from_email, [to], msg.as_string())
    finally:
        try:
            s.quit()
        except Exception:
            pass


# ── Envío en segundo plano ───────────────────────────────────────────────────
_sender_task: asyncio.Task | None = None


async def _siguiente_contacto(session, camp: MailCampaign) -> MailContact | None:
    ya = select(MailSend.contact_id).where(MailSend.campaign_id == camp.id)
    q = select(MailContact).where(MailContact.baja.is_(False), MailContact.id.not_in(ya))
    if camp.categoria and camp.categoria != "*":
        q = q.where(MailContact.categoria == camp.categoria)
    return (await session.execute(q.order_by(MailContact.id).limit(1))).scalar_one_or_none()


async def _sender_loop() -> None:
    await asyncio.sleep(20)
    while True:
        espera = 15.0
        try:
            async with AsyncSessionLocal() as session:
                camp = (
                    await session.execute(
                        select(MailCampaign).where(MailCampaign.estado == "enviando").order_by(MailCampaign.started_at).limit(1)
                    )
                ).scalar_one_or_none()
                if camp is not None:
                    srv = await session.get(MailServer, camp.server_id)
                    contacto = await _siguiente_contacto(session, camp)
                    if srv is None or not srv.activo:
                        camp.estado = "pausada"
                        camp.ultimo_error = "Servidor de correo inexistente o desactivado"
                    elif contacto is None:
                        camp.estado = "terminada"
                        camp.finished_at = datetime.utcnow()
                    else:
                        cuerpo = _render(camp.html, contacto, contacto.baja_token)
                        if "/mail/baja/" not in cuerpo:
                            cuerpo += _pie_baja(contacto.baja_token)
                        asunto = _render(camp.asunto, contacto, contacto.baja_token)
                        try:
                            await asyncio.get_running_loop().run_in_executor(
                                None, _smtp_send, srv, contacto.email, asunto, cuerpo, contacto.baja_token
                            )
                            session.add(MailSend(campaign_id=camp.id, contact_id=contacto.id, estado="enviado"))
                            camp.enviados += 1
                        except Exception as exc:  # fallo de un destinatario: se apunta y se sigue
                            err = str(exc)[:500]
                            session.add(MailSend(campaign_id=camp.id, contact_id=contacto.id, estado="fallo", error=err))
                            camp.fallos += 1
                            camp.ultimo_error = err
                            # Si el servidor rechaza la autenticación o nos frena, se pausa la campaña.
                            if isinstance(exc, (smtplib.SMTPAuthenticationError, smtplib.SMTPSenderRefused)) or " 421" in err or "rate" in err.lower():
                                camp.estado = "pausada"
                        espera = max(1.0, 3600.0 / max(1, int(srv.max_por_hora or 1)))
                    await session.commit()
        except Exception as exc:
            logger.warning("[mail] error en el bucle de envío: %s", exc)
            espera = 60.0
        await asyncio.sleep(espera)


async def _bootstrap_ionos() -> None:
    """Crea el servidor IONOS del .env si aún no hay ninguno."""
    if not (settings.smtp_host and settings.smtp_user and settings.smtp_password):
        return
    async with AsyncSessionLocal() as session:
        hay = (await session.execute(select(func.count(MailServer.id)))).scalar_one()
        if hay:
            return
        session.add(
            MailServer(
                nombre="IONOS (open-profit.com)",
                host=settings.smtp_host,
                port=int(settings.smtp_port or 587),
                seguridad="ssl" if int(settings.smtp_port or 587) == 465 else "starttls",
                usuario=settings.smtp_user,
                password=settings.smtp_password,
                from_email=settings.smtp_user,
                from_nombre="Open Profit",
                max_por_hora=100,
            )
        )
        await session.commit()


# ── API admin ────────────────────────────────────────────────────────────────
router = APIRouter(prefix="/admin/mail", tags=["admin-mail"], dependencies=[Depends(require_admin)])
public_router = APIRouter(tags=["mail-public"])


@router.on_event("startup")
async def _startup() -> None:
    global _sender_task
    try:
        await _bootstrap_ionos()
    except Exception as exc:
        logger.warning("[mail] bootstrap IONOS: %s", exc)
    if _sender_task is None:
        _sender_task = asyncio.create_task(_sender_loop())


class ServerIn(BaseModel):
    nombre: str = Field(min_length=1, max_length=80)
    host: str = Field(min_length=3, max_length=200)
    port: int = Field(default=587, ge=1, le=65535)
    seguridad: str = Field(default="starttls", pattern=r"^(starttls|ssl|none)$")
    usuario: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=300)  # vacío = no cambiar
    from_email: str = Field(min_length=3, max_length=200)
    from_nombre: str = Field(default="Open Profit", max_length=120)
    reply_to: str | None = Field(default=None, max_length=200)
    max_por_hora: int = Field(default=100, ge=1, le=20000)
    activo: bool = True


def _srv_out(s: MailServer) -> dict:
    return {
        "id": s.id, "nombre": s.nombre, "host": s.host, "port": s.port, "seguridad": s.seguridad,
        "usuario": s.usuario, "tiene_password": bool(s.password), "from_email": s.from_email,
        "from_nombre": s.from_nombre, "reply_to": s.reply_to, "max_por_hora": s.max_por_hora, "activo": s.activo,
    }


@router.get("/servers")
async def list_servers():
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(select(MailServer).order_by(MailServer.id))).scalars().all()
        return [_srv_out(s) for s in rows]


@router.post("/servers")
async def create_server(p: ServerIn):
    async with AsyncSessionLocal() as session:
        s = MailServer(**p.model_dump(exclude={"password"}), password=p.password or "")
        session.add(s)
        await session.commit()
        await session.refresh(s)
        return _srv_out(s)


@router.put("/servers/{sid}")
async def update_server(sid: int, p: ServerIn):
    async with AsyncSessionLocal() as session:
        s = await session.get(MailServer, sid)
        if s is None:
            raise HTTPException(404, "Servidor no encontrado")
        for k, v in p.model_dump(exclude={"password"}).items():
            setattr(s, k, v)
        if p.password:
            s.password = p.password
        await session.commit()
        return _srv_out(s)


@router.delete("/servers/{sid}")
async def delete_server(sid: int):
    async with AsyncSessionLocal() as session:
        en_uso = (await session.execute(select(func.count(MailCampaign.id)).where(MailCampaign.server_id == sid))).scalar_one()
        if en_uso:
            raise HTTPException(400, "Hay campañas que usan este servidor; desactívalo en vez de borrarlo")
        s = await session.get(MailServer, sid)
        if s is not None:
            await session.delete(s)
            await session.commit()
        return {"ok": True}


class TestIn(BaseModel):
    to: str = Field(min_length=3, max_length=254)


@router.post("/servers/{sid}/test")
async def test_server(sid: int, p: TestIn):
    if not EMAIL_RX.match(p.to.strip()):
        raise HTTPException(400, "Email no válido")
    async with AsyncSessionLocal() as session:
        s = await session.get(MailServer, sid)
        if s is None:
            raise HTTPException(404, "Servidor no encontrado")
    cuerpo = "<p>Correo de prueba del servidor <b>%s</b> desde el panel de Open Profit.</p>" % _html.escape(s.nombre)
    try:
        await asyncio.get_running_loop().run_in_executor(None, _smtp_send, s, p.to.strip(), "Prueba de servidor de correo · Open Profit", cuerpo, None)
    except Exception as exc:
        raise HTTPException(400, f"Fallo SMTP: {exc}")
    return {"ok": True}


# Contactos
class ImportIn(BaseModel):
    texto: str = Field(min_length=3, max_length=2_000_000)
    categoria: str = Field(default="servicios", min_length=1, max_length=60)
    origen: str = Field(default="importación manual", max_length=120)


@router.post("/contacts/import")
async def import_contacts(p: ImportIn):
    """Una línea por contacto: email[,nombre[,empresa]] (separador , ; o tabulador)."""
    nuevos, repetidos, invalidos = 0, 0, []
    vistos: set[str] = set()
    async with AsyncSessionLocal() as session:
        existentes = set((await session.execute(select(MailContact.email))).scalars().all())
        for linea in p.texto.splitlines():
            linea = linea.strip()
            if not linea:
                continue
            partes = [x.strip().strip('"') for x in re.split(r"[;,\t]", linea)]
            email = partes[0].lower()
            if not EMAIL_RX.match(email):
                if len(invalidos) < 20:
                    invalidos.append(linea[:80])
                continue
            if email in existentes or email in vistos:
                repetidos += 1
                continue
            vistos.add(email)
            session.add(
                MailContact(
                    email=email,
                    nombre=(partes[1] if len(partes) > 1 else "")[:160],
                    empresa=(partes[2] if len(partes) > 2 else "")[:200],
                    categoria=p.categoria.strip().lower(),
                    origen=p.origen[:120],
                    baja_token=secrets.token_urlsafe(24),
                )
            )
            nuevos += 1
        await session.commit()
    return {"nuevos": nuevos, "repetidos": repetidos, "invalidos": invalidos}


@router.get("/contacts")
async def list_contacts(categoria: str = "", q: str = "", limit: int = 200):
    async with AsyncSessionLocal() as session:
        base = select(MailContact)
        if categoria:
            base = base.where(MailContact.categoria == categoria)
        if q:
            like = f"%{q.lower()}%"
            base = base.where(MailContact.email.ilike(like) | MailContact.empresa.ilike(like) | MailContact.nombre.ilike(like))
        rows = (await session.execute(base.order_by(MailContact.id.desc()).limit(max(1, min(limit, 2000))))).scalars().all()
        cats = (
            await session.execute(
                select(MailContact.categoria, func.count(MailContact.id), func.count(MailContact.id).filter(MailContact.baja.is_(True)))
                .group_by(MailContact.categoria)
            )
        ).all()
        return {
            "categorias": [{"categoria": c, "total": t, "bajas": b} for c, t, b in cats],
            "contactos": [
                {"id": c.id, "email": c.email, "nombre": c.nombre, "empresa": c.empresa, "categoria": c.categoria,
                 "baja": c.baja, "origen": c.origen, "created_at": c.created_at.isoformat()}
                for c in rows
            ],
        }


@router.delete("/contacts/{cid}")
async def delete_contact(cid: int):
    async with AsyncSessionLocal() as session:
        c = await session.get(MailContact, cid)
        if c is not None:
            await session.delete(c)
            await session.commit()
    return {"ok": True}


# Campañas
class CampaignIn(BaseModel):
    nombre: str = Field(min_length=1, max_length=160)
    asunto: str = Field(min_length=1, max_length=250)
    html: str = Field(min_length=1, max_length=500_000)
    server_id: int
    categoria: str = Field(default="servicios", min_length=1, max_length=60)


async def _destinatarios(session, categoria: str) -> int:
    q = select(func.count(MailContact.id)).where(MailContact.baja.is_(False))
    if categoria and categoria != "*":
        q = q.where(MailContact.categoria == categoria)
    return (await session.execute(q)).scalar_one()


def _camp_out(c: MailCampaign) -> dict:
    return {
        "id": c.id, "nombre": c.nombre, "asunto": c.asunto, "html": c.html, "server_id": c.server_id,
        "categoria": c.categoria, "estado": c.estado, "total": c.total, "enviados": c.enviados, "fallos": c.fallos,
        "ultimo_error": c.ultimo_error, "created_at": c.created_at.isoformat(),
        "started_at": c.started_at.isoformat() if c.started_at else None,
        "finished_at": c.finished_at.isoformat() if c.finished_at else None,
    }


@router.get("/campaigns")
async def list_campaigns():
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(select(MailCampaign).order_by(MailCampaign.id.desc()))).scalars().all()
        return [_camp_out(c) for c in rows]


@router.post("/campaigns")
async def create_campaign(p: CampaignIn):
    async with AsyncSessionLocal() as session:
        if await session.get(MailServer, p.server_id) is None:
            raise HTTPException(400, "Servidor no encontrado")
        c = MailCampaign(**p.model_dump(), categoria=p.categoria.strip().lower())
        c.total = await _destinatarios(session, c.categoria)
        session.add(c)
        await session.commit()
        await session.refresh(c)
        return _camp_out(c)


@router.put("/campaigns/{cid}")
async def update_campaign(cid: int, p: CampaignIn):
    async with AsyncSessionLocal() as session:
        c = await session.get(MailCampaign, cid)
        if c is None:
            raise HTTPException(404, "Campaña no encontrada")
        if c.estado == "enviando":
            raise HTTPException(400, "Pausa la campaña antes de editarla")
        for k, v in p.model_dump().items():
            setattr(c, k, v)
        c.categoria = p.categoria.strip().lower()
        c.total = c.enviados + c.fallos + await _destinatarios(session, c.categoria)
        await session.commit()
        return _camp_out(c)


@router.post("/campaigns/{cid}/test")
async def test_campaign(cid: int, p: TestIn):
    """Manda la campaña tal cual (con datos de ejemplo) solo a la dirección indicada."""
    async with AsyncSessionLocal() as session:
        c = await session.get(MailCampaign, cid)
        if c is None:
            raise HTTPException(404, "Campaña no encontrada")
        s = await session.get(MailServer, c.server_id)
    ejemplo = MailContact(email=p.to.strip(), nombre="Nombre de ejemplo", empresa="Empresa de ejemplo")
    cuerpo = _render(c.html, ejemplo, "PRUEBA")
    if "/mail/baja/" not in cuerpo:
        cuerpo += _pie_baja("PRUEBA")
    try:
        await asyncio.get_running_loop().run_in_executor(None, _smtp_send, s, p.to.strip(), "[PRUEBA] " + _render(c.asunto, ejemplo, "PRUEBA"), cuerpo, None)
    except Exception as exc:
        raise HTTPException(400, f"Fallo SMTP: {exc}")
    return {"ok": True}


@router.post("/campaigns/{cid}/start")
async def start_campaign(cid: int):
    async with AsyncSessionLocal() as session:
        c = await session.get(MailCampaign, cid)
        if c is None:
            raise HTTPException(404, "Campaña no encontrada")
        pendientes = await _destinatarios(session, c.categoria)
        c.total = max(c.total, c.enviados + c.fallos + pendientes)
        c.estado = "enviando"
        c.started_at = c.started_at or datetime.utcnow()
        c.finished_at = None
        await session.commit()
        return _camp_out(c)


@router.post("/campaigns/{cid}/pause")
async def pause_campaign(cid: int):
    async with AsyncSessionLocal() as session:
        await session.execute(update(MailCampaign).where(MailCampaign.id == cid, MailCampaign.estado == "enviando").values(estado="pausada"))
        await session.commit()
    return {"ok": True}


@router.delete("/campaigns/{cid}")
async def delete_campaign(cid: int):
    async with AsyncSessionLocal() as session:
        c = await session.get(MailCampaign, cid)
        if c is not None:
            if c.estado == "enviando":
                raise HTTPException(400, "Pausa la campaña antes de borrarla")
            await session.delete(c)
            await session.commit()
    return {"ok": True}


# ── Baja pública ─────────────────────────────────────────────────────────────
def _pagina(titulo: str, texto: str) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><html lang='es'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{titulo} · Open Profit</title></head><body style='font-family:Arial,sans-serif;background:#f0fdf4;"
        "display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0;padding:16px'>"
        "<div style='background:#fff;border:1px solid #bbf7d0;border-radius:12px;padding:28px;max-width:440px'>"
        f"<h1 style='color:#15803d;font-size:20px;margin:0 0 10px'>{titulo}</h1><p style='color:#475569'>{texto}</p></div></body></html>"
    )


async def _dar_baja(token: str) -> bool:
    async with AsyncSessionLocal() as session:
        c = (await session.execute(select(MailContact).where(MailContact.baja_token == token))).scalar_one_or_none()
        if c is None:
            return False
        if not c.baja:
            c.baja = True
            c.baja_at = datetime.utcnow()
            await session.commit()
        return True


@public_router.get("/mail/baja/{token}", response_class=HTMLResponse)
async def baja_get(token: str):
    if token == "PRUEBA":
        return _pagina("Enlace de prueba", "Este es el enlace de baja de un correo de prueba; no hace nada.")
    if await _dar_baja(token[:64]):
        return _pagina("Baja confirmada", "No volverás a recibir correos comerciales de Open Profit.")
    return _pagina("Enlace no válido", "Este enlace de baja no existe o ha caducado.")


@public_router.post("/mail/baja/{token}")
async def baja_post(token: str):  # one-click (RFC 8058)
    await _dar_baja(token[:64])
    return {"ok": True}
