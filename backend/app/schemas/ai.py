"""Structured LLM outputs. These double as the JSON schemas sent to the model.

Fields use empty defaults ("" / []) instead of Optional so the JSON schemas stay simple
and portable across providers' structured-output implementations.
"""

from typing import Literal

from pydantic import BaseModel, Field

# --- Candidate profile (from the resume) --------------------------------------------------


class Education(BaseModel):
    institution: str
    degree: str = ""
    field_of_study: str = ""
    start: str = ""
    end: str = ""
    grade: str = ""


class Project(BaseModel):
    name: str
    description: str = ""
    tech_stack: list[str] = Field(default_factory=list)
    role: str = ""
    claimed_impact: list[str] = Field(
        default_factory=list, description="Claims as written on the resume, e.g. '500+ users'"
    )


class Experience(BaseModel):
    organization: str
    role: str = ""
    start: str = ""
    end: str = ""
    highlights: list[str] = Field(default_factory=list)


class CandidateProfile(BaseModel):
    name: str = ""
    summary: str = ""
    education: list[Education] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)


# --- Interview plan --------------------------------------------------------------------------

InterviewType = Literal["project_deep_dive", "behavioural", "cs_fundamentals", "mixed"]
Difficulty = Literal["easy", "medium", "hard"]
Persona = Literal["friendly", "strict", "hr"]
TopicKind = Literal["project", "experience", "behavioural", "fundamentals"]


class PlanTopic(BaseModel):
    title: str = Field(description="Short label, e.g. 'Project: SketchGuess - real-time design'")
    kind: TopicKind
    resume_ref: str = Field(
        default="",
        description="Exact name of the project or organization from the profile this topic is "
        "about. Required for 'project' and 'experience'; empty for other kinds.",
    )
    opening_question: str
    probe_targets: list[str] = Field(
        description="2-4 things a strong answer must cover, e.g. 'problem solved', 'users', "
        "'key design choice and why', 'trade-off', 'failure and fix', 'measurable result'"
    )
    time_allocation_s: int = Field(ge=30)


class InterviewPlan(BaseModel):
    topics: list[PlanTopic]


class CustomTopicDraft(BaseModel):
    """A candidate-requested fundamentals topic turned into a question (D38)."""

    in_scope: bool = Field(
        description="True only if the text names a computer science or software engineering "
        "concept, technology or practice that can be asked about in a technical interview"
    )
    title: str = Field(description="Short topic label, e.g. 'Java collections'")
    opening_question: str = Field(description="One short spoken interview question")
    probe_targets: list[str] = Field(
        description="2-4 key concepts a strong answer must explain, each a short phrase"
    )


# --- Per-answer assessment -----------------------------------------------------------------

Classification = Literal[
    "complete", "vague", "partially_correct", "incorrect", "off_topic", "non_answer"
]


class AnswerAssessment(BaseModel):
    classification: Classification
    covered_probe_targets: list[str] = Field(default_factory=list)
    missing_probe_targets: list[str] = Field(default_factory=list)
    claims_to_verify: list[str] = Field(
        default_factory=list,
        description="Specific claims worth challenging, e.g. 'handles 10k users'",
    )
    evidence_quotes: list[str] = Field(
        default_factory=list,
        description="EXACT substrings copied from the candidate's answer that justify the "
        "classification",
    )
    confidence: float = Field(ge=0, le=1)
