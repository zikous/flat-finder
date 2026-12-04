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

from api.routes import agent_tools, router
from core.countries import OutsideCountry
from core.finder import Finder
from core.wishlist.search import Incompatible, NotFound
from infra.assistant import AssistantUnavailable

HOST = os.environ.get("FLAT_FINDER_HOST", "127.0.0.1")
PORT = int(os.environ.get("FLAT_FINDER_PORT", "8765"))
WEB_DIR = Path(__file__).resolve().parent / "web" / "dist"  # what `npm run build` makes
DATA_DIR = Path(os.environ.get("FLAT_FINDER_DATA", Path.home() / ".flat-finder"))  # database, cache, photos
OUR_HOSTS = {"localhost", "127.0.0.1", "::1"}  # the only names this server answers to
# Websites allowed to make changes through the browser: this server, and the web app's dev server.
ALLOWED_ORIGINS = {f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (PORT, 5173)}

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start the engine (jobs, watches, the database writer) with the server, and stop it with the server."""
    finder = Finder(DATA_DIR)
    app.state.finder = finder
    await finder.start()
    if not WEB_DIR.exists():
        logging.warning("The web app is not built yet: run `npm run build` inside web/")
    try:
        async with agents.lifespan(agents):
            yield
    finally:
        await finder.stop()


app = FastAPI(
    title="Flat Finder",
    lifespan=lifespan,
    servers=[{"url": f"http://{HOST}:{PORT}"}],
    generate_unique_id_function=lambda route: route.name,  # operation ids = function names = MCP tool names
)
app.include_router(router)
agents = agent_tools(app)
app.mount("/mcp", agents)  # MCP for AI agents: the routes tagged "agent", as tools
if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True))  # the web app; last, so it hides none of the above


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


@app.exception_handler(Incompatible)
async def incompatible(_, error: Incompatible):
    return JSONResponse({"detail": str(error)}, status_code=409)


@app.exception_handler(OutsideCountry)
async def outside_country(_, error: OutsideCountry):
    return JSONResponse({"detail": str(error)}, status_code=422)


@app.exception_handler(ValueError)
async def bad_request(_, error: ValueError):
    return JSONResponse({"detail": str(error)}, status_code=400)


@app.exception_handler(AssistantUnavailable)
async def assistant_unavailable(_, error: AssistantUnavailable):
    return JSONResponse({"detail": str(error), "retry": True}, status_code=503)


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
