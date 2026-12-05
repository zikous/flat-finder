"""Contract and failure handling for structured assistant responses."""

from __future__ import annotations

import json
import os
import re

MODEL = os.environ.get("FLAT_FINDER_MODEL")  # e.g. "haiku"; default = the tool's own default


class AssistantUnavailable(Exception):
    """The assistant is missing, not signed in, timed out or answered in an unusable way."""


def failure_message(stdout: str, stderr: str = "") -> str:
    """Extract the provider's error from plain text, JSON or streamed result events."""
    messages = []
    for output in (stdout, stderr):
        try:
            records = [json.loads(output)]
        except ValueError:
            records = []
            for line in output.splitlines():
                try:
                    records.append(json.loads(line))
                except ValueError:
                    messages.append(line)
        for record in records:
            if isinstance(record, dict):
                for key in ("result", "error", "message"):
                    detail = record.get(key)
                    if isinstance(detail, dict):
                        detail = detail.get("message")
                    if isinstance(detail, str):
                        messages.append(detail)

    for message in reversed(messages):
        if re.search(r"(?:usage|rate|[0-9]+[- ]hour) limit|quota exceeded|rate_limit", message, re.I):
            reset = re.search(r"\bresets? (?:at )?[^\n{}\[\]\"]{1,80}", message, re.I)
            timing = f" ({reset[0].strip().rstrip('.')})" if reset else ""
            return f"The assistant has reached its usage limit{timing}. Try again later or switch assistants."
    return "The assistant could not finish this request. Check that it is signed in, then try again."


class Tool:
    name = ""
    label = ""
    setup_help = ""

    def installed(self) -> bool:
        raise NotImplementedError

    async def answer(self, prompt: str, schema: dict, system: str, photos: list[bytes], timeout: float) -> dict:
        raise NotImplementedError

    async def close(self) -> None:
        """Stop anything this tool keeps running between questions."""
