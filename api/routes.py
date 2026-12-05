"""The HTTP API: routes expose search, hunt and result operations to the web app."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, Field
from sse_starlette import EventSourceResponse

from api.application import Application
from places.cities import CityName
from searches.wishlist import Wishlist

# Every route is `async`: they all run on the event loop, the one thread the database connection is used from.
router = APIRouter(prefix="/api")


def get_services(request: Request) -> Application:
    return request.app.state.services


App = Annotated[Application, Depends(get_services)]


class NewSearch(BaseModel):
    name: str = "New search"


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


@router.get("/searches")
async def list_searches(app: App):
    """List saved searches with their counts, watch, unseen alerts and latest hunt."""
    return app.searches.list_searches()


@router.post("/searches")
async def create_search(app: App, body: NewSearch):
    """Create an empty search. Then describe what the renter wants with read_brief."""
    return app.searches.create_search(body.name)


@router.get("/searches/{search_id}")
async def get_search(app: App, search_id: int):
    """One search: its wishlist, open questions, counts, watch and latest hunt."""
    return app.searches.get_search(search_id)


@router.patch("/searches/{search_id}")
async def change_search(app: App, search_id: int, body: SearchChanges):
    return app.searches.update_settings(search_id, body.name, body.threshold)


@router.delete("/searches/{search_id}")
async def delete_search(app: App, search_id: int):
    app.searches.delete_search(search_id)
    return {"deleted": search_id}


@router.post("/searches/{search_id}/brief")
async def read_brief(app: App, search_id: int, body: Brief):
    """Read the renter's description into a wishlist. Returns the search with every open question at once."""
    return await app.searches.read_brief(search_id, body.brief)


@router.post("/searches/{search_id}/answers")
async def answer_questions(app: App, search_id: int, body: Answers):
    """Answer open questions (keyed by their `field`) and/or add a free-text note."""
    return await app.searches.answer_questions(search_id, body.answers, body.note)


@router.put("/searches/{search_id}/wishlist")
async def edit_wishlist(app: App, search_id: int, body: Wishlist):
    """Replace the wishlist with an edited one (budget, places, zones, wishes...)."""
    return await app.searches.edit_wishlist(search_id, body)


@router.get("/areas")
async def find_area(app: App, q: str = Query(min_length=2, max_length=120), city: CityName = "london"):
    return await app.places.find_area(q, city)


@router.get("/places")
async def suggest_place(app: App, q: str = Query(min_length=2, max_length=120), city: CityName = "london"):
    return await app.places.suggest_place(q, city)


@router.post("/searches/{search_id}/hunt")
async def start_hunt(app: App, search_id: int):
    """Search the portals and appraise every listing. Returns a job: follow it with wait_for_job."""
    return app.hunts.start_hunt(search_id)


@router.delete("/searches/{search_id}/hunt")
async def cancel_hunt(app: App, search_id: int):
    """Stop the running hunt of a search. Everything learned so far is kept."""
    return {"cancelled": app.hunts.cancel_hunt(search_id)}


@router.get("/jobs/{job_id}")
async def wait_for_job(app: App, job_id: int, wait: float = Query(default=0, ge=0, le=60)):
    """A job's status and progress. With `wait`, waits up to that many seconds for it to finish."""
    return await app.hunts.wait_for_job(job_id, wait)


@router.get("/searches/{search_id}/results")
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
    return app.results.list(
        search_id,
        list(verdict) if verdict else None,
        sort,
        saved_only,
        include_dismissed,
        include_removed,
        limit,
        offset,
    )


@router.get("/searches/{search_id}/near-misses")
async def near_misses(app: App, search_id: int):
    """Refused homes that missed on one limit only, and how many each small raise of it would let through."""
    return app.results.near_misses(search_id)


@router.get("/searches/{search_id}/listings/{key}")
async def explain_listing(app: App, search_id: int, key: str):
    """Everything about one listing: photos, criterion-by-criterion appraisal with evidence, price history."""
    return await app.results.listing(search_id, key)


@router.post("/searches/{search_id}/listings/{key}/check")
async def check_now(app: App, search_id: int, key: str):
    """Fully check one listing now (its page, travel times and the assistant's reading)."""
    return app.hunts.check_now(search_id, key)


@router.put("/searches/{search_id}/listings/{key}/feedback")
async def give_feedback(app: App, search_id: int, key: str, body: Feedback):
    """Save or dismiss a listing and/or attach a note. This teaches the assistant the renter's taste."""
    return app.results.give_feedback(search_id, key, body.state, body.note)


@router.get("/shortlist")
async def get_shortlist(app: App):
    """Every saved listing across all searches."""
    return app.results.shortlist()


@router.put("/searches/{search_id}/watch")
async def watch_search(app: App, search_id: int, body: WatchSettings):
    """Hunt this search again on a schedule and raise alerts for new matches and price drops."""
    return app.watches.watch(search_id, body.interval_minutes, body.active_start, body.active_end)


@router.delete("/searches/{search_id}/watch")
async def stop_watching(app: App, search_id: int):
    """Stop watching a search."""
    app.watches.unwatch(search_id)
    return {"watching": False}


@router.get("/alerts")
async def get_alerts(app: App, search_id: int | None = None):
    """Recent alerts, and how many are unseen per search."""
    return app.alerts.list_alerts(search_id)


@router.post("/alerts/seen")
async def mark_alerts_seen(app: App, search_id: int | None = None):
    app.alerts.mark_seen(search_id)
    return {"seen": True}


@router.get("/assistant")
async def assistant_status(app: App):
    return app.assistant.status()


@router.put("/assistant")
async def select_assistant(app: App, body: AssistantChoice):
    return app.assistant.select(body.name)


@router.get("/events")
async def events(app: App, last_event_id: Annotated[str | None, Header()] = None):
    """One stream of everything live: hunt progress, listings as they are judged, alerts, assistant status."""
    start = int(last_event_id) if last_event_id and last_event_id.isdigit() else None

    async def stream():
        async for event in app.events.listen(start):
            yield {"id": str(event.id), "event": event.type, "data": json.dumps(event.data, default=str)}

    return EventSourceResponse(stream(), ping=15)
