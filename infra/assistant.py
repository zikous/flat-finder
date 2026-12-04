"""The AI assistant: the Claude or Codex command-line tool, asked for answers in a fixed JSON shape."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, TypeVar

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKError, CLINotFoundError, ResultMessage, query
from openai_codex import ApprovalMode, AsyncCodex, CodexError, ImageInput, Sandbox, TextInput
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


class Claude(Tool):
    """Claude Code through Anthropic's Agent SDK: no tools, no saved session, the answer as validated JSON."""

    name = "claude"
    label = "Claude"
    binary = os.environ.get("FLAT_FINDER_CLAUDE", "claude")
    setup_help = "Claude Code is not available. Install it (https://claude.com/claude-code) and run `claude` once."

    def installed(self) -> bool:
        return shutil.which(self.binary) is not None

    async def answer(self, prompt: str, schema: dict, system: str, photos: list[bytes], timeout: float) -> dict:
        options = ClaudeAgentOptions(
            cli_path=shutil.which(self.binary),
            system_prompt=system,
            tools=[],
            setting_sources=[],  # nothing from the user's own Claude settings or projects
            output_format={"type": "json_schema", "schema": schema},
            model=MODEL,
            extra_args={"no-session-persistence": None},
        )
        try:
            async with asyncio.timeout(timeout):
                result = None
                async for message in query(prompt=self._prompt(prompt, photos), options=options):
                    if isinstance(message, ResultMessage):
                        result = message
        except TimeoutError:
            raise AssistantUnavailable(f"The assistant took longer than {int(timeout)}s.") from None
        except CLINotFoundError:
            raise AssistantUnavailable(self.setup_help) from None
        except ClaudeSDKError as error:
            raise AssistantUnavailable(failure_message(str(error), getattr(error, "stderr", None) or "")) from None

        if result is None:
            raise AssistantUnavailable("Claude did not answer.")
        if result.is_error:
            raise AssistantUnavailable(failure_message(json.dumps({"result": result.result, "error": result.errors})))
        if result.structured_output is not None:
            return result.structured_output
        try:
            return json.loads(result.result or "")
        except json.JSONDecodeError:
            raise AssistantUnavailable("Claude did not answer in the expected shape.") from None

    @staticmethod
    async def _prompt(text: str, photos: list[bytes]):
        """The question as one message, its photos as image blocks."""
        content: list[dict] = [{"type": "text", "text": text}]
        for photo in photos:
            data = base64.b64encode(photo).decode()
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
        yield {"type": "user", "message": {"role": "user", "content": content}}


class Codex(Tool):
    """Codex through OpenAI's SDK. One Codex process stays running and each question is a fresh, throwaway thread."""

    name = "codex"
    label = "Codex"
    setup_help = "Codex is not available. Install the Codex CLI and run `codex login`."

    def __init__(self):
        self._codex: AsyncCodex | None = None
        self._starting = asyncio.Lock()

    def installed(self) -> bool:
        # The SDK brings its own Codex; what is needed is a login.
        return shutil.which("codex") is not None or (Path.home() / ".codex" / "auth.json").exists()

    async def close(self) -> None:
        codex, self._codex = self._codex, None
        if codex:
            await codex.close()

    async def _client(self) -> AsyncCodex:
        async with self._starting:
            if self._codex is None:
                codex = AsyncCodex()
                await codex.__aenter__()
                self._codex = codex
            return self._codex

    async def answer(self, prompt: str, schema: dict, system: str, photos: list[bytes], timeout: float) -> dict:
        try:
            async with asyncio.timeout(timeout):
                codex = await self._client()
                thread = await codex.thread_start(
                    model=MODEL, sandbox=Sandbox.read_only, ephemeral=True, approval_mode=ApprovalMode.deny_all
                )
                content: list = [TextInput(f"{system}\n\n{prompt}")]
                content += [ImageInput("data:image/jpeg;base64," + base64.b64encode(p).decode()) for p in photos]
                turn = await thread.run(content, output_schema=strict_schema(schema))
        except TimeoutError:
            raise AssistantUnavailable(f"The assistant took longer than {int(timeout)}s.") from None
        except (CodexError, OSError) as error:
            self._codex = None  # start a fresh Codex next time
            raise AssistantUnavailable(failure_message(str(error))) from None

        if turn.error is not None:
            raise AssistantUnavailable(failure_message(str(turn.error)))
        try:
            return json.loads(turn.final_response or "")
        except ValueError:
            raise AssistantUnavailable("Codex did not answer with JSON.") from None


def strict_schema(schema: dict) -> dict:
    """OpenAI's structured output wants every object closed, every property required, and no defaults."""

    def fix(node: Any) -> Any:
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

    async def close(self) -> None:
        for tool in TOOLS.values():
            await tool.close()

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
