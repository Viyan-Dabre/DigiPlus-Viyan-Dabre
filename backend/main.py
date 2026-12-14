"""FastAPI application entrypoint for SignalShift."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api.responses import register_exception_handlers
from backend.api.routes import router as api_router
from backend.config import DEFAULT_DB_PATH, PipelineConfig
from backend.pipeline import run_pipeline


def create_app(db_path: Optional[Path] = None, auto_run_if_missing: bool = True) -> FastAPI:
    """Create and configure the SignalShift FastAPI application."""
    target_db = db_path or DEFAULT_DB_PATH

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if auto_run_if_missing and not target_db.exists():
            cfg = PipelineConfig(db_path=target_db)
            if cfg.kpi_csv.exists() and cfg.cells_csv.exists() and cfg.maintenance_csv.exists():
                run_pipeline(cfg, persist=True)
        yield

    # Disable default OpenAPI/Swagger JSON doc routes so every JSON endpoint
    # strictly obeys the top-level handover_ref contract.
    app = FastAPI(
        title="SignalShift NOC API",
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.db_path = target_db

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)
    app.include_router(api_router)
    return app


app = create_app()
