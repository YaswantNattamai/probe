"""Prep plan shapes: the goal, what the coach agent proposes, and what is stored (D40)."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.engine.cs_bank import Subject
from app.schemas.ai import Difficulty, InterviewType

Focus = Literal["projects", "cs", "dsa", "behavioural"]
TaskKind = Literal["interview", "practice", "room", "review"]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


class Goal(BaseModel):
    title: str
    company: str | None = None
    role: str | None = None
    interview_date: date
    focus: list[Focus]
    minutes_per_day: int
    today: date


# --- what the agent proposes (the propose_plan tool's arguments) -------------------------------


class TaskProposal(BaseModel):
    kind: TaskKind = Field(
        description="interview = a mock interview in Probe; practice = re-answer one weak answer "
        "from a past report; room = a coding problem to solve in a practice room (with a friend "
        "or alone); review = re-read a past report"
    )
    title: str = Field(max_length=80, description="Short task name shown to the candidate")
    why: str = Field(
        max_length=200,
        description="One sentence citing the evidence: a score, a missing point, or the goal",
    )
    minutes: int = Field(ge=5, le=60)
    interview_type: InterviewType | None = Field(
        default=None, description="Required for kind=interview"
    )
    difficulty: Difficulty | None = None
    topics: list[str] = Field(
        default_factory=list,
        description="CS fundamentals topic titles, exactly as returned by search_question_bank",
    )
    subjects: list[Subject] = Field(default_factory=list)
    voice: bool = Field(default=True, description="Spoken (true) or typed (false) interview")
    report_id: str | None = Field(default=None, description="For practice/review tasks")
    turn_idx: int | None = Field(default=None, description="For practice tasks")
    room_problem: str | None = Field(
        default=None, max_length=1500, description="For room tasks: the problem statement"
    )


class DayProposal(BaseModel):
    date: date
    focus: str = Field(max_length=60, description="Theme of the day, e.g. 'DBMS + project depth'")
    tasks: list[TaskProposal] = Field(min_length=1, max_length=3)


class PlanProposal(BaseModel):
    summary: str = Field(
        max_length=600, description="2-3 sentences: the strategy and the main weaknesses targeted"
    )
    days: list[DayProposal] = Field(min_length=1, max_length=21)
    changes: list[ShortText] = Field(
        default_factory=list,
        max_length=6,
        description="For updates only: what changed since the last plan and why",
    )
