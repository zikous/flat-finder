"""Agent tools (Model Context Protocol), served from the same process as the web app.

Every tool calls the same Service methods as the HTTP routes in app.py.
"""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from .models import Criteria
from .service import Service

INSTRUCTIONS = """Flat Finder searches London rental portals for a renter and ranks the results.
Typical flow: create_search with structured criteria, start_search, poll get_run until it finishes,
then get_results and explain_listing to describe the best matches using the stored evidence.
Use start_watch to be alerted (desktop notification) about new matches and price drops."""


def build_mcp_server(service: Service) -> MCPServer:
    server = MCPServer("flat-finder", instructions=INSTRUCTIONS)

    @server.tool()
    def list_searches() -> list[dict]:
        """List saved searches with their match counts, latest run and watch status."""
        return service.list_searches()

    @server.tool()
    def create_search(criteria: Criteria, brief: str = "") -> dict:
        """Create a search from structured criteria. max_rent and a location (or all_london) are required.
        Returns the search, whether it is ready to run, and any questions to put to the renter."""
        search = service.create_search()
        return service.set_criteria(search["id"], criteria, brief)

    @server.tool()
    def update_criteria(search_id: int, criteria: Criteria) -> dict:
        """Replace a search's criteria. Changed criteria rescore the saved listings on the next run."""
        return service.set_criteria(search_id, criteria)

    @server.tool()
    def start_search(search_id: int) -> dict:
        """Start a run and return its run_id straight away. If one is already running, its id is returned."""
        return service.start_run(search_id)

    @server.tool()
    def get_run(run_id: int) -> dict:
        """Progress of a run: status (running, completed, partial, failed, cancelled, interrupted),
        per-portal scan state (including blocked or broken portals) and counts."""
        return service.get_run(run_id)

    @server.tool()
    def cancel_run(search_id: int) -> dict:
        """Stop the running search, if any. Listings found so far are kept."""
        return service.cancel_run(search_id)

    @server.tool()
    def get_results(search_id: int, verdict: str | None = None, limit: int = 10) -> list[dict]:
        """Ranked listings for a search. verdict may be match, maybe or reject. Best first."""
        return service.results(search_id, verdict=verdict, limit=limit)

    @server.tool()
    def explain_listing(search_id: int, listing_key: str) -> dict:
        """Everything stored about one listing: score breakdown, evidence quotes, risks, price history."""
        return service.listing_detail(search_id, listing_key)

    @server.tool()
    def give_feedback(search_id: int, listing_key: str, state: str | None = None, note: str | None = None) -> dict:
        """Save or dismiss a listing (state: saved, dismissed or none) and/or attach a note."""
        return service.set_feedback(search_id, listing_key, state, note)

    @server.tool()
    def get_shortlist() -> list[dict]:
        """Every listing the renter has saved, across all searches."""
        return service.shortlist()

    @server.tool()
    def clear_results(search_id: int) -> str:
        """Delete this search's results (listings stay cached for other searches)."""
        service.clear_results(search_id)
        return "cleared"

    @server.tool()
    def start_watch(search_id: int, interval_minutes: int = 60, active_start: str | None = None,
                    active_end: str | None = None) -> dict:
        """Re-run the search on a schedule and send desktop notifications for new matches and price drops.
        The first scheduled run is a silent baseline. active_start/active_end are optional HH:MM local times."""
        return service.start_watch(search_id, interval_minutes, active_start, active_end)

    @server.tool()
    def stop_watch(search_id: int) -> str:
        """Stop watching a search."""
        service.stop_watch(search_id)
        return "stopped"

    return server
