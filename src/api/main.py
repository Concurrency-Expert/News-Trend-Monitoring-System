"""FastAPI application entrypoint, lifespan management, and health endpoint."""

from contextlib import asynccontextmanager
import logging
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.routes import router as api_router
from src.api.schemas import HealthResponse
from src.database.mongo_client import (
    close_mongo_client,
    ensure_all_indexes,
    ping_database,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Initialize MongoDB indexes on startup and close client pool on shutdown."""
    try:
        ensure_all_indexes()
    except Exception as exc:
        logger.warning("MongoDB index initialization skipped on startup: %s", exc)
    try:
        yield
    finally:
        close_mongo_client()


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    application = FastAPI(
        title="News Trend Monitoring API",
        version="1.0.0",
        description=(
            "REST API service serving Indonesian news trend analytics, "
            "topic clusters, historical volumes, and source articles."
        ),
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    @application.get("/health", response_model=HealthResponse, tags=["Health"])
    def health_check() -> HealthResponse:
        """Report service and MongoDB connectivity status."""
        connected = ping_database()
        return HealthResponse(
            status="ok" if connected else "degraded",
            database="connected" if connected else "disconnected",
        )

    application.include_router(api_router)
    return application


app = create_app()
