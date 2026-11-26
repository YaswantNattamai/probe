"""OpenAI LLM via the official `openai` SDK (verified against v3.69.1), using the Responses API.

API used:
- client.responses.create(text={"format": {type: "json_schema", name, schema, strict}}): strict
  structured output, validated again with Pydantic.
- client.responses.create(stream=True): events; text arrives in "response.output_text.delta",
  token usage on the response inside the final "response.completed" / "response.incomplete".
- Function calling: tools=[{type: "function", name, description, parameters, strict}]. Results go
  back as {type: "function_call_output", call_id, output}. Every output item of a reply is resent
  unchanged, because reasoning items must accompany the tool results that follow them.

Choices:
- store=False: resumes and answers are not kept as retrievable responses on OpenAI's side.
- Temperature is not sent: reasoning models don't all accept it, and an unsupported parameter
  fails the whole request.
- The SDK's own retries are off; ResilientLLM owns retries and timeouts.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx2
import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from app.agent.loop import json_schema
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

_RETRYABLE_CODES = {408, 409, 429, 500, 502, 503, 504}
# Sent with HTTP 429 like a rate limit, but waiting doesn't help: someone has to add credit or
# raise a limit.
_BILLING_CODES = {
    "insufficient_quota",
    "credit_balance_exhausted",
    "organization_spend_limit_exceeded",
    "project_spend_limit_exceeded",
    "api_key_spend_limit_exceeded",
    "organization_usage_limit_exceeded",
}


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema in the form strict mode requires: every object lists all its properties as
    required and forbids others, and there are no defaults."""

    def walk(node: Any, is_properties: bool = False) -> Any:
        if isinstance(node, list):
            return [walk(v) for v in node]
        if not isinstance(node, dict):
            return node
        if is_properties:  # keys here are field names, not schema keywords
            return {k: walk(v) for k, v in node.items()}
        out = {k: walk(v, k == "properties") for k, v in node.items() if k != "default"}
        if "properties" in out:
            out["required"] = list(out["properties"])
            out["additionalProperties"] = False
        return out

    return walk(json_schema(model))  # type: ignore[no-any-return]


class OpenAILLM:
    name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str,
        thinking_level: str = "minimal",
        *,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        if not api_key or not model:
            raise ValueError("OPENAI_API_KEY and LLM_MODEL must be set when LLM_PROVIDER=openai")
        self.model = model
        # "minimal" means "as fast as possible" in our settings; OpenAI calls that "none".
        self._reasoning: Any = {"effort": "none" if thinking_level == "minimal" else thinking_level}
        self._client = AsyncOpenAI(api_key=api_key, max_retries=0, http_client=http_client)

    @staticmethod
    def _split(messages: list[Message]) -> tuple[str | None, Any]:
        system = "\n\n".join(m.content for m in messages if m.role == "system") or None
        items = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
        return system, items

    @staticmethod
    def _record(usage: Any) -> None:
        if usage is not None:  # output_tokens already includes reasoning tokens
            record_usage(usage.input_tokens, usage.output_tokens)

    def _error(self, exc: openai.APIError) -> ProviderError:
        if not isinstance(exc, openai.APIStatusError):
            # No HTTP status: the connection failed, or the stream reported an error itself.
            billing = exc.code in _BILLING_CODES or exc.type in _BILLING_CODES
            return ProviderError(self.name, f"API error: {exc}", retryable=not billing)
        billing = exc.code in _BILLING_CODES or exc.type in _BILLING_CODES
        retry_after = None
        if exc.status_code == 429 and not billing:
            try:
                retry_after = float(exc.response.headers.get("retry-after", ""))
            except ValueError:
                retry_after = None
        return ProviderError(
            self.name,
            f"API error {exc.status_code}: {exc}",
            retryable=exc.status_code in _RETRYABLE_CODES and not billing,
            retry_after_s=retry_after,
        )

    async def structured(
        self, messages: list[Message], schema: type[T], *, temperature: float = 0.2
    ) -> T:
        system, items = self._split(messages)
        try:
            resp = await self._client.responses.create(
                model=self.model,
                instructions=system,
                input=items,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": schema.__name__,
                        "schema": strict_schema(schema),
                        "strict": True,
                    }
                },
                reasoning=self._reasoning,
                store=False,
            )
        except openai.APIError as exc:
            raise self._error(exc) from exc
        self._record(resp.usage)
        try:
            return schema.model_validate_json(resp.output_text)
        except ValidationError as exc:
            # A refusal, cut-off or out-of-range reply is worth one more try: sampling varies.
            raise ProviderError(
                self.name, f"invalid {schema.__name__} JSON", retryable=True
            ) from exc

    async def stream_text(
        self, messages: list[Message], *, temperature: float = 0.7, max_tokens: int = 300
    ) -> AsyncIterator[str]:
        system, items = self._split(messages)
        try:
            stream = await self._client.responses.create(
                model=self.model,
                instructions=system,
                input=items,
                max_output_tokens=max_tokens,
                reasoning=self._reasoning,
                store=False,
                stream=True,
            )
            async with stream:  # closes the connection when the candidate interrupts
                async for event in stream:
                    if event.type == "response.output_text.delta":
                        yield event.delta
                    elif event.type in ("response.completed", "response.incomplete"):
                        self._record(event.response.usage)
                    elif event.type == "response.failed":
                        err = event.response.error
                        raise ProviderError(
                            self.name,
                            f"stream failed: {err.message if err else 'unknown error'}",
                            retryable=not (err and err.code in _BILLING_CODES),
                        )
        except openai.APIError as exc:
            raise self._error(exc) from exc

    async def agent_step(
        self,
        system: str,
        history: list[AgentEntry],
        tools: list[ToolSpec],
        *,
        temperature: float = 0.3,
    ) -> AgentTurn:
        items: Any = []
        for entry in history:
            if isinstance(entry, UserTurn):
                items.append({"role": "user", "content": entry.text})
            elif isinstance(entry, AgentTurn):
                if isinstance(entry.raw, list):
                    items += entry.raw
                    continue
                if entry.text:
                    items.append({"role": "assistant", "content": entry.text})
                items += [
                    {
                        "type": "function_call",
                        "call_id": c.id,
                        "name": c.name,
                        "arguments": json.dumps(c.args),
                    }
                    for c in entry.calls
                ]
            elif isinstance(entry, ToolResults):
                items += [
                    {
                        "type": "function_call_output",
                        "call_id": call.id,
                        "output": json.dumps(result, ensure_ascii=False, default=str),
                    }
                    for call, result in entry.results
                ]
        # strict=False: our tools have optional arguments, which strict mode forbids. The agent
        # loop validates every argument and sends errors back to the model anyway.
        tool_params: Any = [
            {
                "type": "function",
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
                "strict": False,
            }
            for t in tools
        ]
        try:
            resp = await self._client.responses.create(
                model=self.model,
                instructions=system,
                input=items,
                tools=tool_params,
                reasoning=self._reasoning,
                store=False,
            )
        except openai.APIError as exc:
            raise self._error(exc) from exc
        self._record(resp.usage)
        calls = tuple(
            ToolCall(id=o.call_id, name=o.name, args=self._args(o.arguments))
            for o in resp.output
            if o.type == "function_call"
        )
        text = resp.output_text.strip()
        if not text and not calls:
            raise ProviderError(self.name, "empty agent reply", retryable=True)
        return AgentTurn(text=text, calls=calls, raw=[o.to_dict() for o in resp.output])

    def _args(self, raw: str) -> dict[str, Any]:
        try:
            args = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            raise ProviderError(self.name, "invalid tool arguments", retryable=True) from exc
        if not isinstance(args, dict):
            raise ProviderError(self.name, "tool arguments are not an object", retryable=True)
        return args
