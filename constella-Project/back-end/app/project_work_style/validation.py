"""Validation helpers for question banks and responses."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Iterable

from .exceptions import QuestionBankValidationError, ResponseValidationError
from .models import DIMENSIONS, AssessmentQuestion, ResponseMap


SUPPORTED_DIMENSIONS = set(DIMENSIONS)
EXPECTED_QUESTION_COUNT = len(DIMENSIONS) * 3


def validate_question_bank(
    questions: Iterable[AssessmentQuestion],
) -> tuple[AssessmentQuestion, ...]:
    items = tuple(questions)
    if len(items) != EXPECTED_QUESTION_COUNT:
        raise QuestionBankValidationError(
            f"Expected {EXPECTED_QUESTION_COUNT} questions, found {len(items)}."
        )

    ids = [question.id for question in items]
    duplicate_ids = sorted(question_id for question_id, count in Counter(ids).items() if count > 1)
    if duplicate_ids:
        raise QuestionBankValidationError(
            f"Duplicate question IDs are not allowed: {', '.join(duplicate_ids)}."
        )

    by_dimension: dict[str, list[AssessmentQuestion]] = defaultdict(list)
    for question in items:
        if question.dimension not in SUPPORTED_DIMENSIONS:
            raise QuestionBankValidationError(
                f"Unsupported dimension '{question.dimension}' for question {question.id}."
            )
        by_dimension[question.dimension].append(question)

    for dimension in DIMENSIONS:
        dimension_questions = by_dimension.get(dimension, [])
        if len(dimension_questions) != 3:
            raise QuestionBankValidationError(
                f"Dimension '{dimension}' must have exactly 3 questions; "
                f"found {len(dimension_questions)}."
            )
        if not any(question.reverse_scored for question in dimension_questions):
            raise QuestionBankValidationError(
                f"Dimension '{dimension}' must include at least one reverse-scored question."
            )

    return items


def validate_responses(
    responses: ResponseMap,
    questions: Iterable[AssessmentQuestion],
) -> ResponseMap:
    question_ids = {question.id for question in questions}
    response_ids = set(responses)
    missing = sorted(question_ids - response_ids)
    if missing:
        raise ResponseValidationError(
            f"Missing responses for question IDs: {', '.join(missing)}."
        )

    unsupported = sorted(response_ids - question_ids)
    if unsupported:
        raise ResponseValidationError(
            f"Responses include unknown question IDs: {', '.join(unsupported)}."
        )

    normalized: ResponseMap = {}
    for question_id, value in responses.items():
        if isinstance(value, bool) or not isinstance(value, int):
            raise ResponseValidationError(
                f"Response for {question_id} must be an integer from 1 to 5."
            )
        if value < 1 or value > 5:
            raise ResponseValidationError(
                f"Response for {question_id} must be between 1 and 5."
            )
        normalized[question_id] = value
    return normalized
