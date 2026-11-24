"""Feedback report: LLM output schemas and the stored/served report shape."""

from pydantic import BaseModel, Field

from app.eval.delivery import DeliveryMetrics

# --- LLM structured outputs ------------------------------------------------------------------


class DimensionJudgement(BaseModel):
    score: int = Field(ge=1, le=5)
    evidence_quotes: list[str] = Field(
        description="1-3 EXACT substrings copied from the CANDIDATE's answers that justify the "
        "score. For a low score, quote the part where the missing element should have been."
    )
    justification: str = Field(description="One sentence referring to the rubric anchor.")


class TopicJudgement(BaseModel):
    clarity: DimensionJudgement
    depth: DimensionJudgement
    ownership: DimensionJudgement
    impact: DimensionJudgement
    structure: DimensionJudgement


class SayItBetterDraft(BaseModel):
    missing: list[str] = Field(description="What the original answer lacked, short phrases")
    improved_answer: str = Field(
        description="A stronger spoken answer using ONLY facts from the sources. Unknown "
        "specifics must be written as [bracketed placeholders]."
    )


class ModelAnswerDraft(BaseModel):
    topic_index: int = Field(description="The topic_index of the question being answered")
    model_answer: str = Field(
        description="What a strong candidate would say out loud in 45-60 seconds: a one-line "
        "definition, how it works, then an example or trade-off. Covers every key point. Plain "
        "spoken sentences, no lists or markdown."
    )


class ModelAnswersDraft(BaseModel):
    answers: list[ModelAnswerDraft]


# --- Stored report ---------------------------------------------------------------------------


class ScoredDimension(BaseModel):
    score: int | None  # None = the judge could not support a score with real evidence
    evidence: list[str]
    justification: str
    applicable: bool = True  # False: the dimension doesn't apply to this kind of topic


class TopicReport(BaseModel):
    topic_index: int
    title: str
    kind: str
    scores: dict[str, ScoredDimension]


class ReportScores(BaseModel):
    rubric_version: int
    topics: list[TopicReport]
    overall: dict[str, float | None]
    overall_score: float | None


class SayItBetterItem(BaseModel):
    turn_idx: int
    question: str
    original: str
    missing: list[str]
    improved_answer: str | None  # None when the rewrite failed the unsupported-claim check
    unsupported_claims: list[str]


class KeyPoint(BaseModel):
    point: str
    covered: bool  # the candidate's answers covered it (from the live assessments)


class ModelAnswer(BaseModel):
    """A CS fundamentals question with the concepts a strong answer covers and a model answer."""

    topic_index: int
    title: str
    question: str
    key_points: list[KeyPoint]
    model_answer: str | None  # None if it couldn't be generated; the key points still show


class ReportOut(BaseModel):
    id: str
    session_id: str
    status: str
    error: str | None
    scores: ReportScores | None
    metrics: DeliveryMetrics | None
    say_it_better: list[SayItBetterItem] | None
    model_answers: list[ModelAnswer] | None = None
    shared: bool
    useful: bool | None = None
