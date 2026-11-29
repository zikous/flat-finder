"""Tools for AI agents (Model Context Protocol): the same service, offered to agents such as Claude Code."""

from contextlib import AsyncExitStack

from mcp.server.mcpserver import MCPServer

from services.searches import SearchService

INSTRUCTIONS = """Flat Finder searches London rental portals for a renter and ranks the results.
Typical flow: create_search with structured criteria, start_search, poll get_run until it finishes,
then get_results and explain_listing to describe the best matches using the stored evidence.
Use start_watch to be alerted (desktop notification) about new matches and price drops."""


class AgentTools:
    """The same service, offered to agents such as Claude Code. Started and stopped with the app."""

    def __init__(self, service: SearchService):
        self._server = MCPServer("flat-finder", instructions=INSTRUCTIONS)
        self._running = AsyncExitStack()

        tools = {
            "list_searches": service.list_searches,
            "create_search": service.create_search,
            "update_criteria": service.set_criteria,
            "start_search": service.start_run,
            "get_run": service.get_run,
            "cancel_run": service.cancel_run,
            "get_results": service.results,
            "explain_listing": service.listing_detail,
            "give_feedback": service.set_feedback,
            "get_shortlist": service.get_shortlist,
            "clear_results": service.clear_results,
            "start_watch": service.start_watch,
            "stop_watch": service.stop_watch,
        }
        for name, method in tools.items():
            self._server.add_tool(method, name=name)

        # A mounted app does not run its own startup, so main.py starts and stops it (see start/stop).
        self.app = self._server.streamable_http_app(streamable_http_path="/", stateless_http=True)

    async def start(self) -> None:
        await self._running.enter_async_context(self._server.session_manager.run())

    async def stop(self) -> None:
        await self._running.aclose()
