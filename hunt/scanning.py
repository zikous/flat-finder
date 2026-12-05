"""Track completeness of each source while streaming its pages."""

from collections.abc import AsyncIterator, Callable

from engine.http_client import Blocked, Broken, Gone
from homes.listings import Listing
from hunt.sources.portal import Portal, ScanFilters


def portal_progress(portal: Portal, areas: list[str]) -> dict:
    return {
        "label": portal.label,
        "status": "scanning",
        "found": 0,
        "areas_done": 0,
        "areas_total": len(areas),
        "complete": True,  # every area read to its last page, so a home missing from it has gone
        "failed": 0,
        "blocked": False,
        "message": "",
    }


async def scan_area(
    portal: Portal, outcode: str, filters: ScanFilters, state: dict, publish: Callable[[], None]
) -> AsyncIterator[Listing]:
    reached_end = False
    try:
        async for page in portal.scan(filters, outcode):
            for found in page.listings:
                yield found
            state["found"] += len(page.listings)
            reached_end = page.last
            publish()
    except (Blocked, Broken, Gone) as error:
        state["failed"] += 1
        state["message"] = str(error)
        state["blocked"] = state["blocked"] or isinstance(error, Blocked)
    state["complete"] = state["complete"] and reached_end
    state["areas_done"] += 1
    if state["areas_done"] == state["areas_total"]:
        everything_failed = state["failed"] == state["areas_total"]
        state["status"] = ("blocked" if state["blocked"] else "problem") if everything_failed else "done"
    publish()
