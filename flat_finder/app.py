"""HTTP routes, the server-sent event stream and the built web app."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .events import EventHub
from .llm import LLM, LLMUnavailable
from .mcp import build_mcp_server
from .models import Criteria
from .search import SearchRunner
from .service import NotFound, Service
from .store import Store
from .watch import Watcher

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class BriefBody(BaseModel):
    brief: str


class ReplyBody(BaseModel):
    text: str


class AssistantBody(BaseModel):
    provider: str


class NameBody(BaseModel):
    name: str


class ThresholdBody(BaseModel):
    threshold: int


class FeedbackBody(BaseModel):
    state: str | None = None
    note: str | None = None


class WatchBody(BaseModel):
    interval_minutes: int = 60
    active_start: str | None = None
    active_end: str | None = None


def create_app() -> FastAPI:
    store = Store(config.DB_PATH)
    hub = EventHub()
    llm = LLM(store)
    runner = SearchRunner(store, hub, llm)
    watcher = Watcher(store, runner)
    service = Service(store, runner, watcher, llm)
    mcp_server = build_mcp_server(service)
    mcp_app = mcp_server.streamable_http_app(streamable_http_path="/", stateless_http=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        interrupted = store.mark_interrupted()
        if interrupted:
            print(f"Marked {interrupted} run(s) interrupted by the last shutdown")
        watcher.start()
        async with mcp_server.session_manager.run():
            yield
        await watcher.stop()
        await runner.close()

    app = FastAPI(title="Flat Finder", lifespan=lifespan)

    # ---- protection against other websites talking to this local server ----

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        """Reject requests meant for another host (DNS rebinding) and cross-origin browser mutations."""
        host = urlsplit("//" + request.headers.get("host", "")).hostname
        if host not in LOCAL_HOSTS:
            return JSONResponse({"detail": "Unexpected Host header"}, status_code=403)
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD", "OPTIONS") and origin:
            parts = urlsplit(origin)
            if parts.hostname not in LOCAL_HOSTS or parts.port != config.PORT:
                return JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"  # status and results must never be served stale
        return response

    @app.exception_handler(NotFound)
    async def not_found(_, error: NotFound):
        return JSONResponse({"detail": str(error)}, status_code=404)

    @app.exception_handler(ValueError)
    async def bad_request(_, error: ValueError):
        return JSONResponse({"detail": str(error)}, status_code=400)

    @app.exception_handler(LLMUnavailable)
    async def assistant_down(_, error: LLMUnavailable):
        return JSONResponse({"detail": str(error), "retry": True}, status_code=503)

    # ---- API ----

    @app.get("/api/assistant")
    async def assistant():
        """Which AI assistant is selected, and whether it is working right now."""
        return llm.status()

    @app.put("/api/assistant")
    async def select_assistant(body: AssistantBody):
        if runner.is_busy():
            raise ValueError("A search is running. Switch the assistant once it has finished.")
        llm.select(body.provider)
        return llm.status()

    @app.get("/api/searches")
    async def list_searches():
        return service.list_searches()

    @app.post("/api/searches")
    async def create_search():
        return service.create_search()

    @app.get("/api/shortlist")
    async def shortlist():
        return service.shortlist()

    @app.get("/api/searches/{search_id}")
    async def get_search(search_id: int):
        return service.get_search(search_id)

    @app.delete("/api/searches/{search_id}")
    async def delete_search(search_id: int):
        service.delete_search(search_id)
        return {"deleted": True}

    @app.post("/api/searches/{search_id}/brief")
    async def read_brief(search_id: int, body: BriefBody):
        return await service.read_brief(search_id, body.brief)

    @app.post("/api/searches/{search_id}/reply")
    async def reply(search_id: int, body: ReplyBody):
        search = service.get_search(search_id)
        return await service.read_brief(search_id, search["brief"], followup=body.text)

    @app.put("/api/searches/{search_id}/criteria")
    async def set_criteria(search_id: int, criteria: Criteria):
        return service.set_criteria(search_id, criteria)

    @app.put("/api/searches/{search_id}/name")
    async def rename(search_id: int, body: NameBody):
        return service.rename(search_id, body.name)

    @app.put("/api/searches/{search_id}/threshold")
    async def set_threshold(search_id: int, body: ThresholdBody):
        return service.set_threshold(search_id, body.threshold)

    @app.post("/api/searches/{search_id}/runs")
    async def start_run(search_id: int):
        return service.start_run(search_id)

    @app.post("/api/searches/{search_id}/cancel")
    async def cancel_run(search_id: int):
        return service.cancel_run(search_id)

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: int):
        return service.get_run(run_id)

    @app.get("/api/searches/{search_id}/results")
    async def results(search_id: int):
        return service.results(search_id)

    @app.delete("/api/searches/{search_id}/results")
    async def clear_results(search_id: int):
        service.clear_results(search_id)
        return {"cleared": True}

    @app.get("/api/searches/{search_id}/listing")
    async def listing_detail(search_id: int, key: str):
        return service.listing_detail(search_id, key)

    @app.put("/api/searches/{search_id}/feedback")
    async def feedback(search_id: int, key: str, body: FeedbackBody):
        return service.set_feedback(search_id, key, body.state, body.note)

    @app.put("/api/searches/{search_id}/watch")
    async def start_watch(search_id: int, body: WatchBody):
        return service.start_watch(search_id, body.interval_minutes, body.active_start, body.active_end)

    @app.delete("/api/searches/{search_id}/watch")
    async def stop_watch(search_id: int):
        service.stop_watch(search_id)
        return {"stopped": True}

    @app.get("/api/searches/{search_id}/events")
    async def events(search_id: int, request: Request):
        service.get_search(search_id)
        queue = hub.subscribe(search_id)

        async def stream():
            try:
                yield "retry: 3000\n\n"
                while not await request.is_disconnected():
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                        yield f"data: {json.dumps(event)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
            finally:
                hub.unsubscribe(search_id, queue)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    # ---- agent tools and the built web app ----

    app.mount("/mcp", mcp_app)

    if config.STATIC_DIR.exists():
        app.mount("/assets", StaticFiles(directory=config.STATIC_DIR / "assets"), name="assets")

        @app.get("/{path:path}")
        async def web_app(path: str):
            candidate = config.STATIC_DIR / path
            if path and candidate.is_file() and config.STATIC_DIR in candidate.resolve().parents:
                return FileResponse(candidate)
            return FileResponse(config.STATIC_DIR / "index.html")
    else:
        @app.get("/")
        async def missing_web_app():
            raise HTTPException(503, "The web app is not built yet. Run `npm run build` inside web/.")

    return app
