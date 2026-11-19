"""Google Gemini LLM via the official `google-genai` SDK (verified against v3.5.0).

API used:
- client.aio.models.generate_content(model, contents, config): structured JSON output via
  config.response_mime_type="application/json" plus config.response_json_schema.
- await client.aio.models.generate_content_stream(...): async iterator of partial responses.
- response.usage_metadata.{prompt_token_count, candidates_token_count, thoughts_token_count}
- Function calling: config.tools=[Tool(function_declarations=[FunctionDeclaration(
  name, description, parameters_json_schema)])], automatic function calling disabled (our own
  loop runs the tools); response.function_calls; results go back as
  Part.from_function_response(name, response). The model's own Content is resent verbatim so
  its thought signatures survive (required by thinking models).
"""

import re
from collections.abc import AsyncIterator
from typing import Any

from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from app.providers.base import (
    AgentEntry,
    AgentTurn,
    Message,
    ProviderError,
    T,
    ToolCall,
    ToolResults,
    ToolSpec,
    UserTurn,
    record_usage,
)

_RETRYABLE_CODES = {408, 429, 500, 502, 503, 504}


class GeminiLLM:
    name = "gemini"

    def __init__(self, api_key: str, model: str, thinking_level: str = "minimal") -> None:
        if not api_key or not model:
            raise ValueError("GEMINI_API_KEY and LLM_MODEL must be set when LLM_PROVIDER=gemini")
        self.model = model
        self._thinking = types.ThinkingConfig(
            thinking_level=types.ThinkingLevel(thinking_level.upper())
        )
        self._client = genai.Client(api_key=api_key)

    @staticmethod
    def _split(messages: list[Message]) -> tuple[str | None, list[types.Content]]:
        system = "\n\n".join(m.content for m in messages if m.role == "system") or None
        contents = [
            types.Content(
                role="model" if m.role == "assistant" else "user",
                parts=[types.Part.from_text(text=m.content)],
            )
            for m in messages
            if m.role != "system"
        ]
        return system, contents

    @staticmethod
    def _record(usage: Any) -> None:
        if usage is None:
            return
        output = (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
        record_usage(usage.prompt_token_count or 0, output)

    def _error(self, exc: errors.APIError) -> ProviderError:
        retry_after = None
        if exc.code == 429:  # the API says how long to back off, e.g. "Please retry in 22.1s"
            m = re.search(r"retry in ([\d.]+)s", str(exc))
            retry_after = float(m.group(1)) if m else None
        return ProviderError(
            self.name,
            f"API error {exc.code}: {exc}",
            retryable=exc.code in _RETRYABLE_CODES,
            retry_after_s=retry_after,
        )

    async def structured(
        self, messages: list[Message], schema: type[T], *, temperature: float = 0.2
    ) -> T:
        system, contents = self._split(messages)
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            response_mime_type="application/json",
            response_json_schema=schema.model_json_schema(),
            thinking_config=self._thinking,
        )
        try:
            resp = await self._client.aio.models.generate_content(
                model=self.model, contents=contents, config=config
            )
        except errors.APIError as exc:
            raise self._error(exc) from exc
        self._record(resp.usage_metadata)
        try:
            return schema.model_validate_json(resp.text or "")
        except ValidationError as exc:
            # Malformed output is worth one more try: sampling makes it non-deterministic.
            raise ProviderError(
                self.name, f"invalid {schema.__name__} JSON", retryable=True
            ) from exc

    async def stream_text(
        self, messages: list[Message], *, temperature: float = 0.7, max_tokens: int = 300
    ) -> AsyncIterator[str]:
        system, contents = self._split(messages)
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            max_output_tokens=max_tokens,
            thinking_config=self._thinking,
        )
        usage = None
        try:
            stream = await self._client.aio.models.generate_content_stream(
                model=self.model, contents=contents, config=config
            )
            async for chunk in stream:
                usage = chunk.usage_metadata or usage
                if chunk.text:
                    yield chunk.text
        except errors.APIError as exc:
            raise self._error(exc) from exc
        finally:
            self._record(usage)

    async def agent_step(
        self,
        system: str,
        history: list[AgentEntry],
        tools: list[ToolSpec],
        *,
        temperature: float = 0.3,
    ) -> AgentTurn:
        contents: list[types.Content] = []
        for entry in history:
            if isinstance(entry, UserTurn):
                contents.append(
                    types.Content(role="user", parts=[types.Part.from_text(text=entry.text)])
                )
            elif isinstance(entry, AgentTurn):
                if isinstance(entry.raw, types.Content):
                    contents.append(entry.raw)  # verbatim: keeps thought signatures
                else:
                    parts = [types.Part.from_text(text=entry.text)] if entry.text else []
                    parts += [
                        types.Part(function_call=types.FunctionCall(name=c.name, args=c.args))
                        for c in entry.calls
                    ]
                    contents.append(types.Content(role="model", parts=parts))
            elif isinstance(entry, ToolResults):
                contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            types.Part.from_function_response(name=call.name, response=result)
                            for call, result in entry.results
                        ],
                    )
                )
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            thinking_config=self._thinking,
            tools=[
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t.name,
                            description=t.description,
                            parameters_json_schema=t.parameters,
                        )
                        for t in tools
                    ]
                )
            ],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        try:
            resp = await self._client.aio.models.generate_content(
                model=self.model, contents=contents, config=config
            )
        except errors.APIError as exc:
            raise self._error(exc) from exc
        self._record(resp.usage_metadata)
        content = resp.candidates[0].content if resp.candidates else None
        parts = (content.parts or []) if content else []
        text = "".join(p.text for p in parts if p.text and not p.thought)
        calls = tuple(
            ToolCall(id=fc.id or f"call_{i}", name=fc.name or "", args=dict(fc.args or {}))
            for i, fc in enumerate(resp.function_calls or [])
        )
        if not text and not calls:
            raise ProviderError(self.name, "empty agent reply", retryable=True)
        return AgentTurn(text=text.strip(), calls=calls, raw=content)
