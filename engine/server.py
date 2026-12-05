"""The web server: the API, the built web app."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from assistants.provider import AssistantUnavailable
from engine.application import Application
from engine.routes import router
from searches.saved import NotFound


def create_app(data_dir: Path, ui_dist: Path, host: str, port: int) -> FastAPI:
    """Everything one running Flat Finder is made of. The engine starts and stops with the server."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        application = Application(data_dir)
        app.state.services = application
        await application.start()
        if not ui_dist.exists():
            logging.warning("The web app is not built yet: run `npm run build` inside ui/")
        try:
            yield
        finally:
            await application.stop()

    app = FastAPI(
        title="Flat Finder",
        lifespan=lifespan,
        servers=[{"url": f"http://{host}:{port}"}],
    )
    app.include_router(router)
    if ui_dist.exists():
        app.mount("/", StaticFiles(directory=ui_dist, html=True))  # the web app; last, so it hides none of the API

    _never_cache(app)
    _explain_errors(app)
    return app


def _never_cache(app: FastAPI) -> None:
    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)
        if not request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-store"  # never show stale results or an old page
        return response


def _explain_errors(app: FastAPI) -> None:
    @app.exception_handler(NotFound)
    async def not_found(_, error: NotFound):
        return JSONResponse({"detail": str(error)}, status_code=404)

    @app.exception_handler(ValueError)
    async def bad_request(_, error: ValueError):
        return JSONResponse({"detail": str(error)}, status_code=400)

    @app.exception_handler(AssistantUnavailable)
    async def assistant_unavailable(_, error: AssistantUnavailable):
        return JSONResponse({"detail": str(error), "retry": True}, status_code=503)
