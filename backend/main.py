"""FastAPI application entrypoint for SignalShift."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api.responses import register_exception_handlers
from backend.api.routes import router as api_router
from backend.config import FRONTEND_DIST_DIR, PipelineConfig, resolve_db_path
from backend.pipeline import run_pipeline

_BLOCKED_EXTENSIONS = {".db", ".sqlite", ".sqlite3", ".csv"}


def create_app(
    db_path: Optional[Path] = None,
    auto_run_if_missing: Optional[bool] = None,
    frontend_dist: Optional[Path] = None,
    app_env: Optional[str] = None,
) -> FastAPI:
    """Create and configure the SignalShift FastAPI application."""
    env_mode = (app_env or os.getenv("APP_ENV", "development")).strip().lower()
    is_production = env_mode == "production"
    target_db = db_path or resolve_db_path(env_mode)
    should_auto_run = (
        False
        if is_production
        else (True if auto_run_if_missing is None else auto_run_if_missing)
    )
    dist_dir = (frontend_dist or FRONTEND_DIST_DIR).resolve()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if should_auto_run and not target_db.exists():
            cfg = PipelineConfig(db_path=target_db)
            if (
                cfg.kpi_csv.exists()
                and cfg.cells_csv.exists()
                and cfg.maintenance_csv.exists()
            ):
                run_pipeline(cfg, persist=True)
        yield

    # Disable default OpenAPI/Swagger JSON doc routes so every JSON endpoint
    # strictly obeys the top-level handover_ref contract.
    app = FastAPI(
        title="SignalShift NOC API",
        debug=False,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.db_path = target_db
    app.state.app_env = env_mode
    app.state.is_production = is_production

    if is_production:
        cors_raw = os.getenv("CORS_ORIGINS", "")
        allow_origins = [o.strip() for o in cors_raw.split(",") if o.strip()]
        allow_methods = ["GET", "HEAD", "OPTIONS"]
    else:
        allow_origins = ["*"]
        allow_methods = ["*"]

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=False,
        allow_methods=allow_methods,
        allow_headers=["*"],
    )

    register_exception_handlers(app)
    app.include_router(api_router)

    # Serve compiled React frontend if frontend/dist exists (e.g. Docker/Render production).
    index_html = dist_dir / "index.html"
    if dist_dir.exists() and index_html.is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists() and assets_dir.is_dir():
            app.mount(
                "/assets",
                StaticFiles(directory=str(assets_dir)),
                name="frontend-assets",
            )

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            # Never return index.html for missing API endpoints or disabled docs routes
            if (
                full_path == "api"
                or full_path.startswith("api/")
                or full_path in {"openapi.json", "docs", "redoc", "docs/oauth2-redirect"}
            ):
                raise HTTPException(status_code=404, detail="Not Found")

            if full_path:
                candidate = (dist_dir / full_path).resolve()
                if not candidate.is_relative_to(dist_dir):
                    raise HTTPException(status_code=404, detail="Not Found")
                if candidate.suffix.lower() in _BLOCKED_EXTENSIONS:
                    raise HTTPException(status_code=404, detail="Not Found")
                if candidate.is_file():
                    return FileResponse(candidate)

            return FileResponse(index_html)

    return app


app = create_app()
