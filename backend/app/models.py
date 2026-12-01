from fastapi_users_db_sqlalchemy import SQLAlchemyBaseUserTable
from sqlalchemy import Integer, String, Float, DateTime, ForeignKey, UniqueConstraint, Boolean, Date, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base
import uuid
from datetime import datetime, date
from sqlalchemy import Column, Integer, DateTime
from datetime import datetime, date
import os
import sys
sys.path.append(os.path.dirname(os.path.abspath(__file__)))  # Para imports locales

from sqlalchemy import Text


class User(SQLAlchemyBaseUserTable[int], Base):
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(length=64), unique=True, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    role: Mapped[str] = mapped_column(String(length=20), default="vendedor")
    plan: Mapped[str] = mapped_column(String(length=20), default="gratis")  # gratis o premium
    display_name: Mapped[str | None] = mapped_column(String(length=120), nullable=True, default=None)
    dni: Mapped[str | None] = mapped_column(String(length=20), nullable=True, default=None)
    seller_account_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    amazon_extra_commission: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    country: Mapped[str | None] = mapped_column(String(10), nullable=True, default=None)


class DiscountCode(Base):
    __tablename__ = "discount_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(length=50), unique=True, index=True, nullable=False)
    discount_type: Mapped[str] = mapped_column(String(length=10), default="percent")  # "percent" | "fixed"
    discount_value: Mapped[float] = mapped_column(Float, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    max_uses: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    uses_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    plan_required: Mapped[str | None] = mapped_column(String(length=20), nullable=True, default=None)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)


class ProductoScrapeado(Base):
    __tablename__ = "productos_scrapeados"
    __table_args__ = (
        UniqueConstraint("url_proveedor", name="uq_producto_url"),
        UniqueConstraint("nombre", "proveedor", name="uq_producto_nombre_proveedor"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    nombre: Mapped[str] = mapped_column(String)
    imagen_url: Mapped[str] = mapped_column(String)
    url_proveedor: Mapped[str] = mapped_column(String)
    precio_proveedor: Mapped[float] = mapped_column(Float)
    proveedor: Mapped[str] = mapped_column(String)
    fecha_scraping: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    estado: Mapped[str] = mapped_column(String, default="pendiente")
    ean: Mapped[str | None] = mapped_column(String, nullable=True)
    # Moneda del precio tal como lo publica el proveedor, y el importe en esa
    # moneda. `precio_proveedor` queda SIEMPRE en euros para que el calculo de
    # rentabilidad compare lo comparable (ver app/moneda_utils.py).
    moneda: Mapped[str] = mapped_column(String(length=3), nullable=False, server_default="EUR", default="EUR")
    precio_original: Mapped[float | None] = mapped_column(Float, nullable=True)
    asin: Mapped[str | None] = mapped_column(String, nullable=True)


class ProductoComparado(Base):
    __tablename__ = "productos_comparados"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    id_scrapeado: Mapped[str] = mapped_column(ForeignKey("productos_scrapeados.id"))
    url_amazon: Mapped[str] = mapped_column(String)
    asin: Mapped[str] = mapped_column(String)
    precio_amazon: Mapped[float] = mapped_column(Float)
    rentabilidad_fba: Mapped[float] = mapped_column(Float)
    rentabilidad_drops: Mapped[float] = mapped_column(Float)
    estimacion_ventas: Mapped[int] = mapped_column(Integer)
    fecha_comparacion: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ProductoAprobado(Base):
    __tablename__ = "productos_aprobados"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    id_comparado: Mapped[str] = mapped_column(ForeignKey("productos_comparados.id"))
    metodo_venta: Mapped[str] = mapped_column(String)  # FBA o Dropshipping
    precio_tienda: Mapped[float] = mapped_column(Float)
    stock: Mapped[int] = mapped_column(Integer, default=0)  # Dropshipping: stock infinito (lógico)
    estado: Mapped[str] = mapped_column(String, default="activo")  # activo, sin_stock, margen_bajo
    fecha_aprobacion: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class HistorialPrecios(Base):
    __tablename__ = "historial_precios"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    id_aprobado: Mapped[str] = mapped_column(ForeignKey("productos_aprobados.id"))
    precio_amazon: Mapped[float] = mapped_column(Float)
    margen_actual: Mapped[float] = mapped_column(Float)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)






from sqlalchemy import Column, String, DateTime
from datetime import datetime
import uuid

class EstadoScraping(Base):
    __tablename__ = "scraping_state"
    __table_args__ = {"extend_existing": True}

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    url = Column(String, nullable=False, unique=True)
    estado = Column(String, nullable=False)  # "completado" o "fallido"
    error = Column(String, nullable=True)
    fecha = Column(DateTime, default=datetime.utcnow)



from sqlalchemy import Column, Integer, String, Float, ForeignKey, JSON
from app.database import Base

class ComparacionAmazon(Base):
    __tablename__ = "comparaciones_amazon"

    __table_args__ = (
        UniqueConstraint("producto_id", "url", name="uq_comparacion_producto_url"),
    )

    id = Column(Integer, primary_key=True, index=True)
    producto_id = Column(String, ForeignKey("productos_scrapeados.id"))
    nombre = Column(String)
    url = Column(String)
    imagen = Column(String)
    precio = Column(Float)
    similitud = Column(Float)
    fecha_creacion = Column(DateTime, default=datetime.utcnow)  # 🆕 Para métricas temporales
    
    # 🆕 CAMPOS DE RENTABILIDAD
    precio_proveedor = Column(Float, nullable=True)  # Precio del producto base (proveedor)
    costo_envio_fbm = Column(Float, nullable=True)   # Costo de envío FBM
    fba_fee = Column(Float, nullable=True)           # Tarifa FBA de Amazon
    beneficio_fbm = Column(Float, nullable=True)     # Beneficio neto FBM (€)
    margen_fbm = Column(Float, nullable=True)        # Margen FBM (%)
    beneficio_fba = Column(Float, nullable=True)     # Beneficio neto FBA (€)
    margen_fba = Column(Float, nullable=True)        # Margen FBA (%)
    rentable = Column(String, default="no")          # "si", "no", "solo_fbm", "solo_fba"
    razon_rechazo = Column(String, nullable=True)    # Motivo si rentable="no"
    ventas_estimadas_override = Column(Integer, nullable=True)  # Override manual de ventas estimadas


class ComparacionPriceCheck(Base):
    """Última comprobación de precios de una comparación.

    Se guarda separado para no requerir migraciones de columnas en instalaciones existentes.
    """

    __tablename__ = "comparaciones_price_checks"
    __table_args__ = (
        UniqueConstraint("comparacion_id", name="uq_price_check_comparacion_id"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    comparacion_id = Column(Integer, ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), nullable=False, index=True)
    last_checked_at = Column(DateTime, default=datetime.utcnow, index=True)
    last_amazon_price = Column(Float, nullable=True)
    last_supplier_price = Column(Float, nullable=True)
    amazon_available = Column(Boolean, nullable=False, server_default="true", default=True)
    proveedor_available = Column(Boolean, nullable=False, server_default="true", default=True)
    last_amazon_seller = Column(String(120), nullable=True)
    bsr = Column(Integer, nullable=True)
    bsr_categoria = Column(String(200), nullable=True)
    badge_compras = Column(Integer, nullable=True)   # valor mínimo del bucket (ej. 1000 para "1K+")
    num_reseñas = Column(Integer, nullable=True)
    is_best_seller = Column(Boolean, nullable=False, server_default="false", default=False)
    price_de = Column(Float, nullable=True)
    price_fr = Column(Float, nullable=True)
    price_it = Column(Float, nullable=True)
    price_uk = Column(Float, nullable=True)
    price_nl = Column(Float, nullable=True)
    price_pl = Column(Float, nullable=True)
    price_se = Column(Float, nullable=True)
    price_be = Column(Float, nullable=True)
    price_tr = Column(Float, nullable=True)
    available_de = Column(Boolean, nullable=True)
    available_fr = Column(Boolean, nullable=True)
    available_it = Column(Boolean, nullable=True)
    available_uk = Column(Boolean, nullable=True)
    available_nl = Column(Boolean, nullable=True)
    available_pl = Column(Boolean, nullable=True)
    available_se = Column(Boolean, nullable=True)
    available_be = Column(Boolean, nullable=True)
    available_tr = Column(Boolean, nullable=True)
    peso_g   = Column(Integer, nullable=True)
    largo_cm = Column(Float, nullable=True)
    ancho_cm = Column(Float, nullable=True)
    alto_cm  = Column(Float, nullable=True)
    num_variaciones = Column(Integer, nullable=True)  # variaciones del listado padre (BSR agregado)


class ComparacionPriceHistory(Base):
    """Historial de precios de cada comprobación.

    Cada vez que se ejecuta el comprobador se añade una fila con los precios
    encontrados (o None/no-disponible).
    """

    __tablename__ = "comparaciones_price_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    comparacion_id = Column(Integer, ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), nullable=False, index=True)
    checked_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    amazon_price = Column(Float, nullable=True)
    supplier_price = Column(Float, nullable=True)
    amazon_available = Column(Boolean, nullable=False, default=True)
    proveedor_available = Column(Boolean, nullable=False, default=True)
    price_de = Column(Float, nullable=True)
    price_fr = Column(Float, nullable=True)
    price_it = Column(Float, nullable=True)
    price_uk = Column(Float, nullable=True)
    price_nl = Column(Float, nullable=True)
    price_pl = Column(Float, nullable=True)
    price_se = Column(Float, nullable=True)
    price_be = Column(Float, nullable=True)
    price_tr = Column(Float, nullable=True)
    available_de = Column(Boolean, nullable=True)
    available_fr = Column(Boolean, nullable=True)
    available_it = Column(Boolean, nullable=True)
    available_uk = Column(Boolean, nullable=True)
    available_nl = Column(Boolean, nullable=True)
    available_pl = Column(Boolean, nullable=True)
    available_se = Column(Boolean, nullable=True)
    available_be = Column(Boolean, nullable=True)
    available_tr = Column(Boolean, nullable=True)


class ComparacionFBA(Base):
    """Lista de comparaciones movidas a FBA desde la UI."""

    __tablename__ = "comparaciones_fba"
    __table_args__ = (
        UniqueConstraint("comparacion_id", "user_id", name="uq_comparaciones_fba_comparacion_user"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    comparacion_id = Column(Integer, ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), nullable=False, index=True)
    aprobado_id = Column(String, ForeignKey("productos_aprobados.id", ondelete="SET NULL"), nullable=True, index=True)
    fecha_creacion = Column(DateTime, default=datetime.utcnow, index=True)
    precio_subida = Column(Float, nullable=True)
    precio_min = Column(Float, nullable=True)
    precio_max = Column(Float, nullable=True)
    en_revision_diaria = Column(Boolean, default=False, nullable=False, index=True)
    marketplaces = Column(JSON, nullable=True)          # lista de mercados: ["amazon.es", "amazon.de", ...]
    precios_por_mercado = Column(JSON, nullable=True)   # {mercado: {subida, min, max}}


class ComparacionFBM(Base):
    """Lista de comparaciones movidas a FBM desde la UI."""

    __tablename__ = "comparaciones_fbm"
    __table_args__ = (
        UniqueConstraint("comparacion_id", "user_id", name="uq_comparaciones_fbm_comparacion_user"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    comparacion_id = Column(Integer, ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), nullable=False, index=True)
    aprobado_id = Column(String, ForeignKey("productos_aprobados.id", ondelete="SET NULL"), nullable=True, index=True)
    fecha_creacion = Column(DateTime, default=datetime.utcnow, index=True)
    precio_subida = Column(Float, nullable=True)
    precio_min = Column(Float, nullable=True)
    precio_max = Column(Float, nullable=True)
    en_revision_diaria = Column(Boolean, default=False, nullable=False, index=True)
    marketplaces = Column(JSON, nullable=True)          # lista de mercados: ["amazon.es", "amazon.de", ...]
    precios_por_mercado = Column(JSON, nullable=True)   # {mercado: {subida, min, max}}


class MetricasMonitorizacion(Base):
    """Tabla para almacenar métricas de monitorización del sistema cada 15 minutos"""
    __tablename__ = "metricas_monitorizacion"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    
    # Métricas de scraping
    productos_scrapeados_total: Mapped[int] = mapped_column(Integer, default=0)
    productos_scrapeados_ultimos_15m: Mapped[int] = mapped_column(Integer, default=0)
    productos_comparados_total: Mapped[int] = mapped_column(Integer, default=0)
    productos_comparados_ultimos_15m: Mapped[int] = mapped_column(Integer, default=0)
    velocidad_scraping: Mapped[float] = mapped_column(Float, default=0.0)  # productos/minuto
    
    # 🆕 MÉTRICAS DE PRODUCTOS EXITOSOS/APROBADOS
    productos_aprobados_total: Mapped[int] = mapped_column(Integer, default=0)
    productos_aprobados_ultimos_15m: Mapped[int] = mapped_column(Integer, default=0)
    productos_rentables_total: Mapped[int] = mapped_column(Integer, default=0)  # Comparaciones rentables
    productos_rentables_ultimos_15m: Mapped[int] = mapped_column(Integer, default=0)
    tasa_exito_comparacion: Mapped[float] = mapped_column(Float, default=0.0)  # % de comparaciones rentables
    tasa_aprobacion: Mapped[float] = mapped_column(Float, default=0.0)  # % productos que llegan a aprobados
    tiempo_promedio_entre_aciertos: Mapped[float] = mapped_column(Float, default=0.0)  # minutos entre productos exitosos
    
    # 🆕 MÉTRICAS DE RENDIMIENTO DEL SCRAPER
    productos_fallidos_total: Mapped[int] = mapped_column(Integer, default=0)
    productos_fallidos_ultimos_15m: Mapped[int] = mapped_column(Integer, default=0)
    urls_procesadas_total: Mapped[int] = mapped_column(Integer, default=0)
    urls_procesadas_ultimos_15m: Mapped[int] = mapped_column(Integer, default=0)
    urls_fallidas_total: Mapped[int] = mapped_column(Integer, default=0)
    tasa_exito_scraping: Mapped[float] = mapped_column(Float, default=0.0)  # % URLs scrapeadas exitosamente
    
    # Scrapers activos
    scrapers_generales_activos: Mapped[int] = mapped_column(Integer, default=0)
    scrapers_amazon_activos: Mapped[int] = mapped_column(Integer, default=0)
    total_scrapers_activos: Mapped[int] = mapped_column(Integer, default=0)
    
    # Recursos del sistema
    cpu_porcentaje: Mapped[float] = mapped_column(Float, default=0.0)
    ram_usada_mb: Mapped[float] = mapped_column(Float, default=0.0)
    ram_total_mb: Mapped[float] = mapped_column(Float, default=0.0)
    ram_porcentaje: Mapped[float] = mapped_column(Float, default=0.0)
    disco_usado_gb: Mapped[float] = mapped_column(Float, default=0.0)
    disco_total_gb: Mapped[float] = mapped_column(Float, default=0.0)
    disco_porcentaje: Mapped[float] = mapped_column(Float, default=0.0)
    
    # Procesos activos
    procesos_playwright: Mapped[int] = mapped_column(Integer, default=0)
    procesos_chrome: Mapped[int] = mapped_column(Integer, default=0)
    procesos_python: Mapped[int] = mapped_column(Integer, default=0)


class ProductoEnProceso(Base):
    """Tabla para evitar que múltiples scrapers procesen el mismo producto simultáneamente"""
    __tablename__ = "productos_en_proceso"
    __table_args__ = (
        UniqueConstraint("producto_id", name="uq_producto_en_proceso"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    producto_id: Mapped[str] = mapped_column(String, ForeignKey("productos_scrapeados.id"), nullable=False)
    scraper_id: Mapped[str] = mapped_column(String, nullable=False)  # UUID del scraper que lo tiene
    fecha_inicio: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    estado: Mapped[str] = mapped_column(String, default="procesando")  # procesando, completado, fallido


class UrlEnProceso(Base):
    """Lock distribuido para evitar que múltiples workers procesen la misma URL a la vez.

    Se apoya en un UniqueConstraint sobre `url` para que el claim sea atómico.
    """

    __tablename__ = "urls_en_proceso"
    __table_args__ = (
        UniqueConstraint("url", name="uq_url_en_proceso"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    url: Mapped[str] = mapped_column(String, nullable=False)
    scraper_id: Mapped[str] = mapped_column(String, nullable=False)
    fecha_inicio: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    estado: Mapped[str] = mapped_column(String, default="procesando")


class ComparacionEvento(Base):
    """Evento simple para métricas de comparaciones (intentadas, eliminadas manualmente, etc.)."""

    __tablename__ = "comparaciones_eventos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tipo: Mapped[str] = mapped_column(String, index=True)  # intentada | eliminada_manual
    producto_id: Mapped[str | None] = mapped_column(String, ForeignKey("productos_scrapeados.id"), nullable=True)
    comparacion_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("comparaciones_amazon.id", ondelete="SET NULL"), nullable=True)
    amazon_url: Mapped[str | None] = mapped_column(String, nullable=True)
    amazon_nombre: Mapped[str | None] = mapped_column(String, nullable=True)
    razon: Mapped[str | None] = mapped_column(String, nullable=True)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class ScraperUrlsProgress(Base):
    """Estado agregado del progreso del scraper sobre la lista de URLs.

    Se usa para mostrar en el panel de monitorización: X/Y, última URL y vueltas.
    """

    __tablename__ = "scraper_urls_progress"

    key: Mapped[str] = mapped_column(String, primary_key=True)  # p.ej. "general"
    total_urls: Mapped[int] = mapped_column(Integer, default=0)
    processed_urls: Mapped[int] = mapped_column(Integer, default=0)
    ok_urls: Mapped[int] = mapped_column(Integer, default=0)
    fail_urls: Mapped[int] = mapped_column(Integer, default=0)
    vuelta_actual: Mapped[int] = mapped_column(Integer, default=1)

    last_url: Mapped[str | None] = mapped_column(String, nullable=True)
    last_estado: Mapped[str | None] = mapped_column(String, nullable=True)  # completado|fallido

    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class WorkerDevice(Base):
    """Dispositivos (workers) externos que ayudan al servidor.

    El acceso del worker se autentica con una clave compartida *por dispositivo* (hash en BD).
    """

    __tablename__ = "worker_devices"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String, nullable=False)

    access_key_hash: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    access_key_plain: Mapped[str | None] = mapped_column(String, nullable=True)
    access_key_plain_temp: Mapped[str | None] = mapped_column(String, nullable=True)
    access_key_plain_temp_expires: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    mode: Mapped[str] = mapped_column(String, default="off")  # off|normal|amazon|both
    automation_profile: Mapped[str] = mapped_column(String, default="manual")  # manual|ligero|medio|alto|extremo

    normal_concurrency: Mapped[int] = mapped_column(Integer, default=1)
    amazon_processes: Mapped[int] = mapped_column(Integer, default=1)
    sleep_seconds: Mapped[int] = mapped_column(Integer, default=60)
    url_order: Mapped[str] = mapped_column(String, default="mixto")  # mixto | proveedor:<name> | personalizado:<json>
    # "manual" → respeta url_order; "demand" → el algoritmo de demanda decide el orden automáticamente
    url_order_mode: Mapped[str] = mapped_column(String, default="manual")
    # Región que este worker debe scrappear (ej: "es", "pt"). Vacío = sin filtro de región.
    region: Mapped[str | None] = mapped_column(String(10), nullable=True, default=None)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    automation_last_adjusted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    last_ip: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Métricas (reportadas por el worker vía /worker/heartbeat)
    cpu_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    cpu_cores: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ram_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ram_used_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ram_total_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ram_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    uptime_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_heartbeat: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    os_platform: Mapped[str | None] = mapped_column(String, nullable=True)  # "Windows", "Linux", "Darwin"


class WorkerCommand(Base):
    """Órdenes puntuales enviadas desde el panel a un worker.

    Ej: ejecutar una tarea de normal/amazon ahora, aunque el modo esté en off.
    """

    __tablename__ = "worker_commands"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(String, ForeignKey("worker_devices.id", ondelete="CASCADE"), index=True)

    command: Mapped[str] = mapped_column(String, nullable=False)  # run_normal_once|run_amazon_once|run_both_once
    status: Mapped[str] = mapped_column(String, default="queued", index=True)  # queued|sent|done|failed
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class WorkerReportReceipt(Base):
    """Recibo idempotente para reportes del worker.

    Permite reintentos seguros cuando el worker pierde conexión: si el mismo
    `idempotency_key` llega de nuevo, el servidor no duplicará inserts/eventos.
    """

    __tablename__ = "worker_report_receipts"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_worker_report_idempotency_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(String, nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String, ForeignKey("worker_devices.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String, nullable=False, index=True)  # normal|amazon
    status: Mapped[str] = mapped_column(String, default="started", index=True)  # started|done|failed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    response: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class DomainConfig(Base):
    __tablename__ = "domain_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    domain: Mapped[str] = mapped_column(String(length=255), unique=True, index=True, nullable=False)
    scrape_script: Mapped[str] = mapped_column(Text, nullable=False, default="")
    normalize_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    scrape_script_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False, index=True)


class Notificacion(Base):
    """Notificaciones para el usuario: cambios de precio, no-disponibles, errores críticos."""

    __tablename__ = "notificaciones"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    tipo = Column(String, nullable=False, index=True)
    # Tipos: precio_cambio | no_disponible | error_critico | scraper_error | sistema
    titulo = Column(String, nullable=False)
    mensaje = Column(String, nullable=False)
    nivel = Column(String, nullable=False, default="warning")  # info | warning | error | critical
    leida = Column(Boolean, nullable=False, default=False, index=True)
    comparacion_id = Column(Integer, ForeignKey("comparaciones_amazon.id", ondelete="SET NULL"), nullable=True)
    datos_extra = Column(String, nullable=True)  # JSON con datos adicionales
    fecha = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class AccountingLiquidation(Base):
    """Liquidaciones para la pestaña de Contabilidad (por usuario)."""

    __tablename__ = "accounting_liquidations"
    __table_args__ = (
        UniqueConstraint("user_id", "marketplace", "number", name="uq_accounting_liquidations_user_marketplace_number"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)

    number = Column(Integer, nullable=False)  # visible como #1, #2...
    start = Column(Date, nullable=False)
    end = Column(Date, nullable=True)
    status = Column(String, nullable=False, default="open", index=True)  # open | paid
    marketplace = Column(String, nullable=True, index=True)  # amazon.es | amazon.fr | ...

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class AccountingMovement(Base):
    """Movimientos (ingresos/gastos) para Contabilidad (por usuario)."""

    __tablename__ = "accounting_movements"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    liquidation_id = Column(String, ForeignKey("accounting_liquidations.id", ondelete="CASCADE"), nullable=False, index=True)

    type = Column(String, nullable=False, index=True)  # liquidation | expense
    date = Column(Date, nullable=False, index=True)
    amount = Column(Float, nullable=False)

    channel = Column(String, nullable=False, default="")
    category = Column(String, nullable=True)
    description = Column(String, nullable=False, default="")
    amazon_aligned = Column(Boolean, nullable=False, default=True)
    marketplace = Column(String, nullable=True, index=True)  # amazon.es | amazon.fr | ...
    meta = Column(JSON, nullable=True)

    iva_pct = Column(Float, nullable=True)
    iva_amount = Column(Float, nullable=True)
    iva_base = Column(Float, nullable=True)
    iva_nota = Column(String, nullable=True)

    attachment_path = Column(String, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class AccountingSnapshot(Base):
    """Snapshots diarios de Contabilidad (por usuario).

    Guardamos un backup por fecha (p.ej. ayer) con el estado completo de
    liquidaciones + movimientos para poder consultar/restaurar.
    """

    __tablename__ = "accounting_snapshots"
    __table_args__ = (
        UniqueConstraint("user_id", "snapshot_date", name="uq_accounting_snapshots_user_date"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)

    snapshot_date = Column(Date, nullable=False, index=True)
    data = Column(JSON, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)

class ContactLead(Base):
    __tablename__ = "contact_leads"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(length=120), nullable=False)
    email: Mapped[str] = mapped_column(String(length=120), nullable=False)
    phone: Mapped[str] = mapped_column(String(length=50), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    status: Mapped[str] = mapped_column(String(length=20), default="new") # new, contacted, closed


class WaitlistEntry(Base):
    __tablename__ = "waitlist"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(length=120), nullable=False)
    email: Mapped[str] = mapped_column(String(length=120), unique=True, index=True, nullable=False)
    seller: Mapped[str | None] = mapped_column(String(length=120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    key: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_used: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    uses_count: Mapped[int] = mapped_column(Integer, default=0)
    uses_limit: Mapped[int] = mapped_column(Integer, default=1000)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class BillingConfig(Base):
    __tablename__ = "billing_configs"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_billing_configs_user_id"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Perfil fiscal
    legal_name: Mapped[str | None] = mapped_column(String(length=200), nullable=True)
    nif_cif: Mapped[str | None] = mapped_column(String(length=30), nullable=True)
    address_street: Mapped[str | None] = mapped_column(String(length=200), nullable=True)
    address_number: Mapped[str | None] = mapped_column(String(length=20), nullable=True)
    address_zip: Mapped[str | None] = mapped_column(String(length=20), nullable=True)
    address_city: Mapped[str | None] = mapped_column(String(length=100), nullable=True)
    address_country: Mapped[str | None] = mapped_column(String(length=100), nullable=True, default="España")
    vat_intracomunitario: Mapped[str | None] = mapped_column(String(length=30), nullable=True)

    # Impuestos
    iva_default: Mapped[float] = mapped_column(Float, default=21.0, nullable=False)
    recargo_equivalencia: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    currency: Mapped[str] = mapped_column(String(length=10), default="EUR", nullable=False)

    # Numeración
    invoice_prefix: Mapped[str | None] = mapped_column(String(length=20), nullable=True, default="FAC-")
    invoice_next_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("movement_id", name="uq_invoices_movement_id"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    movement_id: Mapped[str] = mapped_column(String, ForeignKey("accounting_movements.id", ondelete="CASCADE"), nullable=False, index=True)

    invoice_number: Mapped[str] = mapped_column(String(length=50), nullable=False)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)

    # Producto
    product_description: Mapped[str] = mapped_column(String(length=500), nullable=False, default="")
    quantity: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    unit_price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    discount_pct: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Impuestos
    iva_pct: Mapped[float] = mapped_column(Float, nullable=False, default=21.0)
    irpf_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    iva_exento: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Pedido
    order_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    amazon_order_id: Mapped[str | None] = mapped_column(String(length=30), nullable=True)

    # Pago
    payment_method: Mapped[str] = mapped_column(String(length=50), nullable=False, default="Transferencia")
    shipping_cost: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Totales calculados
    subtotal: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    iva_amount: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    irpf_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    total: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Snapshot del vendedor
    seller_legal_name: Mapped[str | None] = mapped_column(String(length=200), nullable=True)
    seller_nif_cif: Mapped[str | None] = mapped_column(String(length=30), nullable=True)
    seller_address: Mapped[str | None] = mapped_column(String(length=500), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class NotaUsuario(Base):
    """Notas privadas por usuario (pizarra con dibujo y texto)."""

    __tablename__ = "notas_usuario"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    titulo: Mapped[str] = mapped_column(String(200), nullable=False, default="Nueva nota")
    texto: Mapped[str | None] = mapped_column(Text, nullable=True)
    canvas_data: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON array de trazos
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class BsrSnapshot(Base):
    __tablename__ = "bsr_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    comparacion_id = Column(Integer, ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), index=True)
    asin = Column(String(20), nullable=False, index=True)
    bsr = Column(Integer, nullable=False)
    bsr_categoria = Column(String(200), nullable=True)
    badge_compras = Column(Integer, nullable=True)
    num_reseñas = Column(Integer, nullable=True)
    precio = Column(Float, nullable=True)
    checked_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class BsrCalibrationData(Base):
    __tablename__ = "bsr_calibration_data"

    id = Column(Integer, primary_key=True, autoincrement=True)
    comparacion_id = Column(Integer, ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), index=True)
    asin = Column(String(20), nullable=False, index=True)
    bsr_en_el_momento = Column(Integer, nullable=False)
    categoria = Column(String(200), nullable=True)
    mercado = Column(String(10), default="amazon.es")
    ventas_reales_mes = Column(Integer, nullable=False)
    fuente = Column(String(30), nullable=False)  # "badge_amazon" | "usuario_manual"
    usuario_id = Column(Integer, ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    checked_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class CategoryMultiplier(Base):
    __tablename__ = "category_multipliers"
    __table_args__ = (UniqueConstraint("categoria_raw", "mercado"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    categoria_raw = Column(String(200), nullable=False, index=True)
    mercado = Column(String(10), nullable=False, default="amazon.es")
    ratio = Column(Float, nullable=False)
    num_samples = Column(Integer, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Sugerencia(Base):
    """Sugerencias de mejora enviadas por los usuarios."""

    __tablename__ = "sugerencias"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class Reclamacion(Base):
    """Reclamaciones enviadas por los usuarios."""

    __tablename__ = "reclamaciones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class ProductoIgnoradoUsuario(Base):
    """El usuario ha ignorado esta comparación: no se le vuelve a mostrar."""

    __tablename__ = "productos_ignorados_usuario"
    __table_args__ = (
        UniqueConstraint("user_id", "comparacion_id", name="uq_ignorado_user_comp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    comparacion_id: Mapped[int] = mapped_column(Integer, ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)


class ParejaProductoBaneada(Base):
    """Pareja (producto_scrapeado + url_amazon) baneada por votos de usuarios."""

    __tablename__ = "parejas_producto_baneadas"
    __table_args__ = (
        UniqueConstraint("producto_id", "amazon_url", name="uq_pareja_baneada"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    producto_id: Mapped[str] = mapped_column(String, ForeignKey("productos_scrapeados.id", ondelete="CASCADE"), nullable=False, index=True)
    amazon_url: Mapped[str] = mapped_column(String, nullable=False, index=True)
    votos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)


class UserActivity(Base):
    """Registro de actividad del usuario en el panel: páginas visitadas, tiempo, acciones."""

    __tablename__ = "user_activity"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    # Tipo de evento: "tab_visit", "tab_leave", "action"
    event_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    # Nombre del tab (monitor, webs, users, ceo…) o null si es acción global
    tab: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    # Para event_type="action": nombre de la acción (change_password, export, plan_change…)
    action: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Segundos que el usuario estuvo en el tab (solo en tab_leave)
    duration_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Datos extra en JSON (p.ej. plan anterior/nuevo en cambio de plan)
    extra: Mapped[str | None] = mapped_column(Text, nullable=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class UserProductView(Base):
    """Registro de qué productos (comparaciones) ha visto cada usuario."""

    __tablename__ = "user_product_views"
    __table_args__ = (
        UniqueConstraint("user_id", "comparacion_id", name="uq_upv_user_comp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    comparacion_id: Mapped[int] = mapped_column(Integer, ForeignKey("comparaciones_amazon.id", ondelete="CASCADE"), nullable=False, index=True)
    proveedor: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    view_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
