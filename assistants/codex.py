"""Codex sessions and structured output schema conversion."""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
from pathlib import Path
from typing import Any

from openai_codex import ApprovalMode, AsyncCodex, CodexError, ImageInput, Sandbox, TextInput

from assistants.provider import MODEL, AssistantUnavailable, Tool, failure_message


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
