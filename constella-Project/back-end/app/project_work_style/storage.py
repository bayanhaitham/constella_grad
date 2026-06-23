"""Persistence helpers for employee work-style assessment reports."""

from __future__ import annotations

import json
from typing import Any, Dict

from .models import ASSESSMENT_VERSION


def ensure_work_style_assessment_table(cur) -> None:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS employee_work_style_assessment (
            employee_id TEXT PRIMARY KEY,
            assessment_version TEXT NOT NULL,
            responses JSONB NOT NULL,
            scores JSONB NOT NULL,
            score_labels JSONB NOT NULL,
            project_work_style_type TEXT NOT NULL,
            project_work_style_name TEXT NOT NULL,
            report JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )


def save_work_style_report(
    cur,
    employee_id: str,
    responses: Dict[str, int],
    report: Dict[str, Any],
) -> None:
    ensure_work_style_assessment_table(cur)
    cur.execute(
        """
        INSERT INTO employee_work_style_assessment (
            employee_id,
            assessment_version,
            responses,
            scores,
            score_labels,
            project_work_style_type,
            project_work_style_name,
            report
        )
        VALUES (%s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s, %s::jsonb)
        ON CONFLICT (employee_id) DO UPDATE SET
            assessment_version = EXCLUDED.assessment_version,
            responses = EXCLUDED.responses,
            scores = EXCLUDED.scores,
            score_labels = EXCLUDED.score_labels,
            project_work_style_type = EXCLUDED.project_work_style_type,
            project_work_style_name = EXCLUDED.project_work_style_name,
            report = EXCLUDED.report,
            updated_at = NOW()
        """,
        (
            str(employee_id),
            report.get("assessment_version") or ASSESSMENT_VERSION,
            json.dumps(responses),
            json.dumps(report.get("scores") or {}),
            json.dumps(report.get("score_labels") or {}),
            report.get("project_work_style_type") or "",
            report.get("project_work_style_name") or "",
            json.dumps(report),
        ),
    )


def load_work_style_reports(cur, employee_ids: list[str]) -> Dict[str, Dict[str, Any]]:
    result = {str(employee_id): {} for employee_id in employee_ids}
    if not employee_ids:
        return result
    cur.execute("SELECT to_regclass('public.employee_work_style_assessment')")
    if not cur.fetchone()[0]:
        return result
    cur.execute(
        """
        SELECT employee_id, scores, score_labels, project_work_style_type,
               project_work_style_name, report
        FROM employee_work_style_assessment
        WHERE employee_id = ANY(%s)
        """,
        ([str(employee_id) for employee_id in employee_ids],),
    )
    for employee_id, scores, labels, type_code, type_name, report in cur.fetchall():
        result[str(employee_id)] = {
            "scores": scores if isinstance(scores, dict) else {},
            "score_labels": labels if isinstance(labels, dict) else {},
            "project_work_style_type": type_code or "",
            "project_work_style_name": type_name or "",
            "report": report if isinstance(report, dict) else {},
        }
    return result
