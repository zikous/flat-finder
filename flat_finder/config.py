"""Runtime configuration from environment variables."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("FLAT_FINDER_DATA", ROOT / "data"))
DB_PATH = DATA_DIR / "flat_finder.db"
HOST = os.environ.get("FLAT_FINDER_HOST", "127.0.0.1")
PORT = int(os.environ.get("FLAT_FINDER_PORT", "8765"))
CLAUDE_BIN = os.environ.get("FLAT_FINDER_CLAUDE", "claude")
CODEX_BIN = os.environ.get("FLAT_FINDER_CODEX", "codex")
LLM_PROVIDER = os.environ.get("FLAT_FINDER_LLM", "auto")  # claude, codex or auto
LLM_MODEL = os.environ.get("FLAT_FINDER_MODEL")  # e.g. "haiku"; default = the CLI default
USER_AGENT = "Mozilla/5.0 (compatible; flat-finder-local/0.1; personal use)"
HOST_INTERVAL_SECONDS = float(os.environ.get("FLAT_FINDER_HOST_INTERVAL", "2.5"))
MAX_PAGES = int(os.environ.get("FLAT_FINDER_MAX_PAGES", "4"))
MAX_LLM_LISTINGS = int(os.environ.get("FLAT_FINDER_MAX_LLM_LISTINGS", "25"))
STATIC_DIR = Path(__file__).parent / "static"
