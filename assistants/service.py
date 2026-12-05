"""Select an assistant, validate its responses, and report availability."""

from __future__ import annotations

import asyncio
import os
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from assistants.claude import Claude
from assistants.codex import Codex
from assistants.provider import AssistantUnavailable, Tool
from shared.database import Database
from shared.events import EventBus
from shared.limits import Limits

T = TypeVar("T", bound=BaseModel)
RETRY_PAUSES = (2, 6, 0)  # seconds to wait after a failed attempt; three attempts in all


class Assistant:
    """Ask the selected tool a question and get back a validated Pydantic model."""

    def __init__(self, db: Database, limits: Limits, events: EventBus):
        self.db = db
        self.limits = limits
        self.events = events
        self.tools: dict[str, Tool] = {tool.name: tool for tool in (Claude(), Codex())}
        saved = db.get_setting("assistant") or os.environ.get("FLAT_FINDER_ASSISTANT")
        self.tool = self.tools.get(saved or "") or next(
            (t for t in self.tools.values() if t.installed()), self.tools["claude"]
        )
        self.working = 0

    async def ask(
        self,
        prompt: str,
        answer: type[T],
        system: str,
        photos: list[bytes] | None = None,
        timeout: float = 180,
        urgent: bool = False,
    ) -> T:
        """`urgent` (the renter is waiting on the screen) uses its own slot, so it never queues behind a hunt."""
        async with self.limits.use("assistant-now" if urgent else "assistant"):
            self._working(+1)
            try:
                data = await self._answer_with_retries(
                    prompt, answer.model_json_schema(), system, photos or [], timeout
                )
            finally:
                self._working(-1)
        try:
            return answer.model_validate(data)
        except ValidationError as error:
            raise AssistantUnavailable(
                f"The assistant's answer had the wrong shape: {error.errors()[0]['msg']}"
            ) from None

    async def _answer_with_retries(
        self, prompt: str, schema: dict, system: str, photos: list[bytes], timeout: float
    ) -> dict:
        """The CLIs sometimes stop before reaching the model (a busy moment, a hiccup): try again, a little later.
        Usage limits and missing installs are not retried: waiting a few seconds won't change them."""
        for attempt, pause in enumerate(RETRY_PAUSES):
            try:
                return await self.tool.answer(prompt, schema, system, photos, timeout)
            except AssistantUnavailable as error:
                final = attempt == len(RETRY_PAUSES) - 1
                if final or "usage limit" in str(error) or not self.tool.installed():
                    raise
                await asyncio.sleep(pause)
        raise AssistantUnavailable("The assistant could not finish this request.")

    async def close(self) -> None:
        for tool in self.tools.values():
            await tool.close()

    def _working(self, change: int) -> None:
        self.working += change
        self.events.publish("assistant.status", self.status(), coalesce="assistant")

    def select(self, name: str) -> dict:
        if name not in self.tools:
            raise ValueError(f"Unknown assistant '{name}'")
        chosen = self.tools[name]
        if not chosen.installed():
            raise ValueError(chosen.setup_help)  # never switch to an assistant that cannot run
        if self.working:
            raise ValueError("The assistant is busy right now. Try again in a moment.")
        self.tool = chosen
        self.db.set_setting("assistant", name)
        status = self.status()
        self.events.publish("assistant.status", status)
        return status

    def status(self) -> dict:
        return {
            "active": self.tool.name,
            "working": self.working,
            "problem": None if self.tool.installed() else self.tool.setup_help,
            "tools": [
                {"name": tool.name, "label": tool.label, "installed": tool.installed()} for tool in self.tools.values()
            ],
        }
