"""Flat Finder. Start it with `uv run main.py`, then open http://localhost:8765."""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from assistants.provider import AssistantUnavailable
from engine.application import Application
from engine.routes import router
from searches.saved import NotFound

HOST = os.environ.get("FLAT_FINDER_HOST", "127.0.0.1")
PORT = int(os.environ.get("FLAT_FINDER_PORT", "8765"))
DATA_DIR = Path(os.environ.get("FLAT_FINDER_DATA", Path.home() / ".flat-finder"))  # database, cache, photos
UI_DIST = Path(__file__).resolve().parent / "ui" / "dist"  # what `npm run build` makes

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """The engine (jobs, watches, the database writer) starts and stops with the server."""
    application = Application(DATA_DIR)
    app.state.services = application
    await application.start()
    if not UI_DIST.exists():
        logging.warning("The web app is not built yet: run `npm run build` inside ui/")
    try:
        yield
    finally:
        await application.stop()


app = FastAPI(title="Flat Finder", lifespan=lifespan, servers=[{"url": f"http://{HOST}:{PORT}"}])
app.include_router(router)
if UI_DIST.exists():
    app.mount("/", StaticFiles(directory=UI_DIST, html=True))  # the web app; last, so it hides none of the API


@app.middleware("http")
async def no_store(request: Request, call_next):
    response = await call_next(request)
    if not request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-store"  # never show stale results or an old page
    return response


@app.exception_handler(NotFound)
async def not_found(_, error: NotFound):
    return JSONResponse({"detail": str(error)}, status_code=404)


@app.exception_handler(ValueError)
async def bad_request(_, error: ValueError):
    return JSONResponse({"detail": str(error)}, status_code=400)


@app.exception_handler(AssistantUnavailable)
async def assistant_unavailable(_, error: AssistantUnavailable):
    return JSONResponse({"detail": str(error), "retry": True}, status_code=503)


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
