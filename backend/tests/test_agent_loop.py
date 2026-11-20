"""The agent loop's rules, each checked with a scripted model (D40)."""

from typing import Any

import pytest
from pydantic import BaseModel, Field

from app.agent.loop import Budget, Tool, ToolError, json_schema, run_agent
from app.agent.prep.tools import rank
from app.providers.base import (
    AgentEntry,
    AgentTurn,
    ToolCall,
    ToolResults,
    ToolSpec,
    UserTurn,
    record_usage,
)


class Scripted:
    """Replays a fixed list of model turns and keeps what it was shown."""

    name = "scripted"

    def __init__(self, turns: list[AgentTurn], tokens_per_turn: int = 10) -> None:
        self.turns = list(turns)
        self.seen: list[list[AgentEntry]] = []
        self.tokens = tokens_per_turn

    async def agent_step(
        self,
        system: str,
        history: list[AgentEntry],
        tools: list[ToolSpec],
        *,
        temperature: float = 0.3,
    ) -> AgentTurn:
        self.seen.append(list(history))
        record_usage(self.tokens, self.tokens)
        return self.turns.pop(0)


def call(name: str, **args: Any) -> AgentTurn:
    return AgentTurn("", (ToolCall(f"c-{name}", name, args),))


class AddArgs(BaseModel):
    a: int
    b: int = Field(ge=0)


class Done(BaseModel):
    answer: int


def last_observation(llm: Scripted) -> dict[str, Any]:
    entry = llm.seen[-1][-1]
    assert isinstance(entry, ToolResults)
    return entry.results[-1][1]


async def add(a: AddArgs) -> dict[str, Any]:
    return {"sum": a.a + a.b}


async def boom(_: AddArgs) -> dict[str, Any]:
    raise RuntimeError("database exploded")


async def refuse(_: AddArgs) -> dict[str, Any]:
    raise ToolError("no such report")


async def finish(d: Done) -> dict[str, Any]:
    return {"accepted": d.answer == 5, "errors": [] if d.answer == 5 else ["answer must be 5"]}


TOOLS = [
    Tool("add", "Add two numbers", AddArgs, add, "Adding"),
    Tool("boom", "Always crashes", AddArgs, boom, "Crashing"),
    Tool("refuse", "Expected failure", AddArgs, refuse, "Refusing"),
    Tool("finish", "Submit the answer", Done, finish, "Submitting", terminal=True),
]


async def test_tool_call_then_final_answer() -> None:
    llm = Scripted([call("add", a=2, b=3), AgentTurn("The sum is 5.")])
    r = await run_agent(llm, "sys", [UserTurn("2+3?")], TOOLS)
    assert r.status == "completed" and r.final_text == "The sum is 5."
    assert [s.tool for s in r.steps if s.kind == "tool"] == ["add"]
    assert last_observation(llm) == {"sum": 5}
    assert r.input_tokens == 20 and r.output_tokens == 20


async def test_invalid_arguments_are_explained_so_the_model_can_correct_itself() -> None:
    llm = Scripted([call("add", a="two", b=-1), call("add", a=2, b=3), AgentTurn("5")])
    r = await run_agent(llm, "sys", [UserTurn("x")], TOOLS)
    first_obs = llm.seen[1][-1]
    assert isinstance(first_obs, ToolResults)
    err = first_obs.results[0][1]["error"]
    assert "a:" in err and "b:" in err  # which fields were wrong
    assert [s.ok for s in r.steps if s.kind == "tool"] == [False, True]
    assert r.status == "completed"


async def test_errors_and_crashes_become_observations_not_exceptions() -> None:
    llm = Scripted(
        [call("refuse", a=1, b=1), call("boom", a=1, b=1), call("nope"), AgentTurn("done")]
    )
    r = await run_agent(llm, "sys", [UserTurn("x")], TOOLS)
    notes = [s.note for s in r.steps if s.kind == "tool"]
    assert notes[0] == "no such report"
    assert "failed unexpectedly" in notes[1] and "exploded" not in notes[1]  # internals not leaked
    assert "Unknown tool" in notes[2]
    assert r.status == "completed"


async def test_repeated_identical_call_is_not_run_again() -> None:
    llm = Scripted([call("add", a=1, b=1), call("add", a=1, b=1), AgentTurn("2")])
    r = await run_agent(llm, "sys", [UserTurn("x")], TOOLS)
    assert "already called" in last_observation(llm)["error"]
    assert r.status == "completed"


async def test_terminal_tool_ends_the_run_only_when_it_accepts() -> None:
    llm = Scripted([call("finish", answer=4), call("finish", answer=5), AgentTurn("never reached")])
    r = await run_agent(llm, "sys", [UserTurn("x")], TOOLS)
    assert r.status == "completed" and r.terminal_output == {"accepted": True, "errors": []}
    assert [s.ok for s in r.steps] == [False, True] and len(llm.turns) == 1


async def test_step_limit_and_token_budget_stop_a_runaway_agent() -> None:
    looping = Scripted([call("add", a=i, b=0) for i in range(10)])
    r = await run_agent(
        looping, "sys", [UserTurn("x")], TOOLS, budget=Budget(max_steps=3, max_calls_per_tool=10)
    )
    assert r.status == "stopped" and "step limit" in r.stop_reason and r.steps[-1].kind == "stopped"

    hungry = Scripted([call("add", a=i, b=0) for i in range(10)], tokens_per_turn=600)
    r = await run_agent(
        hungry, "sys", [UserTurn("x")], TOOLS, budget=Budget(max_tokens=1000, max_calls_per_tool=10)
    )
    assert r.status == "stopped" and "token budget" in r.stop_reason


async def test_per_tool_call_cap() -> None:
    llm = Scripted([call("add", a=i, b=0) for i in range(4)] + [AgentTurn("ok")])
    await run_agent(llm, "sys", [UserTurn("x")], TOOLS, budget=Budget(max_calls_per_tool=3))
    assert "too many times" in last_observation(llm)["error"]


def test_schema_is_flat_for_function_calling() -> None:
    class Inner(BaseModel):
        x: int

    class Outer(BaseModel):
        items: list[Inner]

    schema = json_schema(Outer)
    assert "$defs" not in schema and "$ref" not in str(schema)
    assert schema["properties"]["items"]["items"]["properties"]["x"]["type"] == "integer"


@pytest.mark.parametrize(
    ("query", "best"),
    [("deadlock prevention", 1), ("tcp handshake", 2), ("", 0)],
)
def test_lexical_retrieval_ranks_the_matching_note_first(query: str, best: int) -> None:
    docs = [
        "Prefers short evening sessions",
        "Struggles with deadlock and semaphores",
        "TCP handshake mixed up",
    ]
    assert rank(query, docs)[0] == best


def test_schema_keeps_a_field_named_title() -> None:
    """Regression: stripping schema "title" labels also deleted a real field called "title",
    and Gemini rejected the tool ("requires unspecified property 'title'")."""
    from app.agent.prep.schemas import PlanProposal

    task = json_schema(PlanProposal)["properties"]["days"]["items"]["properties"]["tasks"]["items"]
    assert "title" in task["properties"] and "title" in task["required"]
    assert all(set(task["required"]) <= set(task["properties"]) for task in [task])
    assert "title" not in task  # the schema's own label is still removed
