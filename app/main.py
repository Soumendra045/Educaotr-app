import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.api import api_router
from app.core.config import settings
from app.db.seed import seed_states
from app.db.session import Base, async_engine, dispose_engines, get_async_db
import app.models  # noqa: F401 - register all SQLAlchemy models on Base.metadata
from app.services.activity_log_service import (
    clear_request_context,
    init_request_context,
    is_request_audited,
    write_activity_log_isolated,
)

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s - %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        async with async_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await seed_states()
        logger.info("Async database initialized successfully.")
    except Exception as exc:
        logger.warning("Database initialization skipped or failed at startup: %s", exc)
    yield
    await dispose_engines()
    logger.info("Async database engines disposed.")


app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url="/api/v1/openapi.json" if settings.SHOW_DOCS else None,
    docs_url="/docs" if settings.SHOW_DOCS else None,
    redoc_url="/redoc" if settings.SHOW_DOCS else None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.parsed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def activity_audit_middleware(request: Request, call_next):
    ctx = init_request_context(request)
    try:
        response = await call_next(request)
        path = request.url.path
        method = request.method.upper()

        # Auto-log admin PDF/certificate views & exports, plus any unaudited admin mutations
        # Skip read-only list/search endpoints so browsing the table never spams activity_logs.
        is_read_only_search = (
            path == "/api/v1/admin/registration-requests"
            or path.endswith("/search")
            or path.startswith("/api/v1/admin/activity-logs")
        )
        if (
            path.startswith("/api/v1/admin/")
            and not is_read_only_search
            and response.status_code < 400
        ):
            is_pdf_export = path.endswith("/pdf") or "preview-pdf" in path or "export" in path
            is_mutation = method in ("POST", "PATCH", "PUT", "DELETE")

            if is_pdf_export:
                await write_activity_log_isolated(
                    module="users",
                    action_type="pii.export",
                    severity="warning",
                    status="success",
                    details={"status_code": response.status_code, "query": dict(request.query_params)},
                )
            elif is_mutation and not is_request_audited():
                await write_activity_log_isolated(
                    module="admin",
                    action_type=f"{method.lower()}.request",
                    severity="info",
                    status="success",
                    details={"status_code": response.status_code, "query": dict(request.query_params)},
                )

        response.headers["X-Request-ID"] = ctx["request_id"]
        return response
    finally:
        clear_request_context()


app.include_router(api_router, prefix="/api/v1")

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
if ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")


@app.get("/")
async def root():
    response = {"message": f"Welcome to {settings.PROJECT_NAME}"}
    if settings.SHOW_DOCS:
        response["docs"] = "/docs"
    return response


@app.get("/health")
async def health_check(db: AsyncSession = Depends(get_async_db)):
    try:
        await db.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}
    except Exception as exc:
        logger.error("Database health check failed: %s", exc)
        raise HTTPException(status_code=503, detail="Database unavailable")
