"""Flat Finder. Start it with `uv run main.py`, then open http://localhost:8765."""

import logging
import os
from pathlib import Path

import uvicorn

from engine.server import create_app

HOST = os.environ.get("FLAT_FINDER_HOST", "127.0.0.1")
PORT = int(os.environ.get("FLAT_FINDER_PORT", "8765"))
DATA_DIR = Path(os.environ.get("FLAT_FINDER_DATA", Path.home() / ".flat-finder"))  # database, cache, photos
UI_DIST = Path(__file__).resolve().parent / "ui" / "dist"  # what `npm run build` makes

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

app = create_app(DATA_DIR, UI_DIST, HOST, PORT)

if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
