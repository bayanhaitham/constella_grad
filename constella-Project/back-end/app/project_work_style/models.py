"""Data models for the project work-style assessment engine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List


ASSESSMENT_VERSION = "v1"

DIMENSIONS: tuple[str, ...] = (
    "collaboration",
    "meeting_comfort",
    "async_preference",
    "structure_preference",
    "ownership",
    "deep_focus",
    "ambiguity_tolerance",
    "feedback_receptiveness",
    "conflict_handling",
    "autonomy_preference",
    "pace_preference",
)


@dataclass(frozen=True)
class AssessmentQuestion:
    id: str
    dimension: str
    text: str
    reverse_scored: bool = False


@dataclass(frozen=True)
class WorkStyleTypeProfile:
    code: str
    name: str
    summary: str
    ideal_contributor_traits: List[str]
    risk_factors: List[str]
    recommended_management_style: List[str]
    best_fit_employee_patterns: List[str]


ScoreMap = Dict[str, int]
ScoreLabelMap = Dict[str, str]
ResponseMap = Dict[str, int]
