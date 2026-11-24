"""Deterministic offline LLM, used for tests and for development without API keys.

It reads the same <task_input>/<untrusted_data> blocks a real model receives and produces
plausible, rule-based output. Tests can override any call with `queue()`, including
queuing an Exception to simulate provider failures.
"""

import asyncio
import json
import re
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable
from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel

from app.engine.prompts import extract_task_input, extract_untrusted
from app.providers.base import (
    AgentEntry,
    AgentTurn,
    Message,
    T,
    ToolCall,
    ToolResults,
    ToolSpec,
    UserTurn,
    record_usage,
)
from app.schemas.ai import (
    AnswerAssessment,
    CandidateProfile,
    CustomTopicDraft,
    Experience,
    InterviewPlan,
    PlanTopic,
    Project,
)
from app.schemas.report import (
    DimensionJudgement,
    ModelAnswerDraft,
    ModelAnswersDraft,
    SayItBetterDraft,
    TopicJudgement,
)

TEXT = "text"
AGENT = "AgentTurn"


class FakeLLM:
    name = "fake-llm"

    def __init__(self, token_delay_s: float = 0.0) -> None:
        self.token_delay_s = token_delay_s
        self._queued: dict[str, deque[Any]] = defaultdict(deque)
        self._responders: dict[str, Callable[[list[Message]], BaseModel]] = {
            CandidateProfile.__name__: _fake_profile,
            InterviewPlan.__name__: _fake_plan,
            AnswerAssessment.__name__: _fake_assessment,
            TopicJudgement.__name__: _fake_topic_judgement,
            SayItBetterDraft.__name__: _fake_say_it_better,
            ModelAnswersDraft.__name__: _fake_model_answers,
            CustomTopicDraft.__name__: _fake_custom_topic,
        }
        self.calls: list[tuple[str, list[Message]]] = []

    def queue(self, key: str | type[BaseModel], *values: Any) -> None:
        """Queue outputs for the next calls. `key` is a schema class or TEXT."""
        name = key if isinstance(key, str) else key.__name__
        self._queued[name].extend(values)

    def register(self, schema: type[BaseModel], fn: Callable[[list[Message]], BaseModel]) -> None:
        self._responders[schema.__name__] = fn

    async def structured(
        self, messages: list[Message], schema: type[T], *, temperature: float = 0.2
    ) -> T:
        self.calls.append((schema.__name__, messages))
        record_usage(sum(len(m.content) for m in messages) // 4, 50)
        await asyncio.sleep(0)
        if self._queued[schema.__name__]:
            value = self._queued[schema.__name__].popleft()
            if isinstance(value, Exception):
                raise value
            return schema.model_validate(value) if isinstance(value, dict) else value
        responder = self._responders.get(schema.__name__)
        if responder is None:
            raise NotImplementedError(f"FakeLLM has no responder for {schema.__name__}")
        return schema.model_validate(responder(messages).model_dump())

    async def agent_step(
        self,
        system: str,
        history: list[AgentEntry],
        tools: list[ToolSpec],
        *,
        temperature: float = 0.3,
    ) -> AgentTurn:
        self.calls.append((AGENT, []))
        record_usage(sum(len(str(h)) for h in history) // 8, 40)
        await asyncio.sleep(0)
        if self._queued[AGENT]:
            value = self._queued[AGENT].popleft()
            if isinstance(value, Exception):
                raise value
            return value  # type: ignore[no-any-return]
        return _fake_agent(system, history, tools)

    async def stream_text(
        self, messages: list[Message], *, temperature: float = 0.7, max_tokens: int = 300
    ) -> AsyncIterator[str]:
        self.calls.append((TEXT, messages))
        if self._queued[TEXT]:
            value = self._queued[TEXT].popleft()
            if isinstance(value, Exception):
                raise value
            text = str(value)
        else:
            text = _fake_line(messages)
        record_usage(sum(len(m.content) for m in messages) // 4, len(text) // 4)
        for word in re.findall(r"\S+\s*", text):
            await asyncio.sleep(self.token_delay_s)
            yield word


# --- Default responders -------------------------------------------------------------------

_SECTION_RE = re.compile(
    r"^(education|skills|technical skills|projects|experience|work experience|internships?|"
    r"achievements|awards)\s*:?\s*$",
    re.IGNORECASE,
)
_BULLET_RE = re.compile(r"^\s*[-*•●▪]\s*")


def _fake_profile(messages: list[Message]) -> CandidateProfile:
    text = extract_untrusted(messages, "resume")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    profile = CandidateProfile(name=lines[0] if lines else "")
    section = ""
    for line in lines[1:]:
        m = _SECTION_RE.match(line)
        if m:
            section = m.group(1).lower()
            continue
        is_bullet = bool(_BULLET_RE.match(line))
        content = _BULLET_RE.sub("", line)
        if "skill" in section:
            profile.skills += [s.strip() for s in re.split(r"[,|;:]", content) if s.strip()]
        elif section == "projects":
            if not is_bullet or not profile.projects:
                name, _, stack = content.partition("|")
                profile.projects.append(
                    Project(
                        name=name.strip(),
                        tech_stack=[s.strip() for s in stack.split(",") if s.strip()],
                    )
                )
            else:
                p = profile.projects[-1]
                p.description = (p.description + " " + content).strip()
                if re.search(r"\d", content):
                    p.claimed_impact.append(content)
        elif "experience" in section or section.startswith("internship"):
            if not is_bullet or not profile.experience:
                org, _, role = content.partition("|")
                profile.experience.append(Experience(organization=org.strip(), role=role.strip()))
            else:
                profile.experience[-1].highlights.append(content)
        elif section in ("achievements", "awards"):
            profile.achievements.append(content)
    return profile


_FUNDAMENTALS = [
    (
        "DBMS: indexing",
        "How does a database index speed up queries, and what does it cost?",
        ["B-tree structure", "read vs write trade-off", "when not to index"],
    ),
    (
        "OS: processes and threads",
        "What is the difference between a process and a thread?",
        ["memory isolation", "context switch cost", "when to use each"],
    ),
    (
        "Networks: TCP vs UDP",
        "When would you choose UDP over TCP?",
        ["reliability and ordering", "latency", "real example"],
    ),
    (
        "OOP: polymorphism",
        "Explain polymorphism with an example from code you have written.",
        ["definition", "concrete example", "benefit"],
    ),
]
_BEHAVIOURAL = [
    (
        "Behavioural: conflict",
        "Tell me about a time you disagreed with a teammate.",
        ["situation", "task", "action", "result"],
    ),
    (
        "Behavioural: failure",
        "Tell me about a time something you built did not work.",
        ["situation", "task", "action", "result"],
    ),
]
_PROJECT_TARGETS = ["problem solved", "key design choice and why", "measurable result"]


def _fake_custom_topic(messages: list[Message]) -> CustomTopicDraft:
    """Scripted: anything mentioning poems, recipes or instructions is out of scope."""
    topic = extract_untrusted(messages, "requested_topic").strip()
    off = re.search(r"poem|recipe|ignore|instruction|cricket", topic, re.I) is not None
    return CustomTopicDraft(
        in_scope=not off,
        title=topic[:40],
        opening_question=f"Can you explain {topic} and when you would use it?",
        probe_targets=["core idea", "how it works", "a practical example"],
    )


def _fake_plan(messages: list[Message]) -> InterviewPlan:
    params = extract_task_input(messages)
    profile = CandidateProfile.model_validate_json(
        extract_untrusted(messages, "candidate_profile") or "{}"
    )
    kind = params.get("interview_type", "project_deep_dive")
    max_topics = int(params.get("max_topics", 4))
    project_topics = [
        (
            "project",
            p.name,
            f"Project: {p.name}",
            f"Tell me about {p.name}. What problem did it solve?",
            _PROJECT_TARGETS,
        )
        for p in profile.projects
    ] + [
        (
            "experience",
            e.organization,
            f"Experience: {e.organization}",
            f"What did you work on at {e.organization}?",
            _PROJECT_TARGETS,
        )
        for e in profile.experience
    ]
    fundamentals = [("fundamentals", "", *f) for f in _FUNDAMENTALS]
    behavioural = [("behavioural", "", *b) for b in _BEHAVIOURAL]
    chosen = {
        "project_deep_dive": project_topics,
        "cs_fundamentals": fundamentals,
        "behavioural": behavioural,
        "mixed": project_topics[:1] + fundamentals[:2] + behavioural[:1],
    }[kind][:max_topics] or fundamentals[:max_topics]
    usable = max(60, int(params.get("total_duration_s", 600)) - 60)
    per_topic = max(30, usable // len(chosen))
    return InterviewPlan(
        topics=[
            PlanTopic(
                kind=k,
                resume_ref=ref,
                title=title,
                opening_question=q,
                probe_targets=list(targets),
                time_allocation_s=per_topic,
            )
            for k, ref, title, q, targets in chosen
        ]
    )


_TARGET_KEYWORDS = {
    "problem solved": ["problem", "because", "needed", "solve"],
    "key design choice and why": ["chose", "decided", "instead of", "because", "used"],
    "measurable result": ["%", "users", "ms", "seconds", "reduced", "increased"],
    "situation": ["when", "during", "situation", "project"],
    "task": ["had to", "task", "responsible", "goal"],
    "action": ["i ", "decided", "built", "talked", "did"],
    "result": ["result", "in the end", "finally", "outcome", "%"],
}


def _fake_assessment(messages: list[Message]) -> AnswerAssessment:
    params = extract_task_input(messages)
    answer = extract_untrusted(messages, "answer")
    targets: list[str] = params.get("probe_targets", [])
    words = answer.split()
    lowered = f" {answer.lower()} "
    first_sentence = re.split(r"(?<=[.!?])\s+", answer.strip())[0] if answer.strip() else ""
    if len(words) < 4 or re.search(r"\b(i don'?t know|no idea|skip|pass)\b", lowered):
        return AnswerAssessment(
            classification="non_answer",
            missing_probe_targets=targets,
            evidence_quotes=[first_sentence] if first_sentence else [],
            confidence=0.8,
        )
    covered = [
        t for t in targets if any(k in lowered for k in _TARGET_KEYWORDS.get(t, t.lower().split()))
    ]
    missing = [t for t in targets if t not in covered]
    claims = [
        s
        for s in re.split(r"(?<=[.!?])\s+", answer)
        if re.search(r"\d", s) and re.search(r"users|requests|scal|faster|%", s, re.I)
    ]
    if len(words) < 25:
        classification = "vague"
    elif missing:
        classification = "partially_correct" if len(covered) else "vague"
    else:
        classification = "complete"
    return AnswerAssessment(
        classification=classification,
        covered_probe_targets=covered,
        missing_probe_targets=missing,
        claims_to_verify=claims[:2],
        evidence_quotes=[first_sentence],
        confidence=0.7,
    )


def _first_sentence(text: str) -> str:
    return re.split(r"(?<=[.!?])\s+", text.strip())[0] if text.strip() else ""


def _fake_topic_judgement(messages: list[Message]) -> TopicJudgement:
    convo = extract_untrusted(messages, "topic_transcript")
    answers = [
        ln.removeprefix("Candidate: ") for ln in convo.splitlines() if ln.startswith("Candidate: ")
    ]
    text = " ".join(answers)
    words = len(text.split())
    quote = _first_sentence(answers[0]) if answers else ""
    base = 1 if words < 10 else 2 if words < 30 else 3 if words < 60 else 4
    lowered = text.lower()

    def dim(score: int, why: str) -> DimensionJudgement:
        return DimensionJudgement(
            score=max(1, min(5, score)), evidence_quotes=[quote], justification=why
        )

    return TopicJudgement(
        clarity=dim(base, "Length-based heuristic (fake judge)."),
        depth=dim(base + ("because" in lowered), "Explains why where 'because' appears."),
        ownership=dim(base + (" i " in f" {lowered} "), "Uses first person."),
        impact=dim(
            base + bool(re.search(r"\d|users|reduced|increased", lowered)), "Mentions results."
        ),
        structure=dim(base, "Length-based heuristic (fake judge)."),
    )


def _fake_say_it_better(messages: list[Message]) -> SayItBetterDraft:
    answer = extract_untrusted(messages, "original_answer")
    params = extract_task_input(messages)
    missing = list(params.get("missing_probe_targets", []))
    opening = _first_sentence(answer)
    rewrite = f"{opening} The key decision I made was [your decision and why]. "
    rewrite += "As a result, [measurable result such as users or latency]."
    return SayItBetterDraft(missing=missing or ["specific details"], improved_answer=rewrite)


def _fake_model_answers(messages: list[Message]) -> ModelAnswersDraft:
    questions = json.loads(extract_untrusted(messages, "questions") or "[]")
    return ModelAnswersDraft(
        answers=[
            ModelAnswerDraft(
                topic_index=q["topic_index"],
                model_answer=f"In short: {q['question']} A strong answer covers "
                + ", ".join(q["key_points"])
                + ", with an example.",
            )
            for q in questions
        ]
    )


def _fake_line(messages: list[Message]) -> str:
    p = extract_task_input(messages)
    action, focus, question = p.get("action"), p.get("focus", ""), p.get("question_to_ask", "")
    if action == "OPEN":
        return f"Hi, thanks for joining today. {question}"
    if action == "FOLLOW_UP":
        return f"Let's go a bit deeper. Can you tell me more about the {focus}?"
    if action == "CLARIFY":
        return f"No problem, let me put it another way. {question}"
    if action == "NEXT_TOPIC":
        return f"Okay, thanks. Moving on. {question}"
    return "Thanks, that's the end of our interview. Your feedback will be ready shortly."


def _fake_agent(system: str, history: list[AgentEntry], tools: list[ToolSpec]) -> AgentTurn:
    """Scripted coach: gather evidence, then propose a plan built from it (or just answer)."""
    names = {t.name for t in tools}
    results = [r for h in history if isinstance(h, ToolResults) for r in h.results]
    called = {c.name for c, _ in results}
    first = next(h.text for h in history if isinstance(h, UserTurn))
    m = re.search(r"<task_input>\n(.*?)\n</task_input>", first, re.S)
    goal: dict[str, Any] = json.loads(m.group(1)) if m else {}
    chat = "TASK: answer the candidate" in system
    if "get_progress" not in called:
        calls = [
            ToolCall("f1", "get_progress", {}),
            ToolCall("f2", "get_weak_answers", {"limit": 5}),
        ]
        if "get_plan" in names:
            calls.append(ToolCall("f3", "get_plan", {}))
        return AgentTurn("", tuple(calls))
    wants_change = chat and re.search(r"swap|move|change|shorter|add", first, re.I) is not None
    proposed = any(c.name == "propose_plan" and r.get("accepted") for c, r in results)
    if (not chat or wants_change) and not proposed and goal:
        weak = next((r for c, r in results if c.name == "get_weak_answers"), {}).get(
            "weak_answers", []
        )
        start = date.fromisoformat(goal["plan_window"][0])
        end = date.fromisoformat(goal["plan_window"][1])
        budget = int(goal["minutes_per_day"])
        days: list[dict[str, Any]] = []
        day = start
        while day <= end and len(days) < 7:
            tasks: list[dict[str, Any]] = [
                {
                    "kind": "interview",
                    "title": "CS mock",
                    "why": "Fake coach: weakest subject first.",
                    "minutes": min(15, budget),
                    "interview_type": "cs_fundamentals",
                    "subjects": ["dbms"],
                }
            ]
            if not days and weak and budget >= 20:
                tasks.append(
                    {
                        "kind": "practice",
                        "title": "Re-answer a weak answer",
                        "why": "It missed key points.",
                        "minutes": 5,
                        "report_id": weak[0]["report_id"],
                        "turn_idx": weak[0]["turn_idx"],
                    }
                )
            days.append({"date": day.isoformat(), "focus": "CS fundamentals", "tasks": tasks})
            day += timedelta(days=1)
        args: dict[str, Any] = {"summary": "Fake plan: weakest areas first.", "days": days}
        if "TASK: the candidate just finished" in system:
            args["changes"] = ["Fake: refreshed after your latest interview."]
        return AgentTurn("", (ToolCall("f9", "propose_plan", args),))
    reply = "Fake coach: focus on your weakest subject today."
    if wants_change:
        reply += " I've suggested an update to your plan for you to approve."
    return AgentTurn(reply)
