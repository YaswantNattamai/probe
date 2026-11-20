"""A small, explicit agent loop: plan -> act (call tools) -> observe -> repeat (D40).

Built by hand rather than with an agent framework so every rule is visible and testable:
  - Tools are typed: arguments are validated with Pydantic before a tool runs. A validation
    error goes back to the model as an observation, so it can correct itself.
  - A tool that raises ToolError (or crashes) produces an error observation, never a crash.
  - Budgets: at most `max_steps` model turns, `max_calls_per_tool` calls to any one tool, a
    token budget and a wall-clock deadline. The same call repeated with the same arguments is
    answered with a pointer to the earlier result instead of running again (loop breaker).
  - A "terminal" tool ends the run when it accepts its input (e.g. a plan that passed checks).
  - Every step is recorded (tool, arguments summary, outcome, timing) for the UI and evals.
The loop knows nothing about prep plans: tools and prompts are supplied by the caller.
"""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from app.providers.base import (
    AgentEntry,
    AgentTurn,
    LLMProvider,
    ToolCall,
    ToolResults,
    ToolSpec,
    track_usage,
)


class ToolError(Exception):
    """A tool's expected failure, shown to the model (e.g. "no such report")."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    handler: Callable[[Any], Awaitable[dict[str, Any]]]
    label: str  # human-readable progress line, e.g. "Reading your recent reports"
    terminal: bool = False  # ends the run when the result says {"accepted": true}

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, json_schema(self.args))


@dataclass
class Step:
    index: int
    kind: Literal["tool", "final", "stopped"]
    tool: str = ""
    label: str = ""
    ok: bool = True
    note: str = ""  # short outcome, e.g. "3 weak answers" or the validation errors
    ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class RunResult:
    status: Literal["completed", "stopped"]
    final_text: str = ""
    terminal_output: dict[str, Any] | None = None
    stop_reason: str = ""
    steps: list[Step] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class Budget:
    max_steps: int = 8
    max_calls_per_tool: int = 3
    max_tokens: int = 60_000
    deadline_s: float = 180.0
    tool_timeout_s: float = 15.0


def json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic JSON schema with $refs inlined (function-calling schemas are simplest flat)."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node: Any, in_properties: bool = False) -> Any:
        if isinstance(node, dict):
            if "$ref" in node and not in_properties:
                return resolve(defs[node["$ref"].rsplit("/", 1)[-1]])
            # Drop schema "title" labels, but never a field that is itself called "title"
            # (keys inside "properties" are field names, not schema keywords).
            return {
                k: resolve(v, in_properties=(k == "properties" and not in_properties))
                for k, v in node.items()
                if in_properties or k != "title"
            }
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return resolve(schema)  # type: ignore[no-any-return]


def _short(result: dict[str, Any]) -> str:
    if "error" in result:
        return str(result["error"])[:200]
    if "errors" in result:
        return "; ".join(map(str, result["errors"]))[:300]
    return str(result.get("summary", ""))[:200]


async def run_agent(
    llm: LLMProvider,
    system: str,
    history: list[AgentEntry],
    tools: list[Tool],
    *,
    budget: Budget = Budget(),
    on_step: Callable[[Step], Awaitable[None]] | None = None,
) -> RunResult:
    registry = {t.name: t for t in tools}
    specs = [t.spec() for t in tools]
    result = RunResult(status="stopped")
    seen: dict[str, dict[str, Any]] = {}
    calls_per_tool: dict[str, int] = {}
    started = time.monotonic()

    async def record(step: Step) -> None:
        result.steps.append(step)
        if on_step is not None:
            await on_step(step)

    with track_usage() as usage:
        try:
            for _ in range(budget.max_steps):
                if time.monotonic() - started > budget.deadline_s:
                    result.stop_reason = "time budget used up"
                    break
                if usage.total > budget.max_tokens:
                    result.stop_reason = "token budget used up"
                    break
                turn: AgentTurn = await llm.agent_step(system, history, specs)
                history.append(turn)
                if not turn.calls:
                    result.status, result.final_text = "completed", turn.text
                    await record(Step(len(result.steps), "final", note=turn.text[:200]))
                    return result

                observations: list[tuple[ToolCall, dict[str, Any]]] = []
                for call in turn.calls:
                    t0 = time.perf_counter()
                    tool = registry.get(call.name)
                    key = f"{call.name}:{json.dumps(call.args, sort_keys=True, default=str)}"
                    if tool is None:
                        out: dict[str, Any] = {"error": f"Unknown tool '{call.name}'."}
                    elif key in seen and not tool.terminal:
                        out = {
                            "error": "You already called this with the same arguments. "
                            "Use that earlier result."
                        }
                    elif calls_per_tool.get(call.name, 0) >= budget.max_calls_per_tool:
                        out = {"error": f"'{call.name}' has been called too many times."}
                    else:
                        calls_per_tool[call.name] = calls_per_tool.get(call.name, 0) + 1
                        out = await _invoke(tool, call, budget.tool_timeout_s)
                        seen[key] = out
                    observations.append((call, out))
                    ok = "error" not in out and out.get("accepted", True) is not False
                    await record(
                        Step(
                            len(result.steps),
                            "tool",
                            tool=call.name,
                            label=tool.label if tool else call.name,
                            ok=ok,
                            note=_short(out),
                            ms=round((time.perf_counter() - t0) * 1000),
                        )
                    )
                    if tool is not None and tool.terminal and out.get("accepted"):
                        result.status, result.terminal_output = "completed", out
                        history.append(ToolResults(tuple(observations)))
                        return result
                history.append(ToolResults(tuple(observations)))
            else:
                result.stop_reason = f"step limit ({budget.max_steps}) reached"
            await record(Step(len(result.steps), "stopped", ok=False, note=result.stop_reason))
            return result
        finally:
            result.input_tokens, result.output_tokens = usage.input_tokens, usage.output_tokens


async def _invoke(tool: Tool, call: ToolCall, timeout_s: float) -> dict[str, Any]:
    try:
        args = tool.args.model_validate(call.args)
    except ValidationError as exc:
        # Self-correction: tell the model exactly which fields were wrong.
        problems = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:8]]
        return {"error": "Invalid arguments. " + "; ".join(problems)}
    try:
        async with asyncio.timeout(timeout_s):
            return await tool.handler(args)
    except ToolError as exc:
        return {"error": str(exc)}
    except TimeoutError:
        return {"error": f"'{tool.name}' timed out."}
    except Exception:  # noqa: BLE001 - a broken tool must not crash the agent
        return {"error": f"'{tool.name}' failed unexpectedly."}
