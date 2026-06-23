"""Report generation for project work-style assessments."""

from __future__ import annotations

from typing import Any, Dict

from .models import ASSESSMENT_VERSION, AssessmentQuestion, ResponseMap
from .scoring import label_scores, score_responses
from .type_generation import generate_type_profile


ASSESSMENT_NOTE = (
    "This profile describes project work-style demands, not employee performance. "
    "It is an MBTI-style project profile, not a psychological assessment."
)


def generate_project_work_style_report(
    responses: ResponseMap,
    questions: tuple[AssessmentQuestion, ...],
) -> Dict[str, Any]:
    scores = score_responses(responses, questions)
    labels = label_scores(scores)
    profile = generate_type_profile(scores)

    return {
        "assessment_version": ASSESSMENT_VERSION,
        "status": "completed",
        "scores": scores,
        "score_labels": labels,
        "project_work_style_type": profile.code,
        "project_work_style_name": profile.name,
        "summary": profile.summary,
        "ideal_contributor_traits": profile.ideal_contributor_traits,
        "risk_factors": profile.risk_factors,
        "recommended_management_style": profile.recommended_management_style,
        "best_fit_employee_patterns": profile.best_fit_employee_patterns,
        "note": ASSESSMENT_NOTE,
    }
