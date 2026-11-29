"""The AI assistant: how the Claude and Codex command-line tools are run."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from store import Store

LLM_PROVIDER = os.environ.get("FLAT_FINDER_LLM", "auto")  # claude, codex or auto
LLM_MODEL = os.environ.get("FLAT_FINDER_MODEL")  # e.g. "haiku"; default = the CLI default

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(Exception):
    """The assistant is missing, not signed in, timed out or returned unusable output."""


async def run_command(args: list[str], prompt: str, timeout: float, setup_help: str, cwd: str) -> str:
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )
    except FileNotFoundError:
        raise LLMUnavailable(setup_help) from None

    try:
        out, err = await asyncio.wait_for(process.communicate(prompt.encode()), timeout)
    except (TimeoutError, asyncio.CancelledError) as error:
        if process.returncode is None:
            process.kill()
        await process.wait()
        if isinstance(error, asyncio.CancelledError):
            raise
        raise LLMUnavailable(f"The assistant took longer than {int(timeout)}s. Try again.") from None

    if process.returncode:
        detail = (err or out).decode(errors="replace").strip()[:300]
        raise LLMUnavailable(
            f"The assistant exited with code {process.returncode}: {detail or 'no output'}. {setup_help}"
        )
    return out.decode(errors="replace")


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
    binary = os.environ.get("FLAT_FINDER_CLAUDE", "claude")
    setup_help = (
        "Claude Code is not available. Install it (https://claude.com/claude-code), run `claude` once to sign in, "
        "then retry. Set FLAT_FINDER_CLAUDE if the binary is not on PATH."
    )

    async def complete(self, prompt: str, schema: dict, system: str, timeout: float) -> dict:
        args = [
            self.binary,
            "-p",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(schema),
            "--tools",
            "",
            "--no-session-persistence",
            "--system-prompt",
            system,
        ]
        if LLM_MODEL:
            args += ["--model", LLM_MODEL]
        with tempfile.TemporaryDirectory() as folder:
            out = await run_command(args, prompt, timeout, self.setup_help, folder)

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
    binary = os.environ.get("FLAT_FINDER_CODEX", "codex")
    setup_help = (
        "Codex is not available. Install the Codex CLI (https://developers.openai.com/codex/cli), "
        "run `codex login`, then retry. Set FLAT_FINDER_CODEX if the binary is not on PATH."
    )

    async def complete(self, prompt: str, schema: dict, system: str, timeout: float) -> dict:
        with tempfile.TemporaryDirectory() as folder:
            schema_file = Path(folder) / "schema.json"
            answer_file = Path(folder) / "answer.json"
            schema_file.write_text(json.dumps(strict_schema(schema)))
            args = [
                self.binary,
                "exec",
                "--output-schema",
                str(schema_file),
                "--output-last-message",
                str(answer_file),
                "--sandbox",
                "read-only",
                "--skip-git-repo-check",
                "--ephemeral",
            ]
            if LLM_MODEL:
                args += ["--model", LLM_MODEL]
            await run_command([*args, "-"], f"{system}\n\n{prompt}", timeout, self.setup_help, folder)
            try:
                return json.loads(answer_file.read_text())
            except (OSError, ValueError):
                raise LLMUnavailable("Codex did not return a JSON answer.") from None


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


PROVIDERS = {provider.name: provider for provider in (ClaudeCode(), Codex())}


class LLM:
    """What the rest of the app uses: ask for structured output with whichever assistant is selected."""

    def __init__(self, store: Store):
        self.store = store
        saved = store.get_setting("assistant")
        self.provider = PROVIDERS.get(saved) or PROVIDERS.get(LLM_PROVIDER)
        if self.provider is None:
            self.provider = next((p for p in PROVIDERS.values() if p.installed()), PROVIDERS["claude"])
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
            raise LLMUnavailable(
                f"The assistant's answer did not match the expected shape: {error.errors()[0]['msg']}"
            ) from None

    def select(self, name: str) -> None:
        if name not in PROVIDERS:
            raise ValueError(f"Unknown assistant '{name}'")
        if self.in_flight:
            raise ValueError("The assistant is busy right now. Try again in a moment.")
        chosen = PROVIDERS[name]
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
                {
                    "name": provider.name,
                    "label": provider.label,
                    "installed": provider.installed(),
                    "active": provider.name == self.provider.name,
                }
                for provider in PROVIDERS.values()
            ],
        }
