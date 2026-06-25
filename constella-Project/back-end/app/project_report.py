from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import re
from statistics import mean, pstdev
from typing import Any, Dict, List, Optional, Set

from fastapi import HTTPException

from app.common_imports import load_env, make_llm
from app.project_work_style.storage import load_work_style_reports
from app.task_utils import (
    get_employee_link_column,
    get_project_name_column,
    get_table_columns,
    get_task_name_column,
)


DONE_STATUSES = {"completed", "complete", "done", "closed"}
BLOCKED_STATUSES = {"blocked", "stuck"}
REVIEW_STATUSES = {"review", "in review", "needs review"}
REPORT_AI_MODEL = "llama-3.3-70b-versatile"

load_env()

_report_llm = None


def _status_key(value: Any) -> str:
    return str(value or "").strip().replace("_", " ").lower()


def _serialize(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, Decimal):
        as_float = float(value)
        return int(as_float) if as_float.is_integer() else as_float
    if isinstance(value, dict):
        return {key: _serialize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    if isinstance(value, tuple):
        return [_serialize(item) for item in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _as_datetime(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time(), tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _days_between(start: Any, end: Any) -> Optional[int]:
    start_dt = _as_datetime(start)
    end_dt = _as_datetime(end)
    if not start_dt or not end_dt:
        return None
    return (end_dt.date() - start_dt.date()).days


def _percent(numerator: int | float, denominator: int | float) -> float:
    if not denominator:
        return 0.0
    return round(float(numerator) / float(denominator), 4)


def ensure_project_report_table(cur) -> None:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS project_report (
            report_id SERIAL PRIMARY KEY,
            project_id INTEGER NOT NULL,
            generated_by TEXT NULL,
            generated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            report_json JSONB NOT NULL,
            ai_summary TEXT NULL,
            status VARCHAR(50) NOT NULL DEFAULT 'generated'
        )
        """
    )


def _safe_json(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return [] if value is None else value
    try:
        return json.loads(value)
    except Exception:
        return []


def _extract_json_string(content: Any) -> str:
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = ""
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text += block.get("text", "")
            elif isinstance(block, str):
                text += block
    else:
        text = str(content)

    text = text.strip()
    if text.startswith("```"):
        text = text.split("```", 1)[1]
        if "```" in text:
            text = text.split("```", 1)[0]
    if text.lower().startswith("json"):
        text = text[4:]
    return text.strip()


def _get_report_llm():
    global _report_llm
    if _report_llm is None:
        _report_llm = make_llm(model=REPORT_AI_MODEL, temperature=0)
    return _report_llm


def _project_overview(cur, project_id: int) -> Dict[str, Any]:
    project_columns = get_table_columns(cur, "project")
    name_col = get_project_name_column(project_columns)
    if "project_id" not in project_columns or not name_col:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})

    budget_col = next(
        (column for column in ("budget", "project_budget", "estimated_budget") if column in project_columns),
        None,
    )
    select_cols = [
        "p.project_id",
        f"p.{name_col} AS project_name",
        "p.manager_id" if "manager_id" in project_columns else "NULL AS manager_id",
        "p.status" if "status" in project_columns else "NULL AS status",
        "p.start_date" if "start_date" in project_columns else "NULL AS start_date",
        "p.deadline" if "deadline" in project_columns else "NULL AS deadline",
        "p.end_date" if "end_date" in project_columns else "NULL AS end_date",
        "p.completed_at" if "completed_at" in project_columns else "NULL AS completed_at",
        f"p.{budget_col} AS budget" if budget_col else "NULL AS budget",
    ]
    employee_columns = get_table_columns(cur, "employee")
    manager_join = ""
    if "manager_id" in project_columns and "employee_id" in employee_columns:
        manager_join = "LEFT JOIN employee m ON m.employee_id::text = p.manager_id::text"
        select_cols.append("m.full_name AS manager_name" if "full_name" in employee_columns else "NULL AS manager_name")
        select_cols.append("m.email AS manager_email" if "email" in employee_columns else "NULL AS manager_email")
    else:
        select_cols.extend(["NULL AS manager_name", "NULL AS manager_email"])

    cur.execute(
        f"""
        SELECT {", ".join(select_cols)}
        FROM project p
        {manager_join}
        WHERE p.project_id = %s
        LIMIT 1
        """,
        (project_id,),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
    overview = dict(zip([desc[0] for desc in cur.description], row))
    return {key: _serialize(value) for key, value in overview.items()}


def _load_tasks(cur, project_id: int) -> List[Dict[str, Any]]:
    task_columns = get_table_columns(cur, "task")
    name_col = get_task_name_column(task_columns)
    if "task_id" not in task_columns or "project_id" not in task_columns or not name_col:
        return []

    optional_cols = {
        "status": "status",
        "progress_percent": "progress",
        "estimated_hours": "estimated_hours",
        "actual_hours": "actual_hours",
        "start_date": "planned_start",
        "deadline": "planned_end",
        "completed_at": "completed_at",
        "start_days_from_kickoff": "start_day",
        "duration_days": "duration_days",
    }
    select_cols = ["task_id", f"{name_col} AS task_name"]
    for column, alias in optional_cols.items():
        select_cols.append(f"{column} AS {alias}" if column in task_columns else f"NULL AS {alias}")

    order_expr = "COALESCE(start_days_from_kickoff, 0), task_id" if "start_days_from_kickoff" in task_columns else "task_id"
    cur.execute(
        f"""
        SELECT {", ".join(select_cols)}
        FROM task
        WHERE project_id = %s
        ORDER BY {order_expr}
        """,
        (project_id,),
    )
    columns = [desc[0] for desc in cur.description]
    tasks = [dict(zip(columns, row)) for row in cur.fetchall()]
    for task in tasks:
        for key, value in list(task.items()):
            task[key] = _serialize(value)
    return tasks


def _load_task_skills(cur, task_ids: List[int]) -> Dict[int, List[str]]:
    if not task_ids:
        return {}
    task_skill_columns = get_table_columns(cur, "task_skill")
    skill_columns = get_table_columns(cur, "skill")
    if not {"task_id", "skill_id"}.issubset(task_skill_columns) or not {"skill_id", "skill_name"}.issubset(skill_columns):
        return {}
    cur.execute(
        """
        SELECT ts.task_id, s.skill_name
        FROM task_skill ts
        JOIN skill s ON s.skill_id = ts.skill_id
        WHERE ts.task_id = ANY(%s)
        ORDER BY s.skill_name
        """,
        (task_ids,),
    )
    result: Dict[int, List[str]] = defaultdict(list)
    for task_id, skill_name in cur.fetchall():
        if task_id is not None and skill_name:
            result[int(task_id)].append(str(skill_name))
    return dict(result)


def _load_assignments(cur, task_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    if not task_ids:
        return {}
    employee_task_columns = get_table_columns(cur, "employee_task")
    employee_col = get_employee_link_column(employee_task_columns)
    employee_columns = get_table_columns(cur, "employee")
    if "task_id" not in employee_task_columns or not employee_col:
        return {}

    name_select = "e.full_name" if "full_name" in employee_columns else "NULL"
    email_select = "e.email" if "email" in employee_columns else "NULL"
    cur.execute(
        f"""
        SELECT et.task_id, et.{employee_col}::text AS employee_id,
               {name_select} AS employee_name, {email_select} AS employee_email
        FROM employee_task et
        LEFT JOIN employee e ON e.employee_id::text = et.{employee_col}::text
        WHERE et.task_id = ANY(%s)
        ORDER BY et.task_id, employee_name
        """,
        (task_ids,),
    )
    result: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for task_id, employee_id, name, email in cur.fetchall():
        if task_id is None or not employee_id:
            continue
        result[int(task_id)].append(
            {
                "employee_id": str(employee_id),
                "employee_name": name or email or str(employee_id),
                "employee_email": email or "",
            }
        )
    return dict(result)


def _load_assignment_matches(cur, project_id: int) -> Dict[tuple[int, str], Dict[str, Any]]:
    ensure_team_assignment_match_table(cur)
    cur.execute(
        """
        SELECT task_id, employee_id, skills_match, missing_skills, semantic_match_score
        FROM team_assignment_match
        WHERE project_id = %s
        """,
        (project_id,),
    )
    result: Dict[tuple[int, str], Dict[str, Any]] = {}
    for task_id, employee_id, matched, missing, score in cur.fetchall():
        result[(int(task_id), str(employee_id))] = {
            "skills_match": _safe_json(matched) or [],
            "missing_skills": _safe_json(missing) or [],
            "semantic_match_score": float(score or 0.0),
        }
    return result


def ensure_team_assignment_match_table(cur) -> None:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS team_assignment_match (
            project_id INTEGER NOT NULL,
            task_id INTEGER NOT NULL,
            employee_id TEXT NOT NULL,
            skills_match JSONB NOT NULL DEFAULT '[]'::jsonb,
            missing_skills JSONB NOT NULL DEFAULT '[]'::jsonb,
            semantic_match_score DOUBLE PRECISION NOT NULL DEFAULT 0,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (project_id, task_id, employee_id)
        )
        """
    )


def _task_is_done(task: Dict[str, Any]) -> bool:
    return _status_key(task.get("status")) in DONE_STATUSES


def _task_is_late(task: Dict[str, Any], project_completed_at: Any = None) -> bool:
    planned_end = _as_datetime(task.get("planned_end"))
    if not planned_end:
        return False
    completed_at = _as_datetime(task.get("completed_at")) or _as_datetime(project_completed_at) or datetime.now(timezone.utc)
    return completed_at.date() > planned_end.date()


def _timeline_metrics(project: Dict[str, Any], tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
    planned_starts = [_as_datetime(task.get("planned_start")) for task in tasks if _as_datetime(task.get("planned_start"))]
    planned_ends = [_as_datetime(task.get("planned_end")) for task in tasks if _as_datetime(task.get("planned_end"))]
    completed_dates = [_as_datetime(task.get("completed_at")) for task in tasks if _as_datetime(task.get("completed_at"))]

    planned_start = _as_datetime(project.get("start_date")) or (min(planned_starts) if planned_starts else None)
    planned_end = _as_datetime(project.get("deadline")) or _as_datetime(project.get("end_date")) or (max(planned_ends) if planned_ends else None)
    actual_end = _as_datetime(project.get("completed_at")) or (max(completed_dates) if completed_dates else None)
    delay_days = None
    if planned_end and actual_end:
        delay_days = max(0, (actual_end.date() - planned_end.date()).days)
    late_tasks = [task for task in tasks if _task_is_late(task, project.get("completed_at"))]
    return {
        "planned_start": _serialize(planned_start),
        "planned_end": _serialize(planned_end),
        "actual_start": _serialize(planned_start),
        "actual_end": _serialize(actual_end),
        "planned_duration_days": _days_between(planned_start, planned_end),
        "actual_duration_days": _days_between(planned_start, actual_end),
        "delay_days": delay_days or 0,
        "late_tasks": len(late_tasks),
        "on_time_tasks": max(0, len(tasks) - len(late_tasks)),
        "timeline_deviation_days": delay_days or 0,
    }


def _task_breakdown(project: Dict[str, Any], tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
    status_counts = Counter(_status_key(task.get("status")) or "unknown" for task in tasks)
    completed = sum(1 for task in tasks if _task_is_done(task))
    late = sum(1 for task in tasks if _task_is_late(task, project.get("completed_at")))
    blocked = sum(1 for task in tasks if _status_key(task.get("status")) in BLOCKED_STATUSES)
    review = sum(1 for task in tasks if _status_key(task.get("status")) in REVIEW_STATUSES)
    progress_values = [float(task.get("progress") or 0) for task in tasks]
    return {
        "total_tasks": len(tasks),
        "completed_tasks": completed,
        "late_tasks": late,
        "blocked_tasks": blocked,
        "review_tasks": review,
        "average_progress": round(mean(progress_values), 2) if progress_values else 0.0,
        "completion_rate": _percent(completed, len(tasks)),
        "tasks_by_status": dict(status_counts),
    }


def _team_contribution(
    tasks: List[Dict[str, Any]],
    assignments_by_task: Dict[int, List[Dict[str, Any]]],
    matches: Dict[tuple[int, str], Dict[str, Any]],
    project_completed_at: Any,
) -> List[Dict[str, Any]]:
    by_employee: Dict[str, Dict[str, Any]] = {}
    tasks_by_id = {int(task["task_id"]): task for task in tasks}
    for task_id, assignees in assignments_by_task.items():
        task = tasks_by_id.get(int(task_id))
        if not task:
            continue
        for assignee in assignees:
            employee_id = assignee["employee_id"]
            item = by_employee.setdefault(
                employee_id,
                {
                    "employee_id": employee_id,
                    "employee_name": assignee.get("employee_name") or employee_id,
                    "employee_email": assignee.get("employee_email") or "",
                    "assigned_tasks": 0,
                    "completed_tasks": 0,
                    "late_tasks": 0,
                    "average_task_progress": 0.0,
                    "total_estimated_hours": 0.0,
                    "total_actual_hours": 0.0,
                    "missing_skills_encountered": [],
                    "skill_match_scores": [],
                    "_progress_values": [],
                    "_missing_counter": Counter(),
                },
            )
            item["assigned_tasks"] += 1
            item["completed_tasks"] += 1 if _task_is_done(task) else 0
            item["late_tasks"] += 1 if _task_is_late(task, project_completed_at) else 0
            item["total_estimated_hours"] += float(task.get("estimated_hours") or 0)
            item["total_actual_hours"] += float(task.get("actual_hours") or 0)
            item["_progress_values"].append(float(task.get("progress") or 0))
            match = matches.get((int(task_id), employee_id), {})
            item["skill_match_scores"].append(float(match.get("semantic_match_score") or 0.0))
            for skill in match.get("missing_skills") or []:
                if skill:
                    item["_missing_counter"][str(skill)] += 1

    result = []
    for item in by_employee.values():
        progress_values = item.pop("_progress_values")
        missing_counter = item.pop("_missing_counter")
        scores = item["skill_match_scores"]
        item["average_task_progress"] = round(mean(progress_values), 2) if progress_values else 0.0
        item["average_skill_match"] = round(mean(scores), 4) if scores else 0.0
        item["missing_skills_encountered"] = [
            {"skill": skill, "count": count}
            for skill, count in missing_counter.most_common()
        ]
        result.append(item)
    return sorted(result, key=lambda item: (-item["assigned_tasks"], item["employee_name"]))


def _skill_match_analysis(
    tasks: List[Dict[str, Any]],
    assignments_by_task: Dict[int, List[Dict[str, Any]]],
    matches: Dict[tuple[int, str], Dict[str, Any]],
) -> Dict[str, Any]:
    task_names = {int(task["task_id"]): task.get("task_name") or f"Task {task['task_id']}" for task in tasks}
    task_scores: Dict[int, List[float]] = defaultdict(list)
    missing_counter: Counter[str] = Counter()
    critical_missing_counter: Counter[str] = Counter()
    employee_scores: Dict[str, Dict[str, Any]] = {}

    for task_id, assignees in assignments_by_task.items():
        for assignee in assignees:
            employee_id = assignee["employee_id"]
            match = matches.get((int(task_id), employee_id), {})
            score = float(match.get("semantic_match_score") or 0.0)
            task_scores[int(task_id)].append(score)
            employee_entry = employee_scores.setdefault(
                employee_id,
                {"employee_id": employee_id, "employee_name": assignee.get("employee_name") or employee_id, "scores": []},
            )
            employee_entry["scores"].append(score)
            for skill in match.get("missing_skills") or []:
                if skill:
                    missing_counter[str(skill)] += 1
                    critical_missing_counter[str(skill)] += 1

    task_summary = [
        {
            "task_id": task_id,
            "task_name": task_names.get(task_id, f"Task {task_id}"),
            "average_skill_match": round(mean(scores), 4),
        }
        for task_id, scores in task_scores.items()
        if scores
    ]
    all_scores = [score for scores in task_scores.values() for score in scores]
    strongest = [
        {
            "employee_id": employee_id,
            "employee_name": data["employee_name"],
            "average_skill_match": round(mean(data["scores"]), 4),
        }
        for employee_id, data in employee_scores.items()
        if data["scores"]
    ]
    return {
        "average_skill_match_score": round(mean(all_scores), 4) if all_scores else 0.0,
        "best_matched_tasks": sorted(task_summary, key=lambda item: item["average_skill_match"], reverse=True)[:5],
        "weakest_matched_tasks": sorted(task_summary, key=lambda item: item["average_skill_match"])[:5],
        "most_common_missing_skills": [
            {"skill": skill, "count": count} for skill, count in missing_counter.most_common(10)
        ],
        "critical_missing_skills": [
            {"skill": skill, "count": count} for skill, count in critical_missing_counter.most_common(10)
        ],
        "employees_with_strongest_matches": sorted(
            strongest, key=lambda item: item["average_skill_match"], reverse=True
        )[:5],
    }


def _workload_distribution(team: List[Dict[str, Any]]) -> Dict[str, Any]:
    hours = [float(member.get("total_estimated_hours") or 0.0) for member in team]
    average_hours = round(mean(hours), 2) if hours else 0.0
    deviation = pstdev(hours) if len(hours) > 1 else 0.0
    load_balance_score = round(max(0.0, 1.0 - (deviation / average_hours)), 4) if average_hours else 1.0
    load_balance_explanation = "Workload was well distributed across the team."
    if team and load_balance_score <= 0.85:
        ranked = sorted(
            team,
            key=lambda member: float(member.get("total_estimated_hours") or 0.0),
        )
        lowest = ranked[0]
        highest = ranked[-1]
        highest_hours = round(float(highest.get("total_estimated_hours") or 0.0), 2)
        lowest_hours = round(float(lowest.get("total_estimated_hours") or 0.0), 2)
        gap_percent = round(((highest_hours - lowest_hours) / highest_hours) * 100) if highest_hours else 0
        load_balance_explanation = (
            f"{highest.get('employee_name') or highest.get('employee_id') or 'Top contributor'} "
            f"handled {highest_hours:g} hours while "
            f"{lowest.get('employee_name') or lowest.get('employee_id') or 'the lowest contributor'} "
            f"handled {lowest_hours:g} hours, creating a {gap_percent}% workload gap."
        )
    return {
        "tasks_per_employee": [
            {
                "employee_id": member["employee_id"],
                "employee_name": member["employee_name"],
                "task_count": member["assigned_tasks"],
            }
            for member in team
        ],
        "estimated_hours_per_employee": [
            {
                "employee_id": member["employee_id"],
                "employee_name": member["employee_name"],
                "estimated_hours": round(float(member.get("total_estimated_hours") or 0.0), 2),
            }
            for member in team
        ],
        "average_estimated_hours": average_hours,
        "overloaded_employees": [
            member for member in team if float(member.get("total_estimated_hours") or 0.0) > average_hours * 1.35
        ] if average_hours else [],
        "underused_employees": [
            member for member in team if float(member.get("total_estimated_hours") or 0.0) < average_hours * 0.65
        ] if average_hours else [],
        "load_balance_score": load_balance_score,
        "load_balance_explanation": load_balance_explanation,
    }


def _work_style_analysis(cur, team: List[Dict[str, Any]]) -> Dict[str, Any]:
    employee_ids = [str(member.get("employee_id") or "").strip() for member in team if member.get("employee_id")]
    work_styles = load_work_style_reports(cur, employee_ids)
    profiles = []
    for member in team:
        employee_id = str(member.get("employee_id") or "").strip()
        if not employee_id:
            continue
        style = work_styles.get(employee_id) or {}
        scores = style.get("scores") if isinstance(style.get("scores"), dict) else {}
        labels = style.get("score_labels") if isinstance(style.get("score_labels"), dict) else {}
        if not scores and not style.get("project_work_style_type"):
            continue
        top_dimensions = sorted(
            [
                {
                    "dimension": str(dimension).replace("_", " ").title(),
                    "score": int(score),
                    "label": labels.get(dimension) or "",
                }
                for dimension, score in scores.items()
                if isinstance(score, (int, float))
            ],
            key=lambda item: item["score"],
            reverse=True,
        )[:3]
        profiles.append(
            {
                "employee_id": employee_id,
                "employee_name": member.get("employee_name") or employee_id,
                "work_style_type": style.get("project_work_style_type") or "",
                "work_style_name": style.get("project_work_style_name") or "Profiled",
                "scores": scores,
                "score_labels": labels,
                "top_dimensions": top_dimensions,
                "assessment_highlights": [
                    f"{item['dimension']}: {item['label'] or str(item['score']) + '%'}"
                    for item in top_dimensions
                ],
                "summary": (style.get("report") or {}).get("summary", ""),
            }
        )

    total_members = len(team)
    profiled_members = len(profiles)
    assessment_coverage = _percent(profiled_members, total_members)
    pair_scores = []
    for index, left in enumerate(profiles):
        left_scores = left.get("scores") or {}
        for right in profiles[index + 1:]:
            right_scores = right.get("scores") or {}
            common_dimensions = sorted(set(left_scores) & set(right_scores))
            if not common_dimensions:
                continue
            average_gap = mean(
                abs(float(left_scores[dimension]) - float(right_scores[dimension]))
                for dimension in common_dimensions
            )
            pair_scores.append(max(0.0, 1.0 - (average_gap / 100.0)))

    if len(profiles) == 1:
        compatibility_score = 1.0
    elif pair_scores:
        compatibility_score = round(mean(pair_scores), 4)
    else:
        compatibility_score = 0.0

    if compatibility_score >= 0.85:
        interpretation = "High compatibility"
        business_summary = "The selected team is likely to collaborate smoothly with limited management friction."
        management_note = "Keep the normal project rhythm and use regular check-ins to maintain alignment."
    elif compatibility_score >= 0.7:
        interpretation = "Moderate compatibility"
        business_summary = "The team should work well together, but the PM should keep roles and handoffs clear."
        management_note = "Use clear ownership, meeting notes, and early issue escalation to prevent coordination gaps."
    elif compatibility_score > 0:
        interpretation = "Compatibility needs management attention"
        business_summary = "The team has different work preferences, so delivery may need more active coordination."
        management_note = "Set explicit responsibilities, decision rules, and communication expectations at project kickoff."
    else:
        interpretation = "Not enough assessment data"
        business_summary = "There is not enough assessment data to judge how well the team will work together."
        management_note = "Ask team members to complete the work-style assessment before relying on compatibility signals."

    if not profiles:
        explanation = "No completed work-style assessments were available for the saved team."
    elif len(profiles) == 1:
        explanation = "One team member had a completed work-style assessment; compatibility is treated as aligned for a single-profile team."
    else:
        explanation = (
            f"{profiled_members} of {total_members} team members had completed work-style assessments. "
            "The percentage reflects how closely their collaboration, ownership, planning, and communication preferences align."
        )

    return {
        "used_in_team_builder": bool(profiles),
        "team_compatibility_score": compatibility_score,
        "assessment_coverage": assessment_coverage,
        "profiled_members": profiled_members,
        "total_team_members": total_members,
        "interpretation": interpretation,
        "business_summary": business_summary,
        "management_note": management_note,
        "team_builder_signal_label": "Used as a team-building signal" if profiles else "Not used because assessment data was missing",
        "explanation": explanation,
        "profiles": profiles,
        "method": (
            "Team Builder considers each employee's work-style assessment together with skill match, proficiency, "
            "and workload. This section explains whether the chosen team is likely to work well together in day-to-day delivery."
        ),
    }


def _alerts_summary(cur, project_id: int) -> Dict[str, Any]:
    alert_columns = get_table_columns(cur, "alert")
    if "alert_id" not in alert_columns:
        return {
            "total_alerts": 0,
            "overdue_alerts": 0,
            "blocked_task_alerts": 0,
            "deadline_risk_alerts": 0,
            "resolved_alerts": 0,
            "unresolved_alerts": 0,
            "most_repeated_risk_reason": None,
        }
    project_filter = "project_id = %s" if "project_id" in alert_columns else "1 = 0"
    select_cols = [
        "alert_type" if "alert_type" in alert_columns else "NULL AS alert_type",
        "message" if "message" in alert_columns else "NULL AS message",
        "status" if "status" in alert_columns else "NULL AS status",
        "is_resolved" if "is_resolved" in alert_columns else "NULL AS is_resolved",
        "resolved_at" if "resolved_at" in alert_columns else "NULL AS resolved_at",
    ]
    cur.execute(
        f"SELECT {', '.join(select_cols)} FROM alert WHERE {project_filter}",
        (project_id,),
    )
    rows = [dict(zip([desc[0] for desc in cur.description], row)) for row in cur.fetchall()]

    def is_resolved(row: Dict[str, Any]) -> bool:
        if row.get("is_resolved") is not None:
            return bool(row.get("is_resolved"))
        if row.get("resolved_at") is not None:
            return True
        return _status_key(row.get("status")) in {"resolved", "closed"}

    types = Counter(str(row.get("alert_type") or "").lower() for row in rows)
    messages = Counter(str(row.get("message") or row.get("alert_type") or "").strip() for row in rows if row.get("message") or row.get("alert_type"))
    resolved_count = sum(1 for row in rows if is_resolved(row))
    return {
        "total_alerts": len(rows),
        "overdue_alerts": sum(count for alert_type, count in types.items() if "overdue" in alert_type),
        "blocked_task_alerts": sum(count for alert_type, count in types.items() if "block" in alert_type),
        "deadline_risk_alerts": sum(count for alert_type, count in types.items() if "deadline" in alert_type or "due" in alert_type),
        "resolved_alerts": resolved_count,
        "unresolved_alerts": max(0, len(rows) - resolved_count),
        "most_repeated_risk_reason": messages.most_common(1)[0][0] if messages else None,
        "alerts_by_type": dict(types),
    }


def _learning_recommendations(team: List[Dict[str, Any]], skill_analysis: Dict[str, Any], task_breakdown: Dict[str, Any]) -> List[Dict[str, Any]]:
    recommendations = []
    total_members = len(team)
    members_by_missing_skill: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    seen_member_skill: Set[tuple[str, str]] = set()
    for member in team:
        missing = member.get("missing_skills_encountered") or []
        current_match = float(member.get("average_skill_match") or 0.0)
        for missing_skill in missing:
            focus = str(missing_skill.get("skill") or "").strip()
            if not focus:
                continue
            key = (str(member.get("employee_id") or ""), focus.lower())
            if key in seen_member_skill:
                continue
            seen_member_skill.add(key)
            members_by_missing_skill[focus].append(member)
            if current_match < 0.85:
                recommendations.append(
                    {
                        "employee_id": member["employee_id"],
                        "employee_name": member["employee_name"],
                        "focus_skill": focus,
                        "current_skill_match": round(current_match, 4),
                        "reason": f"{focus} appeared as a missing skill on assigned work.",
                        "recommended_action": (
                            f"{member['employee_name']} should complete a learning path for {focus} "
                            f"(current skill match: {round(current_match * 100)}%)."
                        ),
                    }
                )
    for item in skill_analysis.get("most_common_missing_skills", [])[:3]:
        skill = item["skill"]
        affected_members = members_by_missing_skill.get(skill, [])
        affected_count = len(affected_members) if affected_members else int(item.get("count") or 0)
        if total_members:
            affected_count = min(affected_count, total_members)
        recommendations.append(
            {
                "employee_id": None,
                "employee_name": "Team",
                "focus_skill": skill,
                "reason": f"{skill} was a repeated project skill gap.",
                "affected_members": affected_count,
                "team_members": total_members,
                "recommended_action": (
                    f"{affected_count} out of {total_members} team members lacked proficiency in {skill}. "
                    f"Add team training or reusable guidance for {skill}."
                ),
            }
        )
    if task_breakdown.get("blocked_tasks"):
        recommendations.append(
            {
                "employee_id": None,
                "employee_name": "Team",
                "focus_skill": "Blocker resolution",
                "reason": f"{task_breakdown['blocked_tasks']} tasks were blocked.",
                "recommended_action": "Review blocker causes and add earlier escalation checkpoints.",
            }
        )
    return recommendations


def _executive_summary(project: Dict[str, Any], timeline: Dict[str, Any], tasks: Dict[str, Any], skills: Dict[str, Any], alerts: Dict[str, Any]) -> str:
    delay = int(timeline.get("delay_days") or 0)
    completion_rate = round(float(tasks.get("completion_rate") or 0.0) * 100)
    average_skill = round(float(skills.get("average_skill_match_score") or 0.0) * 100)
    late_tasks = int(tasks.get("late_tasks") or 0)
    unresolved_alerts = int(alerts.get("unresolved_alerts") or 0)
    delay_text = "on time" if delay == 0 else f"{delay} days late"
    return (
        f"{project.get('project_name') or 'The project'} is currently {project.get('status') or 'unknown'} "
        f"and finished or stands {delay_text}. {completion_rate}% of tasks are complete, "
        f"with {late_tasks} late tasks. The average saved skill match score is {average_skill}%, "
        f"and {unresolved_alerts} alerts remain unresolved."
    )


def _lessons_learned(timeline: Dict[str, Any], tasks: Dict[str, Any], skills: Dict[str, Any], workload: Dict[str, Any], alerts: Dict[str, Any]) -> List[str]:
    lessons = []
    if timeline.get("delay_days", 0) == 0 and tasks.get("total_tasks", 0) and tasks.get("completed_tasks") == tasks.get("total_tasks"):
        lessons.append("The project was delivered ahead of schedule with no delays.")
    elif timeline.get("delay_days", 0) > 0:
        lessons.append("Timeline planning should include more buffer for tasks on the critical path.")
    else:
        lessons.append("Timeline execution stayed within the planned schedule.")
    if skills.get("most_common_missing_skills"):
        top_skill = skills["most_common_missing_skills"][0]["skill"]
        lessons.append(f"Skill planning should address recurring gaps early, especially {top_skill}.")
    if workload.get("load_balance_score", 1.0) < 0.7:
        lessons.append("Workload distribution was uneven and should be balanced earlier in planning.")
    if alerts.get("unresolved_alerts", 0) > 0:
        lessons.append("Open alerts should be reviewed before project closure.")
    if tasks.get("blocked_tasks", 0) > 0:
        lessons.append("Blocked work needs earlier escalation and clearer ownership.")
    return lessons


def _format_lesson_metric_percentages(text: str) -> str:
    metric_terms = (
        "score",
        "rate",
        "match",
        "balance",
        "completion",
        "progress",
        "percentage",
    )

    def replace(match: re.Match[str]) -> str:
        prefix = match.group("prefix")
        number_text = match.group("number")
        suffix = match.group("suffix") or ""
        window = f"{prefix} {suffix}".lower()
        if "%" in suffix[:2] or not any(term in window for term in metric_terms):
            return match.group(0)
        try:
            value = float(number_text)
        except ValueError:
            return match.group(0)
        if value < 0 or value > 1:
            return match.group(0)
        percent = round(value * 100)
        return f"{prefix}{percent}%{suffix}"

    return re.sub(
        r"(?P<prefix>\b(?:score|rate|match|balance|completion|progress|percentage)[^.,;:\n]{0,45}?\b)"
        r"(?P<number>0(?:\.\d+)?|1(?:\.0+)?)"
        r"(?P<suffix>\b[^.,;:\n]*)",
        replace,
        text,
        flags=re.IGNORECASE,
    )


def _polish_report_text(text: Any) -> str:
    polished = _format_lesson_metric_percentages(str(text or "").strip())
    if not polished:
        return ""

    def trim_number(match: re.Match[str]) -> str:
        number_text = match.group(0)
        try:
            value = float(number_text)
        except ValueError:
            return number_text
        if value.is_integer():
            return str(int(value))
        return f"{value:.1f}".rstrip("0").rstrip(".")

    return re.sub(r"(?<![\w%])\d+\.\d{2,}(?![\w%])|\b\d+\.0\b", trim_number, polished)


def _polish_recommendations(recommendations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    polished = []
    for item in recommendations:
        if not isinstance(item, dict):
            continue
        next_item = dict(item)
        for key in ("reason", "recommended_action"):
            if key in next_item:
                next_item[key] = _polish_report_text(next_item.get(key))
        polished.append(next_item)
    return polished


def _polish_lessons(
    lessons: List[str],
    project: Dict[str, Any],
    timeline: Dict[str, Any],
    task_breakdown: Dict[str, Any],
) -> List[str]:
    start_dt = _as_datetime(project.get("start_date") or timeline.get("actual_start"))
    end_dt = _as_datetime(project.get("completed_at") or timeline.get("actual_end"))
    same_day = bool(start_dt and end_dt and start_dt.date() == end_dt.date())
    all_done = bool(
        task_breakdown.get("total_tasks", 0)
        and task_breakdown.get("completed_tasks") == task_breakdown.get("total_tasks")
    )
    no_delay = int(timeline.get("delay_days") or 0) == 0

    polished: List[str] = []
    for lesson in lessons:
        text = str(lesson or "").strip()
        if not text:
            continue
        if "completed on the same day it started" in text.lower():
            text = "The project was completed within a single working day."
        text = _polish_report_text(text)
        polished.append(text)

    if same_day and not any("single working day" in item.lower() for item in polished):
        polished.append("The project was completed within a single working day.")

    positive_note = "The project was delivered ahead of schedule with no delays."
    if no_delay and all_done:
        polished = [
            item
            for item in polished
            if "completed on the same day it started" not in item.lower()
            and "single working day" not in item.lower()
        ]
        if positive_note not in polished:
            polished.insert(0, positive_note)

    return polished


def _stakeholder_takeaways(
    timeline: Dict[str, Any],
    task_breakdown: Dict[str, Any],
    skills: Dict[str, Any],
    workload: Dict[str, Any],
    alerts: Dict[str, Any],
    work_style: Optional[Dict[str, Any]] = None,
) -> List[str]:
    total_tasks = int(task_breakdown.get("total_tasks") or 0)
    completed_tasks = int(task_breakdown.get("completed_tasks") or 0)
    completion_rate = round(float(task_breakdown.get("completion_rate") or 0.0) * 100)
    delay_days = int(timeline.get("delay_days") or 0)
    average_skill = round(float(skills.get("average_skill_match_score") or 0.0) * 100)
    unresolved_alerts = int(alerts.get("unresolved_alerts") or 0)
    total_alerts = int(alerts.get("total_alerts") or 0)

    takeaways = [
        f"Delivery: {completed_tasks} of {total_tasks} tasks were completed ({completion_rate}%).",
        (
            "Schedule: The project closed with no recorded delay."
            if delay_days == 0
            else f"Schedule: The project closed {delay_days} days after the planned deadline."
        ),
        f"Team fit: The average skill match was {average_skill}%, based on saved team-builder matches.",
    ]
    if workload.get("load_balance_explanation"):
        takeaways.append(f"Workload: {workload['load_balance_explanation']}")
    if total_alerts:
        takeaways.append(
            f"Risk closure: {max(0, total_alerts - unresolved_alerts)} of {total_alerts} alerts were resolved."
        )
    else:
        takeaways.append("Risk closure: No alerts were recorded for this project.")
    if work_style:
        compatibility = round(float(work_style.get("team_compatibility_score") or 0.0) * 100)
        coverage = round(float(work_style.get("assessment_coverage") or 0.0) * 100)
        takeaways.append(
            f"Team compatibility: {compatibility}% collaboration fit, based on work-style assessments covering {coverage}% of the team."
        )
    return takeaways


def _polish_report_payload(report: Dict[str, Any]) -> Dict[str, Any]:
    report["ai_summary"] = _polish_report_text(report.get("ai_summary"))
    report["lessons_learned"] = [
        _polish_report_text(item)
        for item in report.get("lessons_learned", [])
        if _polish_report_text(item)
    ]
    report["learning_recommendations"] = _polish_recommendations(
        report.get("learning_recommendations", [])
    )
    return report


def _facts_for_ai_narrative(
    project: Dict[str, Any],
    timeline: Dict[str, Any],
    task_breakdown: Dict[str, Any],
    skills: Dict[str, Any],
    workload: Dict[str, Any],
    alerts: Dict[str, Any],
    team: List[Dict[str, Any]],
    learning: List[Dict[str, Any]],
    work_style: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "project_overview": project,
        "metrics": {
            "completion_rate": task_breakdown.get("completion_rate"),
            "total_tasks": task_breakdown.get("total_tasks"),
            "completed_tasks": task_breakdown.get("completed_tasks"),
            "late_tasks": task_breakdown.get("late_tasks"),
            "blocked_tasks": task_breakdown.get("blocked_tasks"),
            "review_tasks": task_breakdown.get("review_tasks"),
            "average_progress": task_breakdown.get("average_progress"),
            "average_skill_match_score": skills.get("average_skill_match_score"),
            "load_balance_score": workload.get("load_balance_score"),
            "team_compatibility_score": (work_style or {}).get("team_compatibility_score"),
        },
        "timeline": timeline,
        "tasks_by_status": task_breakdown.get("tasks_by_status", {}),
        "skill_match_analysis": skills,
        "workload_distribution": {
            "average_estimated_hours": workload.get("average_estimated_hours"),
            "overloaded_employees": workload.get("overloaded_employees", []),
            "underused_employees": workload.get("underused_employees", []),
            "load_balance_score": workload.get("load_balance_score"),
            "load_balance_explanation": workload.get("load_balance_explanation"),
        },
        "alerts_summary": alerts,
        "team_contribution": team,
        "work_style_analysis": work_style or {},
        "learning_recommendations_facts": learning,
    }


def _ai_narrative_prompt(facts: Dict[str, Any]) -> str:
    return f"""
You write project closure reports for a project management system.

Use only the JSON facts provided below. Do not invent facts, dates, names, skills, percentages, or counts.
Do not calculate new numbers. If a number is useful, reuse the exact number already present in the facts.
If a field is missing or empty, either omit it or say it is not available.
Write for project stakeholders, not engineers debugging raw data.
When facts include ratios such as 0.9 or 1.0 for completion, match, balance, progress, or rates, express them as percentages such as 90% or 100%.
Do not expose raw ratio decimals in prose.
Avoid low-value statements that merely restate an internal number without explaining business impact.

Return valid JSON only with this exact shape:
{{
  "executive_summary": "one concise paragraph based only on facts",
  "lessons_learned": ["3 to 6 concise lesson strings"],
  "learning_recommendations": [
    {{
      "employee_id": "string or null",
      "employee_name": "string",
      "focus_skill": "string",
      "reason": "string",
      "recommended_action": "string"
    }}
  ]
}}

Facts:
{json.dumps(facts, default=str, ensure_ascii=True)}
""".strip()


def _generate_ai_narrative(
    facts: Dict[str, Any],
    fallback_summary: str,
    fallback_lessons: List[str],
    fallback_learning: List[Dict[str, Any]],
) -> Dict[str, Any]:
    try:
        response = _get_report_llm().invoke(_ai_narrative_prompt(facts))
        parsed = json.loads(_extract_json_string(response.content))
        if not isinstance(parsed, dict):
            raise ValueError("AI report response is not an object")
        summary = str(parsed.get("executive_summary") or "").strip()
        lessons = parsed.get("lessons_learned")
        learning = parsed.get("learning_recommendations")
        if not summary:
            raise ValueError("AI report summary is empty")
        if not isinstance(lessons, list):
            lessons = fallback_lessons
        if not isinstance(learning, list):
            learning = fallback_learning
        return {
            "ai_summary": summary,
            "lessons_learned": [str(item).strip() for item in lessons if str(item).strip()],
            "learning_recommendations": [
                item for item in learning if isinstance(item, dict)
            ],
            "ai_model": REPORT_AI_MODEL,
            "ai_status": "generated",
        }
    except Exception as exc:
        return {
            "ai_summary": fallback_summary,
            "lessons_learned": fallback_lessons,
            "learning_recommendations": fallback_learning,
            "ai_model": REPORT_AI_MODEL,
            "ai_status": "fallback",
            "ai_error": str(exc),
        }


def build_project_report(cur, project_id: int, generated_by: Any = None) -> Dict[str, Any]:
    ensure_project_report_table(cur)
    project = _project_overview(cur, project_id)
    tasks = _load_tasks(cur, project_id)
    task_ids = [int(task["task_id"]) for task in tasks]
    task_skills = _load_task_skills(cur, task_ids)
    assignments = _load_assignments(cur, task_ids)
    matches = _load_assignment_matches(cur, project_id)

    for task in tasks:
        task_id = int(task["task_id"])
        task["skills"] = task_skills.get(task_id, [])
        task["assignees"] = assignments.get(task_id, [])

    timeline = _timeline_metrics(project, tasks)
    task_breakdown = _task_breakdown(project, tasks)
    team = _team_contribution(tasks, assignments, matches, project.get("completed_at"))
    skills = _skill_match_analysis(tasks, assignments, matches)
    workload = _workload_distribution(team)
    work_style = _work_style_analysis(cur, team)
    alerts = _alerts_summary(cur, project_id)
    learning = _learning_recommendations(team, skills, task_breakdown)
    fallback_summary = _executive_summary(project, timeline, task_breakdown, skills, alerts)
    fallback_lessons = _lessons_learned(timeline, task_breakdown, skills, workload, alerts)
    ai_narrative = _generate_ai_narrative(
        _facts_for_ai_narrative(project, timeline, task_breakdown, skills, workload, alerts, team, learning, work_style),
        fallback_summary,
        fallback_lessons,
        learning,
    )
    lessons = _polish_lessons(
        ai_narrative["lessons_learned"],
        project,
        timeline,
        task_breakdown,
    )
    stakeholder_takeaways = _stakeholder_takeaways(
        timeline,
        task_breakdown,
        skills,
        workload,
        alerts,
        work_style,
    )

    report = {
        "project_id": project_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generated_by": str(generated_by or "") or None,
        "project_overview": project,
        "metrics": {
            "total_tasks": task_breakdown["total_tasks"],
            "completed_tasks": task_breakdown["completed_tasks"],
            "late_tasks": task_breakdown["late_tasks"],
            "average_skill_match": skills["average_skill_match_score"],
            "average_workload": workload["average_estimated_hours"],
            "completion_rate": task_breakdown["completion_rate"],
            "load_balance_score": workload["load_balance_score"],
            "team_compatibility": work_style["team_compatibility_score"],
        },
        "timeline": timeline,
        "task_breakdown": task_breakdown,
        "tasks": tasks,
        "team_contribution": team,
        "skill_match_analysis": skills,
        "workload_distribution": workload,
        "work_style_analysis": work_style,
        "alerts_summary": alerts,
        "learning_recommendations": learning,
        "stakeholder_takeaways": stakeholder_takeaways,
        "ai_summary": ai_narrative["ai_summary"],
        "lessons_learned": lessons,
        "ai_model": ai_narrative["ai_model"],
        "ai_status": ai_narrative["ai_status"],
    }
    if ai_narrative.get("ai_error"):
        report["ai_error"] = ai_narrative["ai_error"]
    return _polish_report_payload(report)


def save_project_report(cur, report: Dict[str, Any]) -> Dict[str, Any]:
    ensure_project_report_table(cur)
    serializable_report = _serialize(report)
    cur.execute(
        """
        INSERT INTO project_report (project_id, generated_by, report_json, ai_summary, status)
        VALUES (%s, %s, %s::jsonb, %s, 'generated')
        RETURNING report_id, generated_at
        """,
        (
            serializable_report["project_id"],
            serializable_report.get("generated_by"),
            json.dumps(serializable_report),
            serializable_report.get("ai_summary") or "",
        ),
    )
    report_id, generated_at = cur.fetchone()
    serializable_report["report_id"] = int(report_id)
    serializable_report["generated_at"] = _serialize(generated_at)
    return serializable_report


def load_latest_project_report(cur, project_id: int) -> Optional[Dict[str, Any]]:
    ensure_project_report_table(cur)
    cur.execute(
        """
        SELECT report_id, generated_at, report_json, ai_summary, status
        FROM project_report
        WHERE project_id = %s
        ORDER BY generated_at DESC, report_id DESC
        LIMIT 1
        """,
        (project_id,),
    )
    row = cur.fetchone()
    if not row:
        return None
    report_id, generated_at, report_json, ai_summary, status = row
    report = report_json if isinstance(report_json, dict) else _safe_json(report_json)
    if not isinstance(report, dict):
        report = {}
    report.setdefault("project_id", project_id)
    report["report_id"] = int(report_id)
    report["generated_at"] = _serialize(generated_at)
    report["ai_summary"] = ai_summary or report.get("ai_summary") or ""
    report["status"] = status or "generated"
    return report
