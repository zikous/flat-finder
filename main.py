"""Flat Finder API. Start it with `uv run main.py` (or `uv run uvicorn main:app`)."""

import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from providers.llm import LLM, LLMUnavailable
from routes.agent import AgentTools
from routes.api import router
from services.runner import SearchRunner
from services.searches import NotFound, SearchService
from services.watcher import Watcher
from store import Store

HOST = os.environ.get("FLAT_FINDER_HOST", "127.0.0.1")
PORT = int(os.environ.get("FLAT_FINDER_PORT", "8765"))
ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("FLAT_FINDER_DATA", ROOT / "data"))
WEB_DIR = ROOT / "web" / "dist"  # what `npm run build` makes
OUR_HOSTS = {"localhost", "127.0.0.1", "::1"}  # the only names this server answers to
# Websites allowed to make changes through the browser: this server, and the web app's dev server.
ALLOWED_ORIGINS = {f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (PORT, 5173)}

# The pieces the app is built from.
store = Store(DATA_DIR / "flat_finder.db")
llm = LLM(store)
runner = SearchRunner(store, llm)
watcher = Watcher(store, runner)
service = SearchService(store, runner, llm, watcher)
agent_tools = AgentTools(service)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Start the background pieces when the server starts, and stop them when it stops."""
    interrupted = store.mark_interrupted()
    if interrupted:
        print(f"{interrupted} search(es) were interrupted by the last shutdown")

    if not WEB_DIR.exists():
        print("The web app is not built yet: run `npm run build` inside web/")

    watcher.start()
    await agent_tools.start()
    try:
        yield
    finally:
        await agent_tools.stop()
        await watcher.stop()
        await runner.close()


app = FastAPI(title="Flat Finder", lifespan=lifespan)
app.state.service = service  # routes get it through ServiceDep

# What the server offers: the API, the agent tools, and the web app itself.
app.include_router(router)
app.mount("/mcp", agent_tools.app)
if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True))  # the web app; last, so it hides none of the above


# This server only talks to this computer, so refuse requests meant for another host
# and writes that come from any other website.
@app.middleware("http")
async def only_this_computer(request: Request, call_next):
    if urlsplit("//" + request.headers.get("host", "")).hostname not in OUR_HOSTS:
        return JSONResponse({"detail": "Unexpected Host header"}, status_code=403)

    origin = request.headers.get("origin")
    if origin and request.method not in ("GET", "HEAD", "OPTIONS") and origin not in ALLOWED_ORIGINS:
        return JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)

    response = await call_next(request)
    if not request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-store"  # never show stale status, results or an old page
    return response


# What each kind of error looks like to the browser.
@app.exception_handler(NotFound)
async def not_found(_, error: NotFound):
    return JSONResponse({"detail": str(error)}, status_code=404)


@app.exception_handler(ValueError)
async def bad_request(_, error: ValueError):
    return JSONResponse({"detail": str(error)}, status_code=400)


@app.exception_handler(LLMUnavailable)
async def assistant_unavailable(_, error: LLMUnavailable):
    return JSONResponse({"detail": str(error), "retry": True}, status_code=503)


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
