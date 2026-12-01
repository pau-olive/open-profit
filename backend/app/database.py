from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from app.config import settings
from sqlalchemy.orm import declarative_base

engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_size=20,
    max_overflow=30,
    pool_timeout=15,
    pool_pre_ping=True,
    pool_recycle=300,
    # PgBouncer en modo transaction no soporta prepared statements
    connect_args={"prepared_statement_cache_size": 0},
)

AsyncSessionLocal = sessionmaker(
    bind=engine,
    expire_on_commit=False,
    class_=AsyncSession
)

async_session_maker = AsyncSessionLocal  # AÑADE ESTA LÍNEA

Base = declarative_base()


# Dependency para FastAPI
async def get_async_session() -> AsyncSession:
    """Generador de sesiones asíncronas para FastAPI Depends"""
    async with async_session_maker() as session:
        yield session