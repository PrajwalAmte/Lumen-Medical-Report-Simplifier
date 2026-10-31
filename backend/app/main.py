from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import admin, result, status, upload
from app.core.config import settings
from app.core.logging import get_logger, setup_logging
from app.db.init_db import init_db
from app.services.scheduler import start_scheduler, stop_scheduler

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    start_scheduler()
    yield
    stop_scheduler()


async def no_store_for_patient_data(request: Request, call_next):
    """Status and results are personal health data: never cache them in
    browsers' shared caches, proxies or CDNs."""
    response = await call_next(request)
    if request.url.path.startswith(("/result/", "/status/")):
        response.headers["Cache-Control"] = "private, no-store"
    return response


def create_app() -> FastAPI:
    setup_logging()
    app = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        description="Lumen API - Medical Report & Prescription Explainer",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        # Lumen authenticates with an X-API-Key header, not cookies; credentials
        # are also not allowed together with a wildcard origin.
        allow_credentials="*" not in settings.CORS_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.middleware("http")(no_store_for_patient_data)

    app.include_router(upload.router, tags=["upload"])
    app.include_router(status.router, tags=["status"])
    app.include_router(result.router, tags=["result"])
    app.include_router(admin.router, tags=["admin"])

    @app.get("/health")
    def health():
        return {"status": "ok", "app": settings.APP_NAME}

    return app


app = create_app()
