"""The OpenAI provider, run through the real SDK against a scripted HTTP transport."""

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from pydantic import BaseModel

from app.agent.loop import json_schema
from app.agent.prep.schemas import PlanProposal
from app.providers.base import (
    Message,
    ProviderError,
    ToolCall,
    ToolResults,
    ToolSpec,
    UserTurn,
    track_usage,
)
from app.providers.openai_llm import OpenAILLM
from app.providers.resilience import ResilientLLM
from app.schemas.ai import AnswerAssessment, CandidateProfile, CustomTopicDraft, InterviewPlan
from app.schemas.report import ModelAnswersDraft, SayItBetterDraft, TopicJudgement

MESSAGES = [Message("system", "Be brief."), Message("user", "Hi")]
DRAFT = {"missing": ["metrics"], "improved_answer": "I cut latency."}
USAGE = {
    "input_tokens": 10,
    "input_tokens_details": {"cached_tokens": 0},
    "output_tokens": 5,
    "output_tokens_details": {"reasoning_tokens": 0},
    "total_tokens": 15,
}


def text_item(text: str) -> dict[str, Any]:
    part = {"type": "output_text", "text": text, "annotations": []}
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "content": [part],
    }


def response(*output: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 0,
        "model": "test-model",
        "status": "completed",
        "output": list(output),
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "usage": USAGE,
        **extra,
    }


def sse(*events: dict[str, Any]) -> httpx2.Response:
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})


def api_error(status: int, code: str, **headers: str) -> httpx2.Response:
    body = {"error": {"message": "nope", "type": "some_error", "code": code, "param": None}}
    return httpx2.Response(status, json=body, headers=headers)


def provider(
    *replies: httpx2.Response, thinking: str = "minimal"
) -> tuple[OpenAILLM, list[dict[str, Any]]]:
    queue, sent = list(replies), []

    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/v1/responses"
        sent.append(json.loads(request.content))
        return queue.pop(0)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handle))
    return OpenAILLM("sk-test", "test-model", thinking, http_client=client), sent


async def test_structured_sends_a_strict_schema_and_records_usage() -> None:
    llm, sent = provider(httpx2.Response(200, json=response(text_item(json.dumps(DRAFT)))))
    with track_usage() as usage:
        out = await llm.structured(MESSAGES, SayItBetterDraft)
    assert out == SayItBetterDraft(**DRAFT)  # type: ignore[arg-type]
    assert (usage.input_tokens, usage.output_tokens, usage.calls) == (10, 5, 1)
    body = sent[0]
    assert body["instructions"] == "Be brief." and body["input"] == [
        {"role": "user", "content": "Hi"}
    ]
    assert body["text"]["format"]["type"] == "json_schema" and body["text"]["format"]["strict"]
    assert body["reasoning"] == {"effort": "none"} and body["store"] is False
    assert "temperature" not in body


@pytest.mark.parametrize(
    "schema",
    [
        CandidateProfile,
        InterviewPlan,
        AnswerAssessment,
        CustomTopicDraft,
        TopicJudgement,
        SayItBetterDraft,
        ModelAnswersDraft,
    ],
)
async def test_every_schema_we_send_follows_the_strict_rules(schema: type[BaseModel]) -> None:
    """Strict mode rejects the request unless every object lists all its properties as required
    and forbids extra ones."""
    llm, sent = provider(httpx2.Response(200, json=response()))
    with pytest.raises(ProviderError):  # the scripted reply is empty; only the request matters
        await llm.structured(MESSAGES, schema)

    def check(node: Any) -> None:
        if isinstance(node, dict):
            assert not {"default", "allOf", "not", "if", "oneOf"} & (
                node.keys() if "type" in node or "$ref" in node or "anyOf" in node else set()
            )
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for v in node.values():
                check(v)
        elif isinstance(node, list):
            for v in node:
                check(v)

    check(sent[0]["text"]["format"]["schema"])


async def test_unusable_structured_replies_are_retryable() -> None:
    refusal = text_item("")
    refusal["content"] = [{"type": "refusal", "refusal": "I can't help with that."}]
    for item in (text_item('{"missing": ["met'), refusal):  # cut off mid-JSON, then refused
        llm, _ = provider(httpx2.Response(200, json=response(item)))
        with pytest.raises(ProviderError) as e:
            await llm.structured(MESSAGES, SayItBetterDraft)
        assert e.value.retryable


async def test_stream_yields_text_and_records_usage() -> None:
    def delta(text: str) -> dict[str, Any]:
        return {
            "type": "response.output_text.delta",
            "delta": text,
            "item_id": "msg_1",
            "output_index": 0,
            "content_index": 0,
            "sequence_number": 1,
            "logprobs": [],
        }

    done = {"type": "response.completed", "sequence_number": 3, "response": response()}
    llm, sent = provider(sse(delta("Hello "), delta("there."), done))
    with track_usage() as usage:
        chunks = [c async for c in llm.stream_text(MESSAGES, max_tokens=120)]
    assert chunks == ["Hello ", "there."] and usage.total == 15
    assert sent[0]["stream"] is True and sent[0]["max_output_tokens"] == 120


async def test_a_failed_stream_raises() -> None:
    error = {"code": "server_error", "message": "boom"}
    failed = response(status="failed", error=error)
    llm, _ = provider(sse({"type": "response.failed", "sequence_number": 1, "response": failed}))
    with pytest.raises(ProviderError, match="boom") as e:
        [c async for c in llm.stream_text(MESSAGES)]
    assert e.value.retryable


async def test_agent_step_round_trip_resends_every_output_item() -> None:
    reasoning = {"id": "rs_1", "type": "reasoning", "summary": [], "encrypted_content": "abc"}
    call = {
        "id": "fc_1",
        "type": "function_call",
        "call_id": "call_1",
        "name": "get_progress",
        "arguments": '{"days": 7}',
        "status": "completed",
    }
    llm, sent = provider(
        httpx2.Response(200, json=response(reasoning, call)),
        httpx2.Response(200, json=response(text_item("All done."))),
    )
    tools = [ToolSpec("get_progress", "Scores so far", json_schema(PlanProposal))]
    first = await llm.agent_step("sys", [UserTurn("Plan my week")], tools)
    assert first.calls == (ToolCall("call_1", "get_progress", {"days": 7}),) and not first.text
    result = ToolResults(((first.calls[0], {"score": 3}),))
    second = await llm.agent_step("sys", [UserTurn("Plan my week"), first, result], tools)
    assert second.text == "All done." and not second.calls

    assert sent[0]["tools"][0]["name"] == "get_progress" and sent[0]["tools"][0]["strict"] is False
    assert sent[1]["input"] == [
        {"role": "user", "content": "Plan my week"},
        reasoning,
        call,
        {"type": "function_call_output", "call_id": "call_1", "output": '{"score": 3}'},
    ]


@pytest.mark.parametrize(
    ("reply", "retryable", "wait"),
    [
        (api_error(429, "rate_limit_exceeded", **{"retry-after": "2"}), True, 2.0),
        (api_error(429, "credit_balance_exhausted"), False, None),
        (api_error(429, "insufficient_quota"), False, None),
        (api_error(503, "server_is_overloaded"), True, None),
        (api_error(401, "invalid_api_key"), False, None),
    ],
)
async def test_errors_are_classified(
    reply: httpx2.Response, retryable: bool, wait: float | None
) -> None:
    llm, _ = provider(reply)
    with pytest.raises(ProviderError) as e:
        await llm.structured(MESSAGES, SayItBetterDraft)
    assert e.value.retryable is retryable and e.value.retry_after_s == wait


async def test_running_out_of_credit_is_not_retried() -> None:
    reply: Callable[[], httpx2.Response] = lambda: api_error(429, "credit_balance_exhausted")  # noqa: E731
    llm, sent = provider(reply(), reply(), reply())
    with pytest.raises(ProviderError):
        await ResilientLLM(llm, retries=2).structured(MESSAGES, SayItBetterDraft)
    assert len(sent) == 1


async def test_thinking_level_is_passed_through_when_not_minimal() -> None:
    llm, sent = provider(
        httpx2.Response(200, json=response(text_item(json.dumps(DRAFT)))), thinking="low"
    )
    await llm.structured(MESSAGES, SayItBetterDraft)
    assert sent[0]["reasoning"] == {"effort": "low"}
