"""Deterministic scoring for project work-style questionnaire responses."""

from __future__ import annotations

from collections import defaultdict
from statistics import mean

from .models import DIMENSIONS, AssessmentQuestion, ResponseMap, ScoreLabelMap, ScoreMap
from .validation import validate_question_bank, validate_responses


def reverse_score(value: int) -> int:
    return 6 - value


def normalize_likert_average(value: float) -> int:
    return round(((value - 1) / 4) * 100)


def score_label(score: int) -> str:
    if score <= 39:
        return "Low"
    if score <= 69:
        return "Moderate"
    return "High"


def score_responses(
    responses: ResponseMap,
    questions: tuple[AssessmentQuestion, ...],
) -> ScoreMap:
    validated_questions = validate_question_bank(questions)
    validated_responses = validate_responses(responses, validated_questions)
    adjusted_by_dimension: dict[str, list[int]] = defaultdict(list)

    for question in validated_questions:
        raw_value = validated_responses[question.id]
        adjusted_value = reverse_score(raw_value) if question.reverse_scored else raw_value
        adjusted_by_dimension[question.dimension].append(adjusted_value)

    return {
        dimension: normalize_likert_average(mean(adjusted_by_dimension[dimension]))
        for dimension in DIMENSIONS
    }


def label_scores(scores: ScoreMap) -> ScoreLabelMap:
    return {dimension: score_label(score) for dimension, score in scores.items()}
