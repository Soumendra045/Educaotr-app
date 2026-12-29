import ssl
from typing import AsyncGenerator, Optional

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


class Base(DeclarativeBase):
    pass


class ErpBase(DeclarativeBase):
    """Separate DeclarativeBase for read-only ERP content tables (never auto-created locally)."""
    pass


def _build_connect_args(ssl_enabled: bool) -> dict:
    if not ssl_enabled:
        return {}
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    return {"ssl": ssl_ctx}


_connect_args = _build_connect_args(settings.DB_SSL_ENABLED)

async_engine: AsyncEngine = create_async_engine(
    settings.ASYNC_DATABASE_URL,
    pool_pre_ping=True,
    pool_recycle=settings.DB_POOL_RECYCLE,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    echo=settings.DB_ECHO,
    isolation_level="READ COMMITTED",
    connect_args=_connect_args,
)

AsyncSessionLocal = async_sessionmaker(
    bind=async_engine,
    expire_on_commit=False,
    class_=AsyncSession,
)

erp_async_engine: Optional[AsyncEngine] = None
ErpAsyncSessionLocal: Optional[async_sessionmaker[AsyncSession]] = None

if settings.ERP_ASYNC_DATABASE_URL:
    _erp_connect_args = _build_connect_args(settings.ERP_DB_SSL_ENABLED)
    erp_async_engine = create_async_engine(
        settings.ERP_ASYNC_DATABASE_URL,
        pool_pre_ping=True,
        pool_recycle=settings.DB_POOL_RECYCLE,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        echo=settings.DB_ECHO,
        isolation_level="READ COMMITTED",
        connect_args=_erp_connect_args,
    )
    ErpAsyncSessionLocal = async_sessionmaker(
        bind=erp_async_engine,
        expire_on_commit=False,
        class_=AsyncSession,
    )


async def get_async_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def get_erp_db() -> AsyncGenerator[AsyncSession, None]:
    if ErpAsyncSessionLocal is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ERP course content database (ERP_ASYNC_DATABASE_URL) is not configured.",
        )
    async with ErpAsyncSessionLocal() as session:
        yield session


async def dispose_engines() -> None:
    await async_engine.dispose()
    if erp_async_engine is not None:
        await erp_async_engine.dispose()
