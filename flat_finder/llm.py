"""The AI assistant behind brief and listing reading.

Flat Finder talks to a locally installed, signed-in command-line assistant. Each one is a small
`Provider` class that knows how to ask for structured JSON and report what it used. Adding another
assistant means adding one class here; nothing else in the app changes.

  - ClaudeCode: the Claude Code CLI (`claude`)
  - Codex:      the OpenAI Codex CLI (`codex`)

Choose with FLAT_FINDER_LLM=claude|codex|auto (auto picks the first one that is installed).
"""
from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from . import config
from .store import Store

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(Exception):
    """The assistant is missing, not signed in, timed out or returned unusable output."""


async def run_command(args: list[str], stdin_text: str, timeout: float, setup_help: str) -> tuple[str, str]:
    """Run a CLI with the prompt on stdin. Returns (stdout, stderr)."""
    try:
        with tempfile.TemporaryDirectory() as cwd:  # a neutral folder: no project files or settings leak in
            process = await asyncio.create_subprocess_exec(
                *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, cwd=cwd,
            )
            try:
                out, err = await asyncio.wait_for(process.communicate(stdin_text.encode()), timeout)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                raise LLMUnavailable(f"The assistant took longer than {int(timeout)}s. Try again.") from None
    except FileNotFoundError:
        raise LLMUnavailable(setup_help) from None

    if process.returncode != 0:
        detail = (err.decode(errors="replace") or out.decode(errors="replace")).strip()[:300]
        raise LLMUnavailable(f"The assistant exited with code {process.returncode}: {detail or 'no output'}. {setup_help}")
    return out.decode(errors="replace"), err.decode(errors="replace")


class Provider:
    name = "base"
    label = "Assistant"
    binary = ""
    setup_help = ""

    def installed(self) -> bool:
        return shutil.which(self.binary) is not None

    async def complete(self, prompt: str, schema: dict, system: str, timeout: float) -> dict:
        raise NotImplementedError


class ClaudeCode(Provider):
    name = "claude"
    label = "Claude"
    binary = config.CLAUDE_BIN
    setup_help = (
        "Claude Code is not available. Install it (https://claude.com/claude-code), run `claude` once to sign in, "
        "then retry. Set FLAT_FINDER_CLAUDE if the binary is not on PATH."
    )

    async def complete(self, prompt: str, schema: dict, system: str, timeout: float) -> dict:
        args = [
            self.binary, "-p", "--output-format", "json", "--json-schema", json.dumps(schema),
            "--tools", "", "--no-session-persistence", "--system-prompt", system,
        ]
        if config.LLM_MODEL:
            args += ["--model", config.LLM_MODEL]
        out, _ = await run_command(args, prompt, timeout, self.setup_help)

        try:
            envelope = json.loads(out)
        except json.JSONDecodeError:
            raise LLMUnavailable("Claude returned output that was not JSON.") from None
        if envelope.get("is_error"):
            raise LLMUnavailable(f"Claude reported an error: {str(envelope.get('result'))[:300]}")

        data = envelope.get("structured_output")
        if data is None:
            try:
                data = json.loads(envelope.get("result") or "")
            except json.JSONDecodeError:
                raise LLMUnavailable("Claude did not return structured output.") from None

        return data


class Codex(Provider):
    name = "codex"
    label = "Codex"
    binary = config.CODEX_BIN
    setup_help = (
        "Codex is not available. Install the Codex CLI (https://developers.openai.com/codex/cli), "
        "run `codex login`, then retry. Set FLAT_FINDER_CODEX if the binary is not on PATH."
    )

    async def complete(self, prompt: str, schema: dict, system: str, timeout: float) -> dict:
        # Codex has no separate system prompt, so the instructions go in front of the text.
        full_prompt = f"{system}\n\n{prompt}"
        with tempfile.TemporaryDirectory() as folder:
            schema_file = Path(folder) / "schema.json"
            schema_file.write_text(json.dumps(strict_schema(schema)))
            args = [
                self.binary, "exec", "--json", "--output-schema", str(schema_file),
                "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral",
            ]
            if config.LLM_MODEL:
                args += ["--model", config.LLM_MODEL]
            args.append("-")  # read the prompt from stdin
            out, _ = await run_command(args, full_prompt, timeout, self.setup_help)

        answer = None
        for line in out.splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            item = event.get("item") or {}
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                answer = item.get("text")
            elif event.get("type") in ("turn.failed", "error"):
                raise LLMUnavailable(f"Codex reported an error: {str(event)[:300]}")

        if not answer:
            raise LLMUnavailable("Codex did not return an answer.")
        try:
            return json.loads(answer)
        except json.JSONDecodeError:
            raise LLMUnavailable("Codex did not return JSON.") from None


def strict_schema(schema: dict) -> dict:
    """OpenAI's structured output wants every object closed, with every property required, and no defaults."""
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


PROVIDERS: dict[str, type[Provider]] = {"claude": ClaudeCode, "codex": Codex}


def choose_provider() -> Provider:
    wanted = config.LLM_PROVIDER
    if wanted in PROVIDERS:
        return PROVIDERS[wanted]()
    for provider_class in PROVIDERS.values():  # auto: first one that is installed
        provider = provider_class()
        if provider.installed():
            return provider
    return ClaudeCode()


class LLM:
    """What the rest of the app uses: ask for structured output with whichever assistant is selected."""

    def __init__(self, store: Store):
        self.store = store
        saved = store.get_setting("assistant")
        self.provider = PROVIDERS[saved]() if saved in PROVIDERS else choose_provider()
        self.in_flight = 0
        self._limit = asyncio.Semaphore(3)  # never more than three assistant processes at once

    async def structured(self, prompt: str, model: type[T], system: str, timeout: float = 120) -> T:
        async with self._limit:
            self.in_flight += 1
            try:
                data = await self.provider.complete(prompt, model.model_json_schema(), system, timeout)
            finally:
                self.in_flight -= 1
        try:
            return model.model_validate(data)
        except ValidationError as error:
            raise LLMUnavailable(f"The assistant's answer did not match the expected shape: {error.errors()[0]['msg']}") from None

    def select(self, name: str) -> None:
        if name not in PROVIDERS:
            raise ValueError(f"Unknown assistant '{name}'")
        if self.in_flight:
            raise ValueError("The assistant is busy right now. Try again in a moment.")
        chosen = PROVIDERS[name]()
        if not chosen.installed():
            raise ValueError(chosen.setup_help)  # never switch to an assistant that cannot run
        self.provider = chosen
        self.store.set_setting("assistant", name)

    def status(self) -> dict:
        """For the navbar: which assistants exist, which is selected, and whether it is working right now."""
        return {
            "active": self.provider.name,
            "live": self.in_flight,
            "problem": None if self.provider.installed() else self.provider.setup_help,
            "providers": [
                {"name": cls.name, "label": cls.label, "installed": cls().installed(), "active": cls.name == self.provider.name}
                for cls in PROVIDERS.values()
            ],
        }
