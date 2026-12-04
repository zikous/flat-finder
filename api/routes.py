"""The HTTP API: each route maps to one Finder method.

Routes tagged "agent" are also offered to AI agents (Claude Code, Codex...) as MCP tools, generated from these
same routes and served at /mcp. Add it with: claude mcp add --transport http flat-finder http://127.0.0.1:8765/mcp/
"""

from __future__ import annotations

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request
from fastmcp import FastMCP
from fastmcp.server.providers.openapi import MCPType, RouteMap
from pydantic import BaseModel, Field
from sse_starlette import EventSourceResponse

from core.finder import Finder
from core.wishlist.wishlist import Wishlist

# Every route is `async`: they all run on the event loop, the one thread the database connection is used from.
router = APIRouter(prefix="/api")
AGENT = ["agent"]

AGENT_INSTRUCTIONS = """Flat Finder finds homes to rent in the country chosen for each search and
judges each one against what the renter wants: budget, places to be near or commute to, areas, and wishes checked in the
listing's text and photos. Use country to check the available listing coverage before starting a search.
Typical flow: create_search -> read_brief (the renter's own words) -> answer_questions until the search is
ready -> start_hunt -> wait_for_job (repeat until done) -> get_results -> explain_listing for details.
Tell the renter what you changed. Results are match, maybe or reject, each with plain-English reasons."""


def agent_tools(app: FastAPI):
    """The routes tagged "agent", as MCP tools. They call the routes in-process: no network, no second server."""
    tools = FastMCP.from_fastapi(
        app,
        name="Flat Finder",
        instructions=AGENT_INSTRUCTIONS,
        route_maps=[RouteMap(tags={"agent"}, mcp_type=MCPType.TOOL), RouteMap(mcp_type=MCPType.EXCLUDE)],
        httpx_client_kwargs={"base_url": "http://127.0.0.1", "timeout": 90},
    )
    return tools.http_app(path="/", stateless_http=True)


def get_finder(request: Request) -> Finder:
    return request.app.state.finder


App = Annotated[Finder, Depends(get_finder)]


# --- request bodies ---------------------------------------------------------------------------------------------


class NewSearch(BaseModel):
    name: str = "New search"
    country: str = Field(default="gb", description="Country code from the country tool")


class SearchChanges(BaseModel):
    name: str | None = None
    threshold: int | None = Field(default=None, ge=50, le=95)


class Brief(BaseModel):
    brief: str = Field(min_length=3, max_length=4000, description="What the renter wants, in their own words")


class Answers(BaseModel):
    answers: dict[str, str] = Field(default={}, description="Answer per question `field`")
    note: str = Field(default="", max_length=2000, description="Anything else, in free text")


class Feedback(BaseModel):
    state: Literal["saved", "dismissed", "none"] | None = None
    note: str | None = Field(default=None, max_length=2000)


class WatchSettings(BaseModel):
    interval_minutes: int = Field(default=60, ge=15, le=1440)
    active_start: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    active_end: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")


class AssistantChoice(BaseModel):
    name: str


@router.get("/country", tags=AGENT)
async def country(app: App):
    """Available countries, their listing coverage, and the default for new searches."""
    return app.country_info()


# --- searches ---------------------------------------------------------------------------------------------------


@router.get("/searches", tags=AGENT)
async def list_searches(app: App):
    """List saved searches with their counts, watch, unseen alerts and latest hunt."""
    return app.list_searches()


@router.post("/searches", tags=AGENT)
async def create_search(app: App, body: NewSearch):
    """Create an empty search. Then describe what the renter wants with read_brief."""
    return app.create_search(body.name, body.country)


@router.get("/searches/{search_id}", tags=AGENT)
async def get_search(app: App, search_id: int):
    """One search: its wishlist, open questions, counts, watch and latest hunt."""
    return app.get_search(search_id)


@router.patch("/searches/{search_id}")
async def change_search(app: App, search_id: int, body: SearchChanges):
    if body.name is not None:
        app.rename_search(search_id, body.name)
    if body.threshold is not None:
        app.set_threshold(search_id, body.threshold)
    return app.get_search(search_id)


@router.delete("/searches/{search_id}")
async def delete_search(app: App, search_id: int):
    app.delete_search(search_id)
    return {"deleted": search_id}


@router.post("/searches/{search_id}/brief", tags=AGENT)
async def read_brief(app: App, search_id: int, body: Brief):
    """Read the renter's description into a wishlist. Returns the search with every open question at once."""
    return await app.read_brief(search_id, body.brief)


@router.post("/searches/{search_id}/answers", tags=AGENT)
async def answer_questions(app: App, search_id: int, body: Answers):
    """Answer open questions (keyed by their `field`) and/or add a free-text note."""
    return await app.answer_questions(search_id, body.answers, body.note)


@router.put("/searches/{search_id}/wishlist", tags=AGENT)
async def edit_wishlist(app: App, search_id: int, body: Wishlist):
    """Replace the wishlist with an edited one (budget, places, zones, wishes...)."""
    return await app.edit_wishlist(search_id, body)


@router.get("/areas")
async def find_area(app: App, q: str = Query(min_length=2, max_length=120), country: str = "gb"):
    return await app.find_area(q, country)


@router.get("/places")
async def suggest_place(app: App, q: str = Query(min_length=2, max_length=120), country: str = "gb"):
    return await app.suggest_place(q, country)


# --- hunting ----------------------------------------------------------------------------------------------------


@router.post("/searches/{search_id}/hunt", tags=AGENT)
async def start_hunt(app: App, search_id: int):
    """Search the portals and appraise every listing. Returns a job: follow it with wait_for_job."""
    return app.start_hunt(search_id)


@router.delete("/searches/{search_id}/hunt", tags=AGENT)
async def cancel_hunt(app: App, search_id: int):
    """Stop the running hunt of a search. Everything learned so far is kept."""
    return {"cancelled": app.cancel_hunt(search_id)}


@router.get("/jobs/{job_id}", tags=AGENT)
async def wait_for_job(app: App, job_id: int, wait: float = Query(default=0, ge=0, le=60)):
    """A job's status and progress. With `wait`, waits up to that many seconds for it to finish."""
    return await app.wait_for_job(job_id, wait)


# --- results ----------------------------------------------------------------------------------------------------


@router.get("/searches/{search_id}/results", tags=AGENT)
async def get_results(
    app: App,
    search_id: int,
    verdict: Annotated[list[Literal["match", "maybe", "reject"]] | None, Query()] = None,
    sort: Literal["score", "price", "newest"] = "score",
    saved_only: bool = False,
    include_dismissed: bool = False,
    include_removed: bool = False,
    limit: int = Query(default=60, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """Appraised listings, best first: matches and maybes unless `verdict` says otherwise."""
    return app.results(search_id, verdict, sort, saved_only, include_dismissed, include_removed, limit, offset)


@router.get("/searches/{search_id}/listings/{key}", tags=AGENT)
async def explain_listing(app: App, search_id: int, key: str):
    """Everything about one listing: photos, criterion-by-criterion appraisal with evidence, price history."""
    return await app.listing(search_id, key)


@router.post("/searches/{search_id}/listings/{key}/check", tags=AGENT)
async def check_now(app: App, search_id: int, key: str):
    """Fully check one listing now (its page, travel times and the assistant's reading)."""
    return app.check_now(search_id, key)


@router.put("/searches/{search_id}/listings/{key}/feedback", tags=AGENT)
async def give_feedback(app: App, search_id: int, key: str, body: Feedback):
    """Save or dismiss a listing and/or attach a note. This teaches the assistant the renter's taste."""
    return app.give_feedback(search_id, key, body.state, body.note)


@router.get("/shortlist", tags=AGENT)
async def get_shortlist(app: App):
    """Every saved listing across all searches."""
    return app.shortlist()


# --- watching and alerts ----------------------------------------------------------------------------------------


@router.put("/searches/{search_id}/watch", tags=AGENT)
async def watch_search(app: App, search_id: int, body: WatchSettings):
    """Hunt this search again on a schedule and raise alerts for new matches and price drops."""
    return app.watch(search_id, body.interval_minutes, body.active_start, body.active_end)


@router.delete("/searches/{search_id}/watch", tags=AGENT)
async def stop_watching(app: App, search_id: int):
    """Stop watching a search."""
    app.unwatch(search_id)
    return {"watching": False}


@router.get("/alerts", tags=AGENT)
async def get_alerts(app: App, search_id: int | None = None):
    """Recent alerts, and how many are unseen per search."""
    return app.list_alerts(search_id)


@router.post("/alerts/seen")
async def mark_alerts_seen(app: App, search_id: int | None = None):
    app.mark_alerts_seen(search_id)
    return {"seen": True}


# --- the assistant and live events ------------------------------------------------------------------------------


@router.get("/assistant")
async def assistant_status(app: App):
    return app.assistant_status()


@router.put("/assistant")
async def select_assistant(app: App, body: AssistantChoice):
    return app.select_assistant(body.name)


@router.get("/events")
async def events(app: App, last_event_id: Annotated[str | None, Header()] = None):
    """One stream of everything live: hunt progress, listings as they are judged, alerts, assistant status."""
    start = int(last_event_id) if last_event_id and last_event_id.isdigit() else None

    async def stream():
        async for event in app.events.listen(start):
            yield {"id": str(event.id), "event": event.type, "data": json.dumps(event.data, default=str)}

    return EventSourceResponse(stream(), ping=15)
