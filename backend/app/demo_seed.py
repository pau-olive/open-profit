"""Datos de demostración inventados para Open Profit.

Se ejecuta al arrancar el backend con KS_DEMO_MODE=1 y solo rellena la base de
datos si está vacía (no hay usuarios). Todo lo que crea es ficticio: tiendas,
productos, ASIN, precios, movimientos contables y dispositivos.

Uso manual:  python -m app.demo_seed
"""

from __future__ import annotations

import asyncio
import logging
import random
import uuid
from datetime import date, datetime, timedelta

from fastapi_users.password import PasswordHelper
from sqlalchemy import func, select

from app.database import AsyncSessionLocal, Base, engine
from app.models import (
    AccountingLiquidation,
    AccountingMovement,
    BsrSnapshot,
    ComparacionAmazon,
    ComparacionFBA,
    ComparacionFBM,
    ComparacionPriceCheck,
    ComparacionPriceHistory,
    DiscountCode,
    MetricasMonitorizacion,
    NotaUsuario,
    Notificacion,
    ProductoScrapeado,
    User,
    WorkerDevice,
)
from app.rentabilidad_calculator import calcular_fba_fee, calcular_rentabilidad

logger = logging.getLogger(__name__)

DEMO_ADMIN = {"email": "admin@example.com", "username": "admin", "password": "admin-open-profit"}
DEMO_USER = {"email": "demo@example.com", "username": "demo", "password": "demo-open-profit"}

# Tiendas inventadas (dominios .example, reservados: nunca existen)
TIENDAS = ["electrohogar.example", "megabazar.example", "deportesur.example"]

# nombre, categoría BSR, precio proveedor, precio Amazon ES, peso g, (largo, ancho, alto) cm
PRODUCTOS = [
    ("Auriculares inalámbricos Bluetooth 5.3 con estuche de carga", "Electrónica", 18.90, 34.99, 180, (10, 8, 5)),
    ("Hervidor eléctrico de acero inoxidable 1,7 L", "Hogar y cocina", 15.50, 29.95, 1100, (24, 18, 22)),
    ("Lámpara de escritorio LED regulable con puerto USB", "Iluminación", 12.99, 27.49, 650, (35, 15, 8)),
    ("Juego de 3 sartenes antiadherentes de aluminio forjado", "Hogar y cocina", 24.90, 49.99, 2400, (30, 30, 12)),
    ("Esterilla de yoga antideslizante 6 mm con correa", "Deportes y aire libre", 9.95, 22.90, 900, (62, 14, 14)),
    ("Báscula de baño digital de vidrio templado", "Salud y cuidado personal", 8.49, 19.99, 1300, (30, 30, 3)),
    ("Cargador USB-C 65 W GaN con dos puertos", "Electrónica", 16.90, 32.99, 120, (6, 5, 3)),
    ("Mancuernas ajustables 2 x 5 kg con estuche", "Deportes y aire libre", 21.00, 39.90, 10500, (40, 20, 15)),
    ("Robot aspirador compacto con mapeo por giroscopio", "Hogar y cocina", 89.00, 149.00, 3200, (35, 35, 9)),
    ("Teclado mecánico compacto 75 % retroiluminado", "Informática", 29.90, 54.99, 850, (33, 13, 4)),
    ("Botella térmica de acero 750 ml sin BPA", "Deportes y aire libre", 7.20, 17.95, 380, (27, 8, 8)),
    ("Ratón inalámbrico ergonómico vertical", "Informática", 11.50, 24.99, 140, (12, 8, 7)),
    ("Freidora de aire 4 L con pantalla táctil", "Hogar y cocina", 42.00, 74.99, 4300, (30, 28, 32)),
    ("Cepillo de dientes eléctrico sónico con 4 cabezales", "Salud y cuidado personal", 14.90, 29.99, 300, (25, 8, 5)),
    ("Organizador de cables de silicona (pack de 10)", "Informática", 2.10, 8.99, 60, (12, 8, 2)),
    ("Altavoz Bluetooth resistente al agua IPX7", "Electrónica", 19.90, 25.99, 450, (18, 7, 7)),
    ("Tostadora de 2 ranuras con función descongelar", "Hogar y cocina", 17.90, 21.99, 1400, (28, 17, 19)),
    ("Banda elástica de resistencia (set de 5 niveles)", "Deportes y aire libre", 4.50, 14.99, 250, (18, 12, 4)),
]

MERCADOS = ["de", "fr", "it", "uk", "nl", "pl", "se", "be", "tr"]
FACTOR_MERCADO = {"de": 1.04, "fr": 1.06, "it": 1.03, "uk": 0.98, "nl": 1.08, "pl": 0.93, "se": 1.10, "be": 1.07, "tr": 0.88}


def _asin(i: int) -> str:
    return f"B0DEMO{i:04d}"


def _imagen(i: int) -> str:
    return f"/assets/demo/producto-{i % 6}.svg"


async def _crear_usuarios(session) -> tuple[User, User]:
    ph = PasswordHelper()
    admin = User(
        email=DEMO_ADMIN["email"], username=DEMO_ADMIN["username"], hashed_password=ph.hash(DEMO_ADMIN["password"]),
        is_active=True, is_superuser=True, is_verified=True, role="admin", plan="pro",
        display_name="Administración demo", country="ES",
    )
    demo = User(
        email=DEMO_USER["email"], username=DEMO_USER["username"], hashed_password=ph.hash(DEMO_USER["password"]),
        is_active=True, is_superuser=False, is_verified=True, role="vendedor", plan="premium",
        display_name="Vendedora demo", seller_account_name="Tienda Demo SL", country="ES",
    )
    session.add_all([admin, demo])
    # Algunos usuarios inventados para que el panel de administración tenga contenido
    for n, (nombre, plan, dias) in enumerate([
        ("Laura Demo", "gratis", 40), ("Marcos Prueba", "premium", 25), ("Nuria Ejemplo", "gratis", 12),
        ("Óscar Ficticio", "pro", 8), ("Sara Inventada", "premium", 3),
    ]):
        session.add(User(
            email=f"usuario{n + 1}@example.com", username=f"usuario{n + 1}", hashed_password=ph.hash(uuid.uuid4().hex),
            is_active=True, is_superuser=False, is_verified=True, role="vendedor", plan=plan,
            display_name=nombre, created_at=datetime.utcnow() - timedelta(days=dias),
        ))
    await session.flush()
    return admin, demo


async def _crear_productos(session, rng: random.Random) -> list[ComparacionAmazon]:
    ahora = datetime.utcnow()
    comps: list[ComparacionAmazon] = []
    for i, (nombre, categoria, p_prov, p_amz, peso, (l, a, h)) in enumerate(PRODUCTOS, start=1):
        tienda = TIENDAS[i % len(TIENDAS)]
        creado = ahora - timedelta(hours=i * 5 + rng.randint(0, 4))
        prod = ProductoScrapeado(
            id=str(uuid.uuid4()), nombre=nombre, imagen_url=_imagen(i),
            url_proveedor=f"https://www.{tienda}/p/{i:04d}", precio_proveedor=p_prov, proveedor=tienda,
            fecha_scraping=creado, created_at=creado, estado="comparado", ean=f"8400000{i:06d}",
            moneda="EUR", precio_original=p_prov, asin=_asin(i),
        )
        session.add(prod)
        await session.flush()

        fba_fee = calcular_fba_fee(peso, l, a, h)
        envio_fbm = 4.20 if peso < 2000 else 6.90
        r = calcular_rentabilidad(
            precio_amazon=p_amz, precio_proveedor=p_prov, costo_envio_fbm=envio_fbm, fba_fee_fijo=fba_fee,
        )
        comp = ComparacionAmazon(
            producto_id=prod.id, nombre=nombre, url=f"https://www.amazon.es/dp/{_asin(i)}", imagen=_imagen(i),
            precio=p_amz, similitud=round(rng.uniform(0.86, 0.99), 3), fecha_creacion=creado,
            precio_proveedor=p_prov, costo_envio_fbm=envio_fbm, fba_fee=fba_fee,
            beneficio_fbm=round(r["beneficio_fbm"], 2), margen_fbm=round(r["margen_fbm"], 2),
            beneficio_fba=round(r["beneficio_fba"], 2), margen_fba=round(r["margen_fba"], 2),
            rentable=r["rentable"], razon_rechazo=r["razon_rechazo"],
        )
        session.add(comp)
        await session.flush()
        comps.append(comp)

        bsr = rng.randint(800, 60000)
        precios = {m: round(p_amz * FACTOR_MERCADO[m] * rng.uniform(0.97, 1.03), 2) for m in MERCADOS}
        disponibles = {m: rng.random() > 0.15 for m in MERCADOS}
        session.add(ComparacionPriceCheck(
            comparacion_id=comp.id, last_checked_at=ahora - timedelta(minutes=rng.randint(5, 240)),
            last_amazon_price=p_amz, last_supplier_price=p_prov, amazon_available=True, proveedor_available=True,
            last_amazon_seller="Vendedor externo", bsr=bsr, bsr_categoria=categoria,
            badge_compras=rng.choice([None, 50, 100, 200, 500, 1000]), num_reseñas=rng.randint(15, 4200),
            is_best_seller=bsr < 1500, peso_g=peso, largo_cm=l, ancho_cm=a, alto_cm=h,
            **{f"price_{m}": precios[m] for m in MERCADOS},
            **{f"available_{m}": disponibles[m] for m in MERCADOS},
        ))
        # Historial de precios y BSR de los últimos 14 días
        for d in range(14, 0, -1):
            t = ahora - timedelta(days=d)
            p = round(p_amz * rng.uniform(0.94, 1.06), 2)
            session.add(ComparacionPriceHistory(
                comparacion_id=comp.id, checked_at=t, amazon_price=p, supplier_price=p_prov,
                amazon_available=True, proveedor_available=True,
                **{f"price_{m}": round(precios[m] * rng.uniform(0.95, 1.05), 2) for m in MERCADOS},
            ))
            for k in range(2):
                session.add(BsrSnapshot(
                    comparacion_id=comp.id, asin=_asin(i), bsr=max(50, int(bsr * rng.uniform(0.7, 1.3))),
                    bsr_categoria=categoria, precio=p, checked_at=t + timedelta(hours=k * 11),
                ))
    return comps


async def _crear_listas(session, demo: User, comps: list[ComparacionAmazon]) -> None:
    rentables = [c for c in comps if c.rentable != "no"]
    for c in rentables[:3]:
        session.add(ComparacionFBA(
            user_id=demo.id, comparacion_id=c.id, precio_subida=c.precio, precio_min=round(c.precio * 0.92, 2),
            precio_max=round(c.precio * 1.10, 2), en_revision_diaria=True, marketplaces=["amazon.es", "amazon.de"],
        ))
    for c in rentables[3:5]:
        session.add(ComparacionFBM(
            user_id=demo.id, comparacion_id=c.id, precio_subida=c.precio, precio_min=round(c.precio * 0.95, 2),
            precio_max=round(c.precio * 1.08, 2), en_revision_diaria=False, marketplaces=["amazon.es"],
        ))
    session.add(Notificacion(
        user_id=demo.id, tipo="precio_cambio", titulo="Ha bajado el precio en Amazon",
        mensaje=f"{rentables[0].nombre}: el precio en amazon.es ha bajado un 6 %.", nivel="warning",
        comparacion_id=rentables[0].id,
    ))
    session.add(Notificacion(
        user_id=demo.id, tipo="sistema", titulo="Bienvenida al modo demo",
        mensaje="Todos los datos de esta instalación son inventados.", nivel="info",
    ))


async def _crear_contabilidad(session, demo: User, rng: random.Random) -> None:
    hoy = date.today()
    for n in range(1, 5):
        inicio = hoy - timedelta(days=14 * (5 - n))
        fin = inicio + timedelta(days=13)
        liq = AccountingLiquidation(
            user_id=demo.id, number=n, start=inicio, end=fin if n < 4 else None,
            status="paid" if n < 4 else "open", marketplace="amazon.es",
        )
        session.add(liq)
        await session.flush()
        if n < 4:
            importe = round(rng.uniform(900, 1900), 2)
            session.add(AccountingMovement(
                user_id=demo.id, liquidation_id=liq.id, type="liquidation", date=fin, amount=importe,
                channel="Amazon", description=f"Liquidación #{n} amazon.es", marketplace="amazon.es",
            ))
        for desc, cat, lo, hi in [
            ("Compra de stock a proveedor", "Stock", 250, 700), ("Envíos a centro logístico", "Logística", 30, 90),
            ("Material de embalaje", "Embalaje", 15, 45),
        ]:
            base = round(rng.uniform(lo, hi), 2)
            iva = round(base * 0.21, 2)
            session.add(AccountingMovement(
                user_id=demo.id, liquidation_id=liq.id, type="expense",
                date=inicio + timedelta(days=rng.randint(0, 12)), amount=round(base + iva, 2),
                channel="Transferencia", category=cat, description=desc, marketplace="amazon.es",
                iva_pct=21.0, iva_amount=iva, iva_base=base,
            ))


async def _crear_sistema(session, rng: random.Random) -> None:
    ahora = datetime.utcnow()
    for nombre, so, modo, cores, ram in [
        ("servidor-local", "Linux", "both", 8, 16384), ("portatil-worker", "Windows", "normal", 4, 8192),
        ("mini-pc-worker", "Linux", "amazon", 4, 8192),
    ]:
        usada = int(ram * rng.uniform(0.35, 0.7))
        session.add(WorkerDevice(
            name=nombre, access_key_hash=uuid.uuid4().hex, enabled=True, mode=modo, automation_profile="medio",
            normal_concurrency=2, amazon_processes=1, sleep_seconds=60, last_seen=ahora, last_heartbeat=ahora,
            cpu_percent=round(rng.uniform(12, 55), 1), cpu_cores=cores, ram_mb=ram, ram_used_mb=usada,
            ram_total_mb=ram, ram_percent=round(usada / ram * 100, 1), uptime_seconds=rng.randint(3600, 400000),
            os_platform=so, region="es",
        ))
    total_s, total_c = 12000, 4100
    for k in range(96, 0, -1):
        total_s += rng.randint(20, 60)
        total_c += rng.randint(5, 20)
        session.add(MetricasMonitorizacion(
            timestamp=ahora - timedelta(minutes=15 * k),
            productos_scrapeados_total=total_s, productos_scrapeados_ultimos_15m=rng.randint(20, 60),
            productos_comparados_total=total_c, productos_comparados_ultimos_15m=rng.randint(5, 20),
            velocidad_scraping=round(rng.uniform(1.5, 4.0), 2), productos_rentables_total=len(PRODUCTOS),
            productos_rentables_ultimos_15m=rng.randint(0, 2), tasa_exito_comparacion=round(rng.uniform(4, 9), 2),
            tasa_exito_scraping=round(rng.uniform(88, 97), 2), urls_procesadas_total=total_s,
            urls_procesadas_ultimos_15m=rng.randint(20, 60), scrapers_generales_activos=2,
            scrapers_amazon_activos=1, total_scrapers_activos=3, cpu_porcentaje=round(rng.uniform(15, 60), 1),
            ram_usada_mb=round(rng.uniform(5000, 9000), 1), ram_total_mb=16384.0,
            ram_porcentaje=round(rng.uniform(30, 55), 1), disco_usado_gb=120.0, disco_total_gb=480.0,
            disco_porcentaje=25.0,
        ))
    session.add(DiscountCode(code="DEMO20", discount_type="percent", discount_value=20, max_uses=100, uses_count=7))
    session.add(DiscountCode(code="BIENVENIDA5", discount_type="fixed", discount_value=5, plan_required="premium"))


async def seed_if_empty() -> bool:
    """Crea los datos de demo si la base de datos no tiene usuarios. Devuelve True si los ha creado."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as session:
        if (await session.execute(select(func.count(User.id)))).scalar():
            return False
        rng = random.Random(42)
        admin, demo = await _crear_usuarios(session)
        comps = await _crear_productos(session, rng)
        await _crear_listas(session, demo, comps)
        await _crear_contabilidad(session, demo, rng)
        await _crear_sistema(session, rng)
        session.add(NotaUsuario(
            user_id=demo.id, titulo="Ideas para esta semana",
            texto="Revisar los productos con ROI > 40 %.\nPedir muestras del hervidor.\nComparar tarifas FBA de la freidora.",
        ))
        await session.commit()
    logger.info("Modo demo: datos de ejemplo creados (usuarios demo y admin)")
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    creado = asyncio.run(seed_if_empty())
    print("Datos de demo creados" if creado else "La base de datos ya tenía usuarios: no se ha tocado")
