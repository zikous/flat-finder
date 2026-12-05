"""Flat Finder. Start it with `uv run main.py`, then open http://localhost:8765."""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from assistants.provider import AssistantUnavailable
from searches.saved import NotFound
from shared.routes import agent_tools, router
from shared.services import Application

HOST = os.environ.get("FLAT_FINDER_HOST", "127.0.0.1")
PORT = int(os.environ.get("FLAT_FINDER_PORT", "8765"))
UI_DIST = Path(__file__).resolve().parent / "ui" / "dist"  # what `npm run build` makes
DATA_DIR = Path(os.environ.get("FLAT_FINDER_DATA", Path.home() / ".flat-finder"))  # database, cache, photos
OUR_HOSTS = {"localhost", "127.0.0.1", "::1"}  # the only names this server answers to
# Websites allowed to make changes through the browser: this server, and the web app's dev server.
ALLOWED_ORIGINS = {f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (PORT, 5173)}

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start the engine (jobs, watches, the database writer) with the server, and stop it with the server."""
    services = Application(DATA_DIR)
    app.state.services = services
    await services.start()
    if not UI_DIST.exists():
        logging.warning("The web app is not built yet: run `npm run build` inside ui/")
    try:
        async with agents.lifespan(agents):
            yield
    finally:
        await services.stop()


app = FastAPI(
    title="Flat Finder",
    lifespan=lifespan,
    servers=[{"url": f"http://{HOST}:{PORT}"}],
    generate_unique_id_function=lambda route: route.name,  # operation ids = function names = MCP tool names
)
app.include_router(router)
agents = agent_tools(app)
app.mount("/mcp", agents)  # MCP for AI agents: the routes tagged "agent", as tools
if UI_DIST.exists():
    app.mount("/", StaticFiles(directory=UI_DIST, html=True))  # the web app; last, so it hides none of the above


# This server only talks to this computer: refuse requests for another host, and writes from other websites.
@app.middleware("http")
async def only_this_computer(request: Request, call_next):
    if urlsplit("//" + request.headers.get("host", "")).hostname not in OUR_HOSTS:
        return JSONResponse({"detail": "Unexpected Host header"}, status_code=403)
    origin = request.headers.get("origin")
    if origin and request.method not in ("GET", "HEAD", "OPTIONS") and origin not in ALLOWED_ORIGINS:
        return JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)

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
