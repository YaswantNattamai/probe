"""Loads and validates the scoring rubric (rubric.yaml)."""

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, field_validator

DIMENSIONS = ("clarity", "depth", "ownership", "impact", "structure")

# "What did YOU decide" and "what was the measurable result" don't apply to explaining a
# concept such as TCP vs UDP. Those dimensions are reported as not applicable, not scored (D35).
_NOT_APPLICABLE = {"fundamentals": frozenset({"ownership", "impact"})}


def applies(dimension: str, topic_kind: str) -> bool:
    return dimension not in _NOT_APPLICABLE.get(topic_kind, frozenset())


class Dimension(BaseModel):
    question: str
    anchors: dict[int, str]

    @field_validator("anchors")
    @classmethod
    def _five_levels(cls, v: dict[int, str]) -> dict[int, str]:
        if sorted(v) != [1, 2, 3, 4, 5] or not all(s.strip() for s in v.values()):
            raise ValueError("each dimension needs non-empty anchors for 1..5")
        return v


class Rubric(BaseModel):
    version: int
    dimensions: dict[str, Dimension]

    @field_validator("dimensions")
    @classmethod
    def _all_dimensions(cls, v: dict[str, Dimension]) -> dict[str, Dimension]:
        if tuple(v) != DIMENSIONS:
            raise ValueError(f"rubric must define exactly {DIMENSIONS} in that order")
        return v

    def as_prompt(self) -> str:
        parts = []
        for name, d in self.dimensions.items():
            anchors = "\n".join(f"  {score}: {text}" for score, text in sorted(d.anchors.items()))
            parts.append(f"{name.upper()} ({d.question})\n{anchors}")
        return "\n\n".join(parts)


RUBRIC_PATH = Path(__file__).with_name("rubric.yaml")


@lru_cache
def load_rubric(path: Path = RUBRIC_PATH) -> Rubric:
    return Rubric.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
