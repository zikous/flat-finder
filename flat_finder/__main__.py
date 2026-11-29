"""Start Flat Finder: `uv run flat-finder` (or `python -m flat_finder`)."""
import socket
import sys

import uvicorn

from . import config
from .app import create_app


def port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex((host, port)) != 0


def main() -> None:
    if not port_is_free(config.HOST, config.PORT):
        sys.exit(
            f"Port {config.PORT} is already in use, most likely by another Flat Finder that is still running.\n"
            f"Stop it (find it with: lsof -nP -iTCP:{config.PORT} -sTCP:LISTEN), "
            f"or pick another port: FLAT_FINDER_PORT=8766 uv run flat-finder"
        )
    print(f"Flat Finder running at http://{config.HOST}:{config.PORT}")
    print(f"Agent tools (MCP): http://{config.HOST}:{config.PORT}/mcp")
    uvicorn.run(create_app(), host=config.HOST, port=config.PORT, log_level="warning")


if __name__ == "__main__":
    main()
