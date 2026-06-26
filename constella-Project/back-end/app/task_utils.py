"""Shared task utility functions used across all route files.

Consolidates _get_table_columns, _get_task_name_column, _normalize_task_status,
_status_progress_hint, and related helpers that were previously duplicated
(with divergent behavior) in dashboard.py, projects.py, tasks.py, and
team_builder_node.py.

Includes a 5-minute TTL cache for get_table_columns to avoid repeated
information_schema queries (~15 per dashboard load).
"""

from __future__ import annotations

import time
from math import ceil
from datetime import date, datetime, timedelta
from typing import Any, Optional, Set

# ── Column Cache (5-minute TTL) ──────────────────────────────────────────────
_COLUMN_CACHE: dict[str, set[str]] = {}
_COLUMN_CACHE_EXPIRY: float = 0.0
_COLUMN_CACHE_TTL: float = 300.0  # seconds


def get_table_columns(cur, table_name: str) -> Set[str]:
    """Return the set of column names for *table_name* (cached for 5 min)."""
    global _COLUMN_CACHE, _COLUMN_CACHE_EXPIRY
    now = time.monotonic()
    if now > _COLUMN_CACHE_EXPIRY:
        _COLUMN_CACHE = {}
        _COLUMN_CACHE_EXPIRY = now + _COLUMN_CACHE_TTL
    if table_name in _COLUMN_CACHE:
        return _COLUMN_CACHE[table_name]
    cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        """,
        (table_name,),
    )
    columns = {row[0] for row in cur.fetchall()}
    _COLUMN_CACHE[table_name] = columns
    return columns


# ── Column-name helpers ──────────────────────────────────────────────────────


def get_task_name_column(task_columns: Set[str]) -> Optional[str]:
    if "name" in task_columns:
        return "name"
    if "task_name" in task_columns:
        return "task_name"
    return None


def get_project_name_column(project_columns: Set[str]) -> Optional[str]:
    if "project_name" in project_columns:
        return "project_name"
    if "name" in project_columns:
        return "name"
    if "title" in project_columns:
        return "title"
    return None


def get_employee_link_column(columns: Set[str]) -> Optional[str]:
    for col in ("employee_id", "emp_id", "member_id", "owner_employee_id"):
        if col in columns:
            return col
    return None


# ── Status helpers ───────────────────────────────────────────────────────────

COMPLETED_STATUSES = {"completed", "complete", "done", "closed"}

TASK_STATUS_ALIASES = {
    "": "Not Started",
    "not started": "Not Started",
    "not_started": "Not Started",
    "todo": "Not Started",
    "to do": "Not Started",
    "to_do": "Not Started",
    "pending": "Not Started",
    "new": "Not Started",
    "in progress": "In Progress",
    "in_progress": "In Progress",
    "progress": "In Progress",
    "doing": "In Progress",
    "review": "Review",
    "in review": "Review",
    "qa": "Review",
    "blocked": "Blocked",
    "delayed": "Delayed",
    "delay": "Delayed",
    "done": "Completed",
    "complete": "Completed",
    "completed": "Completed",
}


def status_key(value: Any) -> str:
    """Normalize a status value to a lowercase key for lookups."""
    return str(value or "").strip().replace("_", " ").lower()


def normalize_task_status(value: Any) -> str:
    """Map any status variant to its canonical display label."""
    normalized = status_key(value)
    return TASK_STATUS_ALIASES.get(
        normalized, str(value or "Not Started").strip() or "Not Started"
    )


def is_completed_status(value: Any) -> bool:
    return status_key(value) in COMPLETED_STATUSES


def status_progress_hint(status_value: Any) -> int:
    """Return a sensible default progress % based on status alone."""
    normalized = status_key(status_value)
    if normalized in COMPLETED_STATUSES:
        return 100
    if normalized in {"review", "in review", "qa"}:
        return 80
    if normalized in {"in progress", "in_progress", "progress", "doing"}:
        return 55
    if normalized == "blocked":
        return 35
    if normalized in {"delayed", "delay"}:
        return 45
    return 10


# ── Workload helpers ────────────────────────────────────────────────────────


def _as_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except (TypeError, ValueError):
        return None


def working_days_left(deadline: Any, today: Optional[date] = None) -> int:
    """Count available weekdays from today through the deadline, minimum one."""
    current = today or date.today()
    due = _as_date(deadline)
    if due is None or due <= current:
        return 1

    days = 0
    cursor = current
    while cursor <= due:
        if cursor.weekday() < 5:
            days += 1
        cursor += timedelta(days=1)
    return max(1, days)


def workload_status(total_daily_workload: float) -> str:
    """Classify the daily effort required to meet all active task deadlines."""
    if total_daily_workload < 4.0:
        return "Available"
    if total_daily_workload <= 8.0:
        return "Busy"
    return "Overloaded"


def calculate_employee_workload(
    cur, employee_id: Any, today: Optional[date] = None
) -> dict[str, Any]:
    """Return required hours/day, busy status, and active-task calculation details."""
    return calculate_employee_workload_details(cur, employee_id, today=today)


def calculate_employee_workload_details(
    cur, employee_id: Any, today: Optional[date] = None
) -> dict[str, Any]:
    """Return workload totals plus the calculation inputs for every active task.

    Estimated hours fall back to duration_days * 8. Missing progress is zero and
    Missing deadlines use the task's remaining planned duration. Past deadlines
    are treated as one remaining working day.
    """
    task_columns = get_table_columns(cur, "task")
    employee_task_columns = get_table_columns(cur, "employee_task")
    employee_link = get_employee_link_column(employee_task_columns)
    if not employee_link or "task_id" not in task_columns or "task_id" not in employee_task_columns:
        return {
            "total_daily_workload": 0.0,
            "required_daily_hours": 0.0,
            "status": "Available",
            "busy_status": "Available",
            "tasks": [],
        }

    task_name_column = get_task_name_column(task_columns)
    project_columns = get_table_columns(cur, "project")
    task_name_expr = f"t.{task_name_column}" if task_name_column else "NULL"
    estimated_expr = "t.estimated_hours" if "estimated_hours" in task_columns else "NULL"
    duration_expr = "t.duration_days" if "duration_days" in task_columns else "1"
    progress_expr = "t.progress_percent" if "progress_percent" in task_columns else "0"
    deadline_expr = "t.deadline" if "deadline" in task_columns else "NULL"
    active_filter = (
        "COALESCE(LOWER(t.status::text), '') NOT IN "
        "('completed', 'complete', 'done', 'closed')"
        if "status" in task_columns
        else "1 = 1"
    )
    project_join = ""
    project_filter = "1 = 1"
    if "project_id" in task_columns and "project_id" in project_columns:
        project_join = "JOIN project p ON p.project_id = t.project_id"
        project_filters = []
        if "start_date" in project_columns:
            project_filters.append("p.start_date IS NOT NULL")
        if "status" in project_columns:
            project_filters.append(
                "COALESCE(LOWER(p.status::text), '') NOT IN "
                "('archived', 'completed', 'complete', 'done', 'closed')"
            )
        if "closed_at" in project_columns:
            project_filters.append("p.closed_at IS NULL")
        if project_filters:
            project_filter = " AND ".join(project_filters)
    cur.execute(
        f"""
        SELECT t.task_id,
               {task_name_expr} AS task_name,
               {estimated_expr} AS estimated_hours,
               {duration_expr} AS duration_days,
               {progress_expr} AS progress_percent,
               {deadline_expr} AS deadline
        FROM employee_task et
        JOIN task t ON t.task_id = et.task_id
        {project_join}
        WHERE et.{employee_link}::text = %s
          AND {active_filter}
          AND {project_filter}
        """,
        (str(employee_id),),
    )

    total_daily_workload = 0.0
    task_breakdown = []
    for task_id, task_name, estimated_hours, duration_days, progress_percent, deadline in cur.fetchall():
        try:
            duration = max(1.0, float(duration_days or 1))
        except (TypeError, ValueError):
            duration = 1.0
        try:
            hours = float(estimated_hours) if estimated_hours is not None else duration * 8.0
        except (TypeError, ValueError):
            hours = duration * 8.0
        try:
            progress = min(100.0, max(0.0, float(progress_percent or 0)))
        except (TypeError, ValueError):
            progress = 0.0

        remaining_fraction = 1.0 - progress / 100.0
        remaining_hours = max(0.0, hours) * remaining_fraction
        if _as_date(deadline) is None:
            # A missing deadline does not mean all remaining work is due today.
            # Use the remaining portion of the planned task duration instead.
            days_left = max(1, ceil(duration * remaining_fraction))
        else:
            days_left = working_days_left(deadline, today=today)
        daily_hours_needed = remaining_hours / days_left
        total_daily_workload += daily_hours_needed
        task_breakdown.append(
            {
                "task_id": task_id,
                "task_name": task_name or "Untitled task",
                "estimated_hours": round(hours, 2),
                "estimate_source": (
                    "estimated_hours" if estimated_hours is not None else "duration_days"
                ),
                "duration_days": round(duration, 2),
                "progress_percent": round(progress, 2),
                "remaining_hours": round(remaining_hours, 2),
                "working_days_left": days_left,
                "daily_hours_needed": round(daily_hours_needed, 2),
                "deadline": deadline.isoformat() if hasattr(deadline, "isoformat") else deadline,
            }
        )

    rounded_workload = round(total_daily_workload, 2)
    status = workload_status(rounded_workload)
    return {
        "total_daily_workload": rounded_workload,
        "required_daily_hours": rounded_workload,
        "status": status,
        "busy_status": status,
        "tasks": task_breakdown,
    }
