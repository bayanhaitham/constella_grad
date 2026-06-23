"""Validation exceptions for project work-style assessment."""

from __future__ import annotations


class WorkStyleAssessmentError(ValueError):
    """Base exception for deterministic assessment validation failures."""


class QuestionBankValidationError(WorkStyleAssessmentError):
    """Raised when the configured question bank is invalid."""


class ResponseValidationError(WorkStyleAssessmentError):
    """Raised when submitted questionnaire responses are incomplete or invalid."""
