"""The AI assistant: the Claude or Codex command-line tool, asked for answers in a fixed JSON shape."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from infra.db import Database
from infra.events import EventBus
from infra.limits import Limits

MODEL = os.environ.get("FLAT_FINDER_MODEL")  # e.g. "haiku"; default = the tool's own default
T = TypeVar("T", bound=BaseModel)
RETRY_PAUSES = (2, 6, 0)  # seconds to wait after a failed attempt; three attempts in all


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


async def run_tool(args: list[str], stdin: str, timeout: float, setup_help: str, cwd: str) -> str:
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )
    except FileNotFoundError:
        raise AssistantUnavailable(setup_help) from None

    try:
        out, err = await asyncio.wait_for(process.communicate(stdin.encode()), timeout)
    except (TimeoutError, asyncio.CancelledError) as error:
        if process.returncode is None:
            process.kill()
        await process.wait()
        if isinstance(error, asyncio.CancelledError):
            raise
        raise AssistantUnavailable(f"The assistant took longer than {int(timeout)}s.") from None

    if process.returncode:
        raise AssistantUnavailable(failure_message(out.decode(errors="replace"), err.decode(errors="replace")))
    return out.decode(errors="replace")


class Tool:
    name = ""
    label = ""
    binary = ""
    setup_help = ""

    def installed(self) -> bool:
        return shutil.which(self.binary) is not None

    async def answer(self, prompt: str, schema: dict, system: str, photos: list[bytes], timeout: float) -> dict:
        raise NotImplementedError


class Claude(Tool):
    name = "claude"
    label = "Claude"
    binary = os.environ.get("FLAT_FINDER_CLAUDE", "claude")
    setup_help = "Claude Code is not available. Install it (https://claude.com/claude-code) and run `claude` once."

    async def answer(self, prompt: str, schema: dict, system: str, photos: list[bytes], timeout: float) -> dict:
        args = [self.binary, "-p", "--json-schema", json.dumps(schema), "--tools", "", "--no-session-persistence"]
        args += ["--system-prompt", system]
        if MODEL:
            args += ["--model", MODEL]
        if photos:
            # Photos travel as image blocks of one stream-json message; the answer comes back as a stream too.
            args += ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
            content = [{"type": "text", "text": prompt}]
            for photo in photos:
                data = base64.b64encode(photo).decode()
                content.append(
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}
                )
            stdin = json.dumps({"type": "user", "message": {"role": "user", "content": content}})
        else:
            args += ["--output-format", "json"]
            stdin = prompt

        with tempfile.TemporaryDirectory() as folder:
            out = await run_tool(args, stdin, timeout, self.setup_help, folder)

        try:
            if photos:
                events = [json.loads(line) for line in out.splitlines() if line.strip()]
                result = next(event for event in reversed(events) if event.get("type") == "result")
            else:
                result = json.loads(out)
        except (json.JSONDecodeError, StopIteration):
            raise AssistantUnavailable("Claude answered with something that is not JSON.") from None

        if result.get("is_error"):
            raise AssistantUnavailable(failure_message(json.dumps(result)))
        if result.get("structured_output") is not None:
            return result["structured_output"]
        try:
            return json.loads(result.get("result") or "")
        except json.JSONDecodeError:
            raise AssistantUnavailable("Claude did not answer in the expected shape.") from None


class Codex(Tool):
    name = "codex"
    label = "Codex"
    binary = os.environ.get("FLAT_FINDER_CODEX", "codex")
    setup_help = "Codex is not available. Install the Codex CLI and run `codex login`."

    async def answer(self, prompt: str, schema: dict, system: str, photos: list[bytes], timeout: float) -> dict:
        with tempfile.TemporaryDirectory() as folder:
            schema_file = Path(folder) / "schema.json"
            answer_file = Path(folder) / "answer.json"
            schema_file.write_text(json.dumps(strict_schema(schema)))
            args = [self.binary, "exec", "--output-schema", str(schema_file), "--output-last-message", str(answer_file)]
            args += ["--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral"]
            if MODEL:
                args += ["--model", MODEL]
            for number, photo in enumerate(photos, start=1):
                photo_file = Path(folder) / f"photo-{number}.jpg"
                photo_file.write_bytes(photo)
                args.append(f"--image={photo_file}")
            await run_tool([*args, "-"], f"{system}\n\n{prompt}", timeout, self.setup_help, folder)
            try:
                return json.loads(answer_file.read_text())
            except (OSError, ValueError):
                raise AssistantUnavailable("Codex did not answer with JSON.") from None


def strict_schema(schema: dict) -> dict:
    """OpenAI's structured output wants every object closed, every property required, and no defaults."""

    def fix(node):
        if isinstance(node, dict):
            node = {key: fix(value) for key, value in node.items() if key not in ("default", "title")}
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            return node
        if isinstance(node, list):
            return [fix(item) for item in node]
        return node

    return fix(schema)


TOOLS = {tool.name: tool for tool in (Claude(), Codex())}


class Assistant:
    """Ask the selected tool a question and get back a validated Pydantic model."""

    def __init__(self, db: Database, limits: Limits, events: EventBus):
        self.db = db
        self.limits = limits
        self.events = events
        saved = db.get_setting("assistant") or os.environ.get("FLAT_FINDER_ASSISTANT")
        self.tool = TOOLS.get(saved or "") or next((t for t in TOOLS.values() if t.installed()), TOOLS["claude"])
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

    def _working(self, change: int) -> None:
        self.working += change
        self.events.publish("assistant.status", self.status(), coalesce="assistant")

    def select(self, name: str) -> dict:
        if name not in TOOLS:
            raise ValueError(f"Unknown assistant '{name}'")
        chosen = TOOLS[name]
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
                {"name": tool.name, "label": tool.label, "installed": tool.installed()} for tool in TOOLS.values()
            ],
        }
