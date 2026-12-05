"""Claude Code structured text and image requests."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKError, CLINotFoundError, ResultMessage, query

from assistants.provider import MODEL, AssistantUnavailable, Tool, failure_message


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
