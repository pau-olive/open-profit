from pydantic_settings import BaseSettings
from typing import Optional
import socket

from sqlalchemy.engine.url import make_url

class Settings(BaseSettings):
    database_url: str
    secret_key: str
    openai_api_key: Optional[str] = None

    smtp_host: str = "smtp.ionos.es"
    smtp_port: int = 587
    smtp_user: Optional[str] = None
    smtp_password: Optional[str] = None
    contact_to_email: Optional[str] = None

    class Config:
        env_file = ".env"
        extra = "allow"

settings = Settings()


def _can_resolve_host(host: str, port: int | None) -> bool:
    try:
        socket.getaddrinfo(host, port or 0)
        return True
    except Exception:
        return False


# Compat: cuando se ejecuta fuera de Docker, el hostname del compose
# (open_profit_postgres) no se resuelve, pero Postgres suele estar publicado en localhost:5432.
try:
    url = make_url(settings.database_url)
    if url.host == "open_profit_postgres" and not _can_resolve_host(url.host, url.port):
        settings.database_url = url.set(host="localhost").render_as_string(hide_password=False)
except Exception:
    # Si el parseo falla, no tocamos el valor.
    pass