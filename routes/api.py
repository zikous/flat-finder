"""HTTP routes for the web app."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sse_starlette import EventSourceResponse, JSONServerSentEvent, ServerSentEvent

from models import Criteria
from services.searches import SearchService


def get_service(request: Request) -> SearchService:
    return request.app.state.service


ServiceDep = Annotated[SearchService, Depends(get_service)]
router = APIRouter(prefix="/api")


class Brief(BaseModel):
    brief: str


class Reply(BaseModel):
    text: str


class Rename(BaseModel):
    name: str


class SetThreshold(BaseModel):
    threshold: int


class Feedback(BaseModel):
    state: str | None = None  # saved, dismissed or none
    note: str | None = None


class Watch(BaseModel):
    interval_minutes: int = 60
    active_start: str | None = None  # HH:MM, local time
    active_end: str | None = None


class SelectAssistant(BaseModel):
    provider: str


# ---- the AI assistant ----


@router.get("/assistant")
async def get_assistant(service: ServiceDep):
    return service.assistant_status()


@router.put("/assistant")
async def select_assistant(service: ServiceDep, body: SelectAssistant):
    return service.select_assistant(body.provider)


# ---- searches ----


@router.get("/searches")
async def list_searches(service: ServiceDep):
    return service.list_searches()


@router.post("/searches")
async def create_search(service: ServiceDep):
    return service.create_search()


@router.get("/searches/{search_id}")
async def get_search(service: ServiceDep, search_id: int):
    return service.get_search(search_id)


@router.delete("/searches/{search_id}")
async def delete_search(service: ServiceDep, search_id: int):
    service.delete_search(search_id)
    return {"deleted": True}


@router.put("/searches/{search_id}/name")
async def rename_search(service: ServiceDep, search_id: int, body: Rename):
    return service.rename(search_id, body.name)


@router.put("/searches/{search_id}/criteria")
async def set_criteria(service: ServiceDep, search_id: int, criteria: Criteria):
    return service.set_criteria(search_id, criteria)


@router.put("/searches/{search_id}/threshold")
async def set_threshold(service: ServiceDep, search_id: int, body: SetThreshold):
    return service.set_threshold(search_id, body.threshold)


@router.post("/searches/{search_id}/brief")
async def read_brief(service: ServiceDep, search_id: int, body: Brief):
    return await service.read_brief(search_id, body.brief)


@router.post("/searches/{search_id}/reply")
async def reply_to_question(service: ServiceDep, search_id: int, body: Reply):
    return await service.reply(search_id, body.text)


# ---- running a search ----


@router.post("/searches/{search_id}/runs")
async def start_run(service: ServiceDep, search_id: int):
    return await service.start_run(search_id)


@router.post("/searches/{search_id}/cancel")
async def cancel_run(service: ServiceDep, search_id: int):
    return await service.cancel_run(search_id)


@router.get("/runs/{run_id}")
async def get_run(service: ServiceDep, run_id: int):
    return service.get_run(run_id)


@router.get(
    "/searches/{search_id}/events",
    response_class=EventSourceResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def follow_search(service: ServiceDep, search_id: int):
    """Server-sent events: progress while a run is going, and a final event when it finishes."""

    async def stream():
        pending: asyncio.Queue[JSONServerSentEvent] = asyncio.Queue(maxsize=100)

        def receive(_sender: int, event: dict) -> None:
            if pending.full():
                pending.get_nowait()  # Keep the newest update, including run completion.
            pending.put_nowait(JSONServerSentEvent(data=event))

        with service.listen(search_id, receive):
            yield ServerSentEvent(retry=3000)
            while True:
                yield await pending.get()

    return EventSourceResponse(stream(), ping=15)


# ---- results and feedback ----


@router.get("/searches/{search_id}/results")
async def list_results(service: ServiceDep, search_id: int):
    return service.results(search_id)


@router.delete("/searches/{search_id}/results")
async def clear_results(service: ServiceDep, search_id: int):
    service.clear_results(search_id)
    return {"cleared": True}


@router.get("/searches/{search_id}/listing")
async def get_listing(service: ServiceDep, search_id: int, key: str):
    return await service.listing_detail(search_id, key)


@router.put("/searches/{search_id}/feedback")
async def give_feedback(service: ServiceDep, search_id: int, key: str, body: Feedback):
    return service.set_feedback(search_id, key, body.state, body.note)


@router.get("/shortlist")
async def get_shortlist(service: ServiceDep):
    return service.get_shortlist()


# ---- alerts ----


@router.put("/searches/{search_id}/watch")
async def start_watch(service: ServiceDep, search_id: int, body: Watch):
    return service.start_watch(search_id, body.interval_minutes, body.active_start, body.active_end)


@router.delete("/searches/{search_id}/watch")
async def stop_watch(service: ServiceDep, search_id: int):
    service.stop_watch(search_id)
    return {"stopped": True}
