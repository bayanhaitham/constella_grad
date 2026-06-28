from __future__ import annotations

from typing import Optional, Any, Dict, List
from datetime import datetime, timedelta
from email.message import EmailMessage
from math import ceil
import os
import smtplib

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.common_imports import HumanMessage, PdfReader, json
from app.db import get_connection, release_connection
from app.dw import refresh_dw_safely
from app.permissions import (
    can_view_task_record,
    ensure_project_access,
    ensure_project_management_access,
    ensure_project_team_access,
    ensure_task_move_access,
    fetch_current_employee,
    get_accessible_project_ids,
    get_role_name_select_expression,
    get_task_assignable_employee_ids,
    is_project_manager,
    is_project_manager_role,
)
from app.alert_agent import advance_ready_tasks, run_deadline_alert_agent, schedule_deadline_alert_agent
from app.auth_guard import get_current_user
from app.learning_path_node import learning_path_node
from app.project_analyzer_node import (
    ProjectAnalyzerRateLimitError,
    ProjectAnalysisOutput,
    project_analyzer_node,
)
from app.project_completion import (
    close_project as close_project_workflow,
    reopen_project as reopen_project_workflow,
    update_project_completion_state,
)
from app.project_report import (
    build_project_report,
    load_latest_project_report,
    save_project_report,
)
from app.task_utils import (
    calculate_employee_workload,
    get_table_columns as _get_table_columns,
    get_task_name_column as _get_task_name_column,
    get_project_name_column as _get_project_name_column,
    get_employee_link_column as _get_employee_link_column,
)
from app.team_builder_node import team_builder_node
from app.skill_matching import upsert_task_skill_vectors


router = APIRouter(prefix="/projects", tags=["projects"])

MAX_PDF_CHARS = 8000
TASK_HOURS_PER_DAY = int(os.getenv("TASK_HOURS_PER_DAY", "8"))
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", 587))
SMTP_USERNAME = os.getenv("SMTP_USERNAME", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM_EMAIL = os.getenv("SMTP_FROM_EMAIL", SMTP_USERNAME)
SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").lower() in ("1", "true", "yes")
PROJECT_COMPLETED_STATUSES = {"completed", "complete", "done", "closed"}
PROJECT_ARCHIVED_STATUS = "archived"
WORKLOAD_DAILY_HOUR_LIMIT = 8.0


def _status_key(value: Any) -> str:
    return str(value or "").strip().replace("_", " ").lower()


def _resolve_task_duration(task: Dict[str, Any]) -> int:
    duration = task.get("duration_days")
    if duration is None:
        estimated = task.get("estimated_hours")
        if estimated is not None:
            try:
                duration = max(1, int((float(estimated) + TASK_HOURS_PER_DAY - 1) // TASK_HOURS_PER_DAY))
            except Exception:
                duration = 1
        else:
            duration = 1
    try:
        return max(1, int(duration))
    except Exception:
        return 1


class TeamBuildRequest(BaseModel):
    project_name: str = Field(..., min_length=1)
    analysis: Dict[str, Any] = Field(default_factory=dict)
    num_employees: int = Field(3, ge=1, le=50)


class TeamAssignmentInput(BaseModel):
    task_name: str = Field(..., min_length=1)
    skills_match: List[str] = Field(default_factory=list)
    missing_skills: List[str] = Field(default_factory=list)
    semantic_match_score: float = 0.0


class TeamMemberInput(BaseModel):
    employee_id: Optional[str] = None
    employee_email: Optional[str] = None
    employee_filename: Optional[str] = None
    assignments: List[TeamAssignmentInput] = Field(default_factory=list)


class TeamSaveRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    team: List[TeamMemberInput] = Field(default_factory=list)
    unassigned_tasks: List[str] = Field(default_factory=list)
    num_employees: Optional[int] = None


class LearningPathAssignmentInput(BaseModel):
    task_name: Optional[str] = None
    missing_skills: List[str] = Field(default_factory=list)


class LearningPathTeamMemberInput(BaseModel):
    employee_id: str = Field(..., min_length=1)
    employee_email: Optional[str] = None
    employee_filename: Optional[str] = None
    assignments: List[LearningPathAssignmentInput] = Field(default_factory=list)


class SendLearningPathsRequest(BaseModel):
    team: List[LearningPathTeamMemberInput] = Field(default_factory=list)


class NotificationReadRequest(BaseModel):
    notification_id: int = Field(..., ge=1)


class AlertRunRequest(BaseModel):
    project_id: Optional[int] = Field(None, ge=1)
    due_soon_days: int = Field(3, ge=1, le=30)


class AlertResolveRequest(BaseModel):
    alert_id: int = Field(..., ge=1)
    resolution_note: Optional[str] = Field(None, max_length=2000)
    resolutionNote: Optional[str] = Field(None, max_length=2000)
    next_status: Optional[str] = Field(None, max_length=50)
    nextStatus: Optional[str] = Field(None, max_length=50)


class AlertResolveBody(BaseModel):
    resolution_note: Optional[str] = Field(None, max_length=2000)
    resolutionNote: Optional[str] = Field(None, max_length=2000)
    next_status: Optional[str] = Field(None, max_length=50)
    nextStatus: Optional[str] = Field(None, max_length=50)


class ProjectTaskInput(BaseModel):
    id: Optional[Any] = None
    task_id: Optional[Any] = None
    name: str = Field(..., min_length=1, max_length=150)
    description: Optional[str] = ""
    depends_on: Optional[List[str]] = None
    skills: Optional[List[str]] = None
    status: Optional[str] = None
    category: Optional[str] = None
    tag: Optional[str] = None
    progress: Optional[int] = Field(None, ge=0, le=100)
    assigned_to: Optional[str] = None
    assignedTo: Optional[str] = None
    assigneeIds: Optional[List[str]] = None
    memberIds: Optional[List[str]] = None
    start_days_from_kickoff: int = Field(0, ge=0)
    duration_days: int = Field(1, ge=1)
    estimated_hours: Optional[float] = Field(None, ge=0.5, le=10000)


class ProjectSaveRequest(BaseModel):
    project_id: Optional[int] = None
    name: str = Field(..., min_length=1)
    description: Optional[str] = ""
    budget: Optional[float] = None
    requested_team_size: Optional[int] = Field(None, ge=1, le=50)
    tasks: Optional[List[ProjectTaskInput]] = None


class ProjectStartRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    duration_days: Optional[int] = Field(None, ge=1, le=3650)


class ProjectStatusUpdateRequest(BaseModel):
    status: str = Field(..., min_length=1, max_length=40)


class TaskStatusUpdateRequest(BaseModel):
    status: str = Field(..., min_length=1, max_length=40)


class ProjectCloseRequest(BaseModel):
    summary: Optional[str] = Field(None, max_length=5000)
    close_summary: Optional[str] = Field(None, max_length=5000)
    retrospective_note: Optional[str] = Field(None, max_length=5000)


TASK_STATUS_ALIASES = {
    "": "Not Started",
    "not started": "Not Started",
    "not_started": "Not Started",
    "todo": "Not Started",
    "to do": "Not Started",
    "to_do": "Not Started",
    "pending": "Not Started",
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


def _normalize_task_status(status_value: str) -> str:
    normalized = str(status_value or "").strip().replace("_", " ").lower()
    status_label = TASK_STATUS_ALIASES.get(normalized)
    if not status_label:
        allowed = ", ".join(sorted(set(TASK_STATUS_ALIASES.values())))
        raise HTTPException(
            status_code=400,
            detail=f"Invalid task status. Allowed values: {allowed}.",
        )
    return status_label


def _is_completed_task_status(status_value: str) -> bool:
    return str(status_value or "").strip().lower() in {"completed", "complete", "done", "closed"}


def _task_status_progress_hint(status_value: str) -> int:
    normalized = str(status_value or "").strip().lower()
    if normalized in {"completed", "complete", "done"}:
        return 100
    if normalized in {"review", "in review", "qa"}:
        return 80
    if normalized in {"in progress", "in_progress", "doing"}:
        return 55
    if normalized == "blocked":
        return 35
    if normalized in {"delayed", "delay"}:
        return 45
    return 10


def _task_status_requires_completed_dependencies(status_value: Any) -> bool:
    normalized = str(status_value or "").strip().replace("_", " ").lower()
    return normalized in {"in progress", "review", "completed", "complete", "done", "closed"}


def _load_incomplete_task_dependencies(cur, task_id: int) -> List[Dict[str, Any]]:
    dependency_columns = _get_table_columns(cur, "task_dependency")
    if not {"task_id", "depends_on_task_id"}.issubset(dependency_columns):
        return []

    task_columns = _get_table_columns(cur, "task")
    if "task_id" not in task_columns or "status" not in task_columns:
        return []

    task_name_col = _get_task_name_column(task_columns)
    name_expr = f"dt.{task_name_col}" if task_name_col else "dt.task_id::text"
    cur.execute(
        f"""
        SELECT td.depends_on_task_id, {name_expr} AS dependency_name, dt.status
        FROM task_dependency td
        JOIN task dt ON dt.task_id = td.depends_on_task_id
        WHERE td.task_id = %s
          AND COALESCE(LOWER(REPLACE(dt.status::text, '_', ' ')), '') NOT IN
              ('completed', 'complete', 'done', 'closed')
        ORDER BY dependency_name
        """,
        (task_id,),
    )
    return [
        {
            "task_id": int(dep_id),
            "task_name": dep_name or f"Task {dep_id}",
            "status": _normalize_task_status(dep_status),
        }
        for dep_id, dep_name, dep_status in cur.fetchall()
    ]


def _normalize_task_progress(progress_value: Any, normalized_status: str) -> int:
    try:
        progress = int(progress_value)
    except Exception:
        progress = 100 if _is_completed_task_status(normalized_status) else 0
    return max(0, min(100, progress))


def _extract_task_assignee_ids(task: Any) -> List[str]:
    values: List[str] = []
    seen = set()
    for field in ("assigned_to", "assignedTo"):
        raw = getattr(task, field, None)
        text = str(raw or "").strip()
        if text and text not in seen:
            seen.add(text)
            values.append(text)

    for field in ("assigneeIds", "memberIds"):
        raw_values = getattr(task, field, None) or []
        for raw in raw_values:
            text = str(raw or "").strip()
            if text and text not in seen:
                seen.add(text)
                values.append(text)
    return values


# _get_table_columns, _get_task_name_column, _get_project_name_column,
# _get_employee_link_column are imported from app.task_utils above.


def _get_project_budget_column(project_columns) -> Optional[str]:
    if "planned_budget" in project_columns:
        return "planned_budget"
    if "budget" in project_columns:
        return "budget"
    return None


def _project_select_clause(project_columns) -> str:
    project_name_col = _get_project_name_column(project_columns)
    project_budget_col = _get_project_budget_column(project_columns)
    if "project_id" not in project_columns or not project_name_col:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})

    return ", ".join(
        [
            "project_id",
            f"{project_name_col} AS name",
            "description" if "description" in project_columns else "NULL AS description",
            f"{project_budget_col} AS budget" if project_budget_col else "NULL AS budget",
            "start_date" if "start_date" in project_columns else "NULL AS start_date",
            "end_date" if "end_date" in project_columns else "NULL AS end_date",
            "deadline" if "deadline" in project_columns else "NULL AS deadline",
            "manager_id" if "manager_id" in project_columns else "NULL AS manager_id",
            "status" if "status" in project_columns else "NULL AS status",
            "completed_at" if "completed_at" in project_columns else "NULL AS completed_at",
            "closed_at" if "closed_at" in project_columns else "NULL AS closed_at",
            "close_summary" if "close_summary" in project_columns else "NULL AS close_summary",
            (
                "requested_team_size"
                if "requested_team_size" in project_columns
                else "NULL AS requested_team_size"
            ),
        ]
    )


def _ensure_project_requested_team_size_column(cur) -> List[str]:
    cur.execute(
        "ALTER TABLE project ADD COLUMN IF NOT EXISTS requested_team_size INTEGER"
    )
    return _get_table_columns(cur, "project")


def _current_employee_identifiers(cur, user) -> List[str]:
    """Return all DB employee identifiers that may represent the current user."""
    identifiers: List[str] = []

    def add_identifier(value: Any) -> None:
        if value is None:
            return
        text = str(value).strip()
        if text and text not in identifiers:
            identifiers.append(text)

    add_identifier(user.get("id"))
    email = str(user.get("email") or "").strip()
    employee_columns = _get_table_columns(cur, "employee")
    selectable = [
        column for column in ("id", "employee_id") if column in employee_columns
    ]
    if not selectable:
        return identifiers

    where_parts = []
    params: List[Any] = []
    if email and "email" in employee_columns:
        where_parts.append("email = %s")
        params.append(email)
    if user.get("id"):
        if "id" in employee_columns:
            where_parts.append("id::text = %s")
            params.append(str(user.get("id")))
        if "employee_id" in employee_columns:
            where_parts.append("employee_id::text = %s")
            params.append(str(user.get("id")))

    if not where_parts:
        return identifiers

    cur.execute(
        f"""
        SELECT {", ".join(selectable)}
        FROM employee
        WHERE {" OR ".join(where_parts)}
        LIMIT 1
        """,
        params,
    )
    row = cur.fetchone()
    if row:
        for value in row:
            add_identifier(value)
    return identifiers


def _find_project_member_table(cur):
    """Find a project-member join table that stores employee IDs."""
    candidate_tables = [
        "project_employee",
        "project_team",
        "project_member",
        "project_stakeholder",
    ]
    employee_columns = ("employee_id", "emp_id", "member_id")
    for table in candidate_tables:
        columns = _get_table_columns(cur, table)
        if not columns or "project_id" not in columns:
            continue
        for emp_col in employee_columns:
            if emp_col in columns:
                return table, emp_col
    return None, None


def _compute_task_start(project_start, start_offset):
    if not project_start:
        return None
    safe_start = max(0, int(start_offset or 0))
    cursor = project_start.date() if isinstance(project_start, datetime) else project_start
    while cursor.weekday() >= 5:
        cursor += timedelta(days=1)

    working_days_to_advance = safe_start
    while working_days_to_advance > 0:
        cursor += timedelta(days=1)
        if cursor.weekday() < 5:
            working_days_to_advance -= 1

    if isinstance(project_start, datetime):
        return datetime.combine(cursor, project_start.timetz())
    return cursor


def _compute_task_deadline(project_start, start_offset, duration_days):
    task_start = _compute_task_start(project_start, start_offset)
    if not task_start:
        return None
    safe_duration = max(1, int(duration_days or 1))
    cursor = task_start
    working_days_to_advance = safe_duration - 1
    while working_days_to_advance > 0:
        cursor += timedelta(days=1)
        if cursor.weekday() < 5:
            working_days_to_advance -= 1
    return cursor


def _refresh_task_deadlines_for_project(cur, project_id: int, project_start) -> int:
    """Set task deadlines from the project start and each task's timeline offset."""
    if not project_start:
        return 0

    task_columns = _get_table_columns(cur, "task")
    if "task_id" not in task_columns or "project_id" not in task_columns or "deadline" not in task_columns:
        return 0

    select_cols = ["task_id"]
    if "start_days_from_kickoff" in task_columns:
        select_cols.append("start_days_from_kickoff")
    else:
        select_cols.append("0 AS start_days_from_kickoff")
    if "duration_days" in task_columns:
        select_cols.append("duration_days")
    elif "estimated_hours" in task_columns:
        select_cols.append("estimated_hours")
    else:
        select_cols.append("1 AS duration_days")

    cur.execute(
        f"""
        SELECT {", ".join(select_cols)}
        FROM task
        WHERE project_id = %s
        """,
        (project_id,),
    )
    cols = [desc[0] for desc in cur.description]
    updated_count = 0
    for row in cur.fetchall():
        task = dict(zip(cols, row))
        if "duration_days" in task:
            duration_days = task.get("duration_days")
        else:
            duration_days = _resolve_task_duration(task)
        deadline = _compute_task_deadline(
            project_start,
            task.get("start_days_from_kickoff", 0),
            duration_days,
        )
        update_data = {"deadline": deadline}
        if "start_date" in task_columns:
            update_data["start_date"] = _compute_task_start(
                project_start, task.get("start_days_from_kickoff", 0)
            )
        set_clause = ", ".join(f"{column} = %s" for column in update_data)
        cur.execute(
            f"UPDATE task SET {set_clause} WHERE task_id = %s",
            list(update_data.values()) + [task["task_id"]],
        )
        updated_count += cur.rowcount or 0
    return updated_count


def _calculate_project_duration_days(cur, project_id: int, fallback_days: Optional[int] = None) -> int:
    task_columns = _get_table_columns(cur, "task")
    if "project_id" not in task_columns:
        return max(1, int(fallback_days or 1))

    select_cols = []
    if "start_days_from_kickoff" in task_columns:
        select_cols.append("start_days_from_kickoff")
    else:
        select_cols.append("0 AS start_days_from_kickoff")
    if "duration_days" in task_columns:
        select_cols.append("duration_days")
    elif "estimated_hours" in task_columns:
        select_cols.append("estimated_hours")
    else:
        select_cols.append("1 AS duration_days")

    cur.execute(
        f"""
        SELECT {", ".join(select_cols)}
        FROM task
        WHERE project_id = %s
        """,
        (project_id,),
    )
    cols = [desc[0] for desc in cur.description]
    max_end = 0
    for row in cur.fetchall():
        task = dict(zip(cols, row))
        try:
            start_offset = max(0, int(task.get("start_days_from_kickoff") or 0))
        except Exception:
            start_offset = 0
        duration_days = (
            task.get("duration_days")
            if "duration_days" in task
            else _resolve_task_duration(task)
        )
        try:
            duration_days = max(1, int(duration_days or 1))
        except Exception:
            duration_days = 1
        max_end = max(max_end, start_offset + duration_days)

    if max_end > 0:
        return max_end
    return max(1, int(fallback_days or 1))


def _get_project_team_assignment_counts(cur, project_id: int) -> Dict[str, int]:
    task_columns = _get_table_columns(cur, "task")
    if "task_id" not in task_columns or "project_id" not in task_columns:
        return {"task_count": 0, "assigned_task_count": 0, "assignment_count": 0}

    cur.execute("SELECT task_id FROM task WHERE project_id = %s", (project_id,))
    task_ids = [row[0] for row in cur.fetchall()]
    if not task_ids:
        return {"task_count": 0, "assigned_task_count": 0, "assignment_count": 0}

    employee_task_columns = _get_table_columns(cur, "employee_task")
    employee_task_employee_col = _get_employee_link_column(employee_task_columns)
    if "task_id" not in employee_task_columns or not employee_task_employee_col:
        return {
            "task_count": len(task_ids),
            "assigned_task_count": 0,
            "assignment_count": 0,
        }

    cur.execute(
        f"""
        SELECT task_id, COUNT(DISTINCT {employee_task_employee_col})
        FROM employee_task
        WHERE task_id = ANY(%s)
        GROUP BY task_id
        """,
        (task_ids,),
    )
    assignment_counts = {
        int(task_id): int(count or 0)
        for task_id, count in cur.fetchall()
        if task_id is not None
    }
    return {
        "task_count": len(task_ids),
        "assigned_task_count": sum(1 for task_id in task_ids if assignment_counts.get(int(task_id), 0) > 0),
        "assignment_count": sum(assignment_counts.values()),
    }


def _project_start_capacity_conflicts(cur, project_id: int) -> List[Dict[str, Any]]:
    task_columns = _get_table_columns(cur, "task")
    employee_task_columns = _get_table_columns(cur, "employee_task")
    employee_link = _get_employee_link_column(employee_task_columns)
    if (
        "task_id" not in task_columns
        or "project_id" not in task_columns
        or "task_id" not in employee_task_columns
        or not employee_link
    ):
        return []

    task_name_col = _get_task_name_column(task_columns)
    task_name_expr = f"t.{task_name_col}" if task_name_col else "NULL"
    estimated_expr = "t.estimated_hours" if "estimated_hours" in task_columns else "NULL"
    duration_expr = "t.duration_days" if "duration_days" in task_columns else "NULL"
    progress_expr = "t.progress_percent" if "progress_percent" in task_columns else "0"
    start_expr = "t.start_days_from_kickoff" if "start_days_from_kickoff" in task_columns else "0"

    project_start = None
    project_columns = _get_table_columns(cur, "project")
    if "project_id" in project_columns and "start_date" in project_columns:
        cur.execute("SELECT start_date FROM project WHERE project_id = %s", (project_id,))
        row = cur.fetchone()
        project_start = row[0] if row else None

    employee_columns = _get_table_columns(cur, "employee")
    employee_join = ""
    employee_name_expr = "NULL"
    employee_email_expr = "NULL"
    if "employee_id" in employee_columns:
        employee_join = f"LEFT JOIN employee e ON e.employee_id::text = et.{employee_link}::text"
        employee_name_expr = "e.full_name" if "full_name" in employee_columns else "NULL"
        employee_email_expr = "e.email" if "email" in employee_columns else "NULL"

    cur.execute(
        f"""
        SELECT et.{employee_link}::text AS employee_id,
               {employee_name_expr} AS employee_name,
               {employee_email_expr} AS employee_email,
               t.task_id,
               {task_name_expr} AS task_name,
               {estimated_expr} AS estimated_hours,
               {duration_expr} AS duration_days,
               {progress_expr} AS progress_percent,
               {start_expr} AS start_offset
        FROM employee_task et
        JOIN task t ON t.task_id = et.task_id
        {employee_join}
        WHERE t.project_id = %s
        ORDER BY et.{employee_link}::text, COALESCE({start_expr}, 0), t.task_id
        """,
        (project_id,),
    )

    planned_by_employee: Dict[str, Dict[str, Any]] = {}
    for (
        employee_id,
        employee_name,
        employee_email,
        task_id,
        task_name,
        estimated_hours,
        duration_days,
        progress_percent,
        start_offset,
    ) in cur.fetchall():
        employee_key = str(employee_id or "").strip()
        if not employee_key:
            continue
        try:
            duration = max(1, int(duration_days or 0))
        except Exception:
            duration = 1
        try:
            hours = float(estimated_hours) if estimated_hours is not None else float(duration * TASK_HOURS_PER_DAY)
        except Exception:
            hours = float(duration * TASK_HOURS_PER_DAY)
        try:
            progress = min(100.0, max(0.0, float(progress_percent or 0)))
        except Exception:
            progress = 0.0
        try:
            start_day = max(0, int(start_offset or 0))
        except Exception:
            start_day = 0

        remaining_hours = max(0.0, hours) * (1.0 - progress / 100.0)
        daily_hours = remaining_hours / duration if duration else remaining_hours
        item = planned_by_employee.setdefault(
            employee_key,
            {
                "employee_id": employee_key,
                "employee_name": employee_name or employee_email or employee_key,
                "employee_email": employee_email or "",
                "daily_hours_by_day": {},
                "tasks": [],
            },
        )
        for day in range(start_day, start_day + duration):
            item["daily_hours_by_day"][day] = item["daily_hours_by_day"].get(day, 0.0) + daily_hours
        item["tasks"].append(
            {
                "task_id": int(task_id),
                "task_name": task_name or f"Task {task_id}",
                "daily_hours": round(daily_hours, 2),
                "start_day": start_day,
                "duration_days": duration,
            }
        )

    conflicts = []
    for employee_id, item in planned_by_employee.items():
        active_workload = calculate_employee_workload(cur, employee_id)
        current_daily_hours = float(active_workload.get("required_daily_hours") or 0.0)
        planned_peak_hours = max(item["daily_hours_by_day"].values() or [0.0])
        projected_daily_hours = current_daily_hours + planned_peak_hours
        if project_start:
            daily_loads: Dict[Any, float] = {}
            for daily in active_workload.get("daily_loads") or []:
                day = daily.get("date") if isinstance(daily, dict) else None
                if not day:
                    continue
                daily_loads[day] = daily_loads.get(day, 0.0) + float(daily.get("hours") or 0.0)
            for relative_day, hours in item["daily_hours_by_day"].items():
                actual_day = project_start + timedelta(days=int(relative_day))
                if hasattr(actual_day, "date"):
                    actual_day = actual_day.date()
                key = actual_day.isoformat() if hasattr(actual_day, "isoformat") else str(actual_day)
                daily_loads[key] = daily_loads.get(key, 0.0) + float(hours or 0.0)
            projected_daily_hours = round(max(daily_loads.values() or [0.0]), 2)
        if projected_daily_hours <= WORKLOAD_DAILY_HOUR_LIMIT:
            continue
        conflicts.append(
            {
                "employee_id": employee_id,
                "employee_name": item["employee_name"],
                "employee_email": item["employee_email"],
                "current_daily_hours": round(current_daily_hours, 2),
                "planned_project_peak_hours": round(planned_peak_hours, 2),
                "projected_daily_hours": round(projected_daily_hours, 2),
                "limit_daily_hours": WORKLOAD_DAILY_HOUR_LIMIT,
                "tasks": item["tasks"],
            }
        )
    return sorted(conflicts, key=lambda item: (-item["projected_daily_hours"], item["employee_name"]))


def _serialize_date(value):
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _serialize_task_value(value):
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _notification_row_to_dict(row: Any) -> Dict[str, Any]:
    notification_id, employee_id, notif_type, title, is_read, created_at = row
    is_resolution_notice = str(notif_type or "") == "alert_resolved"
    return {
        "id": notification_id,
        "employee_id": str(employee_id),
        "type": notif_type,
        "title": title,
        "is_read": True if is_resolution_notice else bool(is_read),
        "created_at": _serialize_date(created_at),
    }


def _alert_row_to_dict(row: Any) -> Dict[str, Any]:
    if isinstance(row, dict):
        alert_id = row.get("alert_id")
        task_id = row.get("task_id")
        project_id = row.get("project_id")
        message = row.get("message")
        alert_type = row.get("alert_type")
        alert_date = row.get("alert_date")
        severity = row.get("severity")
        employee_id = row.get("employee_id")
        alert_status = row.get("status")
        resolved_at = row.get("resolved_at")
        resolved_by = row.get("resolved_by")
        resolution_note = row.get("resolution_note")
        resolved_by_name = row.get("resolved_by_name")
        project_name = row.get("project_name")
        task_name = row.get("task_name")
        employee_name = row.get("employee_name")
        if "is_resolved" in row:
            is_resolved = row.get("is_resolved", False)
        else:
            status_value = str(alert_status or "").strip().lower()
            is_resolved = bool(resolved_at) or status_value in {"resolved", "closed"}
    else:
        (
            alert_id,
            task_id,
            project_id,
            message,
            alert_type,
            alert_date,
            severity,
            employee_id,
            is_resolved,
        ) = row
        alert_status = "resolved" if is_resolved else "open"
        resolved_at = None
        resolved_by = None
        resolved_by_name = None
        resolution_note = None
        project_name = None
        task_name = None
        employee_name = None

    related_project = (
        {"id": int(project_id), "name": project_name or f"Project {project_id}"}
        if project_id is not None
        else None
    )
    return {
        "alert_id": row.get("alert_id") if isinstance(row, dict) else int(alert_id),
        "task_id": row.get("task_id") if isinstance(row, dict) else (int(task_id) if task_id is not None else None),
        "project_id": row.get("project_id") if isinstance(row, dict) else (int(project_id) if project_id is not None else None),
        "message": message or "",
        "alert_type": alert_type or "",
        "alert_date": _serialize_date(alert_date),
        "severity": severity or "medium",
        "employee_id": str(employee_id) if employee_id is not None else None,
        "employee_name": employee_name or "",
        "status": alert_status or ("resolved" if is_resolved else "open"),
        "is_resolved": bool(is_resolved),
        "resolution_note": resolution_note or "",
        "resolved_by": str(resolved_by) if resolved_by is not None else None,
        "resolved_by_name": resolved_by_name or "",
        "resolved_at": _serialize_date(resolved_at),
        "project_name": project_name or "",
        "task_name": task_name or "",
        "related_project": {
            "id": int(project_id),
            "name": project_name or f"Project {project_id}",
        }
        if project_id is not None
        else None,
        "related_task": {
            "id": int(task_id),
            "name": task_name or f"Task {task_id}",
        }
        if task_id is not None
        else None,
    }


def _get_resolution_note(payload: Any) -> Optional[str]:
    if payload is None:
        return None
    value = getattr(payload, "resolution_note", None)
    if value is None:
        value = getattr(payload, "resolutionNote", None)
    if value is None:
        return None
    return str(value).strip()


def _get_next_status(payload: Any) -> Optional[str]:
    if payload is None:
        return None
    value = getattr(payload, "next_status", None)
    if value is None:
        value = getattr(payload, "nextStatus", None)
    if value is None:
        return None
    return str(value).strip() or None


def _ensure_alert_resolution_columns(cur, alert_columns: set[str]) -> set[str]:
    required_columns = {
        "status": "ALTER TABLE alert ADD COLUMN IF NOT EXISTS status VARCHAR DEFAULT 'open'",
        "resolved_at": "ALTER TABLE alert ADD COLUMN IF NOT EXISTS resolved_at TIMESTAMP NULL",
        "resolved_by": "ALTER TABLE alert ADD COLUMN IF NOT EXISTS resolved_by TEXT NULL",
        "resolution_note": "ALTER TABLE alert ADD COLUMN IF NOT EXISTS resolution_note TEXT NULL",
    }
    for column, statement in required_columns.items():
        if column not in alert_columns:
            cur.execute(statement)
            alert_columns.add(column)
    return alert_columns


def _build_alert_query_parts(cur, alert_columns: set[str]) -> Dict[str, Any]:
    task_columns = _get_table_columns(cur, "task")
    project_columns = _get_table_columns(cur, "project")
    task_name_col = _get_task_name_column(task_columns)
    project_name_col = _get_project_name_column(project_columns)

    joins: List[str] = []
    task_join = "task_id" in alert_columns and "task_id" in task_columns
    if task_join:
        joins.append("LEFT JOIN task t ON t.task_id = a.task_id")

    project_ref = None
    if "project_id" in alert_columns and task_join and "project_id" in task_columns:
        project_ref = "COALESCE(a.project_id, t.project_id)"
    elif "project_id" in alert_columns:
        project_ref = "a.project_id"
    elif task_join and "project_id" in task_columns:
        project_ref = "t.project_id"

    project_join = bool(project_ref and "project_id" in project_columns)
    if project_join:
        joins.append(f"LEFT JOIN project p ON p.project_id = {project_ref}")

    employee_columns = _get_table_columns(cur, "employee")
    employee_id_col = None
    if "employee_id" in employee_columns:
        employee_id_col = "employee_id"
    elif "id" in employee_columns:
        employee_id_col = "id"

    employee_join = "employee_id" in alert_columns and employee_id_col is not None
    if employee_join:
        joins.append(f"LEFT JOIN employee e ON e.{employee_id_col}::text = a.employee_id::text")

    resolver_join = "resolved_by" in alert_columns and employee_id_col is not None
    if resolver_join:
        joins.append(f"LEFT JOIN employee resolver ON resolver.{employee_id_col}::text = a.resolved_by::text")

    select_exprs: List[str] = []
    for column in (
        "alert_id",
        "message",
        "alert_type",
        "alert_date",
        "severity",
        "employee_id",
        "is_resolved",
        "status",
        "resolved_at",
        "resolved_by",
        "resolution_note",
    ):
        if column in alert_columns:
            if column in {"alert_type", "severity", "status", "resolved_by"}:
                select_exprs.append(f"a.{column}::text AS {column}")
            else:
                select_exprs.append(f"a.{column}")

    if "task_id" in alert_columns:
        select_exprs.append("a.task_id")
    else:
        select_exprs.append("NULL::integer AS task_id")

    if project_ref:
        select_exprs.append(f"{project_ref} AS project_id")
    else:
        select_exprs.append("NULL::integer AS project_id")

    if project_join and project_name_col:
        select_exprs.append(f"p.{project_name_col} AS project_name")
    else:
        select_exprs.append("NULL::text AS project_name")

    if task_join and task_name_col:
        select_exprs.append(f"t.{task_name_col} AS task_name")
    else:
        select_exprs.append("NULL::text AS task_name")

    if employee_join and "full_name" in employee_columns:
        select_exprs.append("e.full_name AS employee_name")
    elif employee_join and "name" in employee_columns:
        select_exprs.append("e.name AS employee_name")
    else:
        select_exprs.append("NULL::text AS employee_name")

    if resolver_join and "full_name" in employee_columns:
        select_exprs.append("resolver.full_name AS resolved_by_name")
    elif resolver_join and "name" in employee_columns:
        select_exprs.append("resolver.name AS resolved_by_name")
    else:
        select_exprs.append("NULL::text AS resolved_by_name")

    return {
        "select": ", ".join(select_exprs),
        "joins": "\n".join(joins),
        "project_ref": project_ref,
        "project_join": project_join,
        "task_join": task_join,
        "task_columns": task_columns,
        "project_columns": project_columns,
    }


def _active_project_alert_condition(project_columns: set[str]) -> Optional[str]:
    conditions = []
    if "status" in project_columns:
        conditions.append(
            "COALESCE(LOWER(p.status::text), 'active') NOT IN "
            "('completed', 'complete', 'done', 'closed', 'cancelled', 'canceled')"
        )
    if "closed_at" in project_columns:
        conditions.append("p.closed_at IS NULL")
    if not conditions:
        return None
    return " AND ".join(conditions)


def _fetch_alert_row(
    cur,
    alert_id: int,
    alert_columns: Optional[set[str]] = None,
) -> Optional[Dict[str, Any]]:
    alert_columns = alert_columns or _get_table_columns(cur, "alert")
    if "alert_id" not in alert_columns:
        return None
    parts = _build_alert_query_parts(cur, alert_columns)
    cur.execute(
        f"""
        SELECT {parts["select"]}
        FROM alert a
        {parts["joins"]}
        WHERE a.alert_id = %s
        LIMIT 1
        """,
        (alert_id,),
    )
    row = cur.fetchone()
    if not row:
        return None
    cols = [desc[0] for desc in cur.description]
    row_dict = dict(zip(cols, row))
    if "is_resolved" not in row_dict:
        status_value = str(row_dict.get("status") or "").strip().lower()
        row_dict["is_resolved"] = bool(row_dict.get("resolved_at")) or status_value in {"resolved", "closed"}
    return row_dict


def _unresolved_alert_condition(alert_columns: set[str]) -> Optional[str]:
    if "is_resolved" in alert_columns:
        return "COALESCE(a.is_resolved, FALSE) = FALSE"
    if "status" in alert_columns:
        return "COALESCE(LOWER(a.status::text), 'open') NOT IN ('resolved', 'closed')"
    if "resolved_at" in alert_columns:
        return "a.resolved_at IS NULL"
    return None


def _send_learning_path_email(
    recipient_email: str,
    employee_name: str,
    focus_skill: str,
    learning_plan: List[str],
) -> None:
    if not SMTP_HOST or not SMTP_FROM_EMAIL:
        raise HTTPException(status_code=500, detail="SMTP is not configured.")

    steps_html = "".join(f"<li>{step}</li>" for step in learning_plan)
    steps_text = "\n".join(f"{index}. {step}" for index, step in enumerate(learning_plan, start=1))

    msg = EmailMessage()
    msg["Subject"] = f"Constella | Your {focus_skill} Learning Path"
    msg["From"] = SMTP_FROM_EMAIL
    msg["To"] = recipient_email
    msg.set_content(
        f"Hello {employee_name},\n\n"
        f"Your personalized learning path for {focus_skill} is ready.\n\n"
        f"{steps_text}\n\n"
        "Constella Team"
    )
    msg.add_alternative(
        f"""
        <!doctype html>
        <html>
          <body style="margin:0;padding:24px;background:#f5f7fb;font-family:Arial,sans-serif;color:#111827;">
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
              <tr>
                <td align="center">
                  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:620px;background:#ffffff;border:1px solid #e5e7eb;border-radius:12px;overflow:hidden;">
                    <tr>
                      <td style="padding:24px;">
                        <p style="margin:0 0 8px 0;color:#6b7280;font-size:12px;letter-spacing:.08em;text-transform:uppercase;">Constella</p>
                        <h1 style="margin:0 0 12px 0;font-size:24px;color:#111827;">Your {focus_skill} Learning Path</h1>
                        <p style="margin:0 0 16px 0;font-size:15px;color:#374151;">Hello {employee_name}, here is your personalized learning path for {focus_skill}.</p>
                        <ol style="margin:0;padding-left:20px;color:#111827;line-height:1.7;">{steps_html}</ol>
                      </td>
                    </tr>
                  </table>
                </td>
              </tr>
            </table>
          </body>
        </html>
        """,
        subtype="html",
    )

    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as server:
            if SMTP_USE_TLS:
                server.starttls()
            if SMTP_USERNAME and SMTP_PASSWORD:
                server.login(SMTP_USERNAME, SMTP_PASSWORD)
            server.send_message(msg)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Failed to send learning path email.") from exc


def _insert_notification(
    cur,
    employee_id: str,
    notif_type: str,
    title: str,
    is_read: Optional[bool] = None,
) -> None:
    notification_columns = _get_table_columns(cur, "notifications")
    if is_read is not None and "is_read" in notification_columns:
        cur.execute(
            """
            INSERT INTO notifications (employee_id, type, title, is_read)
            VALUES (%s, %s, %s, %s)
            """,
            (employee_id, notif_type, title, is_read),
        )
        return
    cur.execute(
        """
        INSERT INTO notifications (employee_id, type, title)
        VALUES (%s, %s, %s)
        """,
        (employee_id, notif_type, title),
    )


def _build_task_assignment_notification_title(project_name: str, task_name: str) -> str:
    safe_project = (project_name or "Project").strip() or "Project"
    safe_task = (task_name or "Task").strip() or "Task"
    return f"You were assigned to {safe_project}: {safe_task}"


def _sql_like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _delete_project_inbox_items(
    cur,
    project_id: int,
    project_name: str,
    task_ids: List[int],
    task_names: List[str],
) -> Dict[str, int]:
    deleted = {"notifications": 0}

    notification_columns = _get_table_columns(cur, "notifications")
    if not notification_columns:
        return deleted

    notification_conditions = []
    notification_params: List[Any] = []
    if "project_id" in notification_columns:
        notification_conditions.append("project_id = %s")
        notification_params.append(project_id)
    if task_ids and "task_id" in notification_columns:
        notification_conditions.append("task_id = ANY(%s)")
        notification_params.append(task_ids)

    if "title" in notification_columns:
        safe_project = project_name.strip() if project_name else f"Project {project_id}"
        escaped_project = _sql_like_escape(safe_project)
        exact_titles = [
            f"All tasks in {safe_project} are complete! You can now close this project.",
            f"Project {safe_project} has been completed. Great work!",
        ]
        like_patterns = [
            f"You were assigned to {escaped_project}: %",
            f"You have been unassigned from {escaped_project}: %",
            f"You have been unassigned from task: % in project {escaped_project}",
            f"Alert resolved for task '%' in project '{escaped_project}'.%",
        ]
        notification_conditions.append("title = ANY(%s)")
        notification_params.append(exact_titles)
        notification_conditions.append(
            " OR ".join(["title LIKE %s ESCAPE '\\\\'" for _ in like_patterns])
        )
        notification_params.extend(like_patterns)

        clean_task_names = [name.strip() for name in task_names if str(name or "").strip()]
        if clean_task_names:
            auto_status_titles = [
                f"Task status changed automatically to {status}: {task_name}"
                for task_name in clean_task_names
                for status in ("In Progress", "Delayed", "Review", "Completed")
            ]
            notification_conditions.append("title = ANY(%s)")
            notification_params.append(auto_status_titles)

    if notification_conditions:
        cur.execute(
            f"DELETE FROM notifications WHERE {' OR '.join(f'({condition})' for condition in notification_conditions)}",
            notification_params,
        )
        deleted["notifications"] = max(cur.rowcount or 0, 0)

    return deleted


def _get_project_display_name(cur, project_id: int) -> str:
    project_columns = _get_table_columns(cur, "project")
    project_name_col = _get_project_name_column(project_columns)
    if not project_name_col or "project_id" not in project_columns:
        return f"Project {project_id}"
    cur.execute(
        f"SELECT {project_name_col} FROM project WHERE project_id = %s LIMIT 1",
        (project_id,),
    )
    row = cur.fetchone()
    return str(row[0] or f"Project {project_id}").strip() if row else f"Project {project_id}"


def _get_task_assignee_ids(cur, task_id: int, task_columns: Optional[set[str]] = None) -> List[str]:
    assignee_ids: List[str] = []
    seen = set()

    def add_assignee(value: Any) -> None:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            assignee_ids.append(text)

    employee_task_columns = _get_table_columns(cur, "employee_task")
    employee_task_employee_col = _get_employee_link_column(employee_task_columns)
    if "task_id" in employee_task_columns and employee_task_employee_col:
        cur.execute(
            f"""
            SELECT {employee_task_employee_col}
            FROM employee_task
            WHERE task_id = %s
            """,
            (task_id,),
        )
        for (employee_id,) in cur.fetchall():
            add_assignee(employee_id)

    task_columns = task_columns or _get_table_columns(cur, "task")
    if "task_id" in task_columns and "owner_employee_id" in task_columns:
        cur.execute(
            "SELECT owner_employee_id FROM task WHERE task_id = %s LIMIT 1",
            (task_id,),
        )
        row = cur.fetchone()
        if row:
            add_assignee(row[0])

    assignable_ids = get_task_assignable_employee_ids(cur, assignee_ids)
    return [employee_id for employee_id in assignee_ids if employee_id in assignable_ids]


def _notify_task_assignees(
    cur,
    task_id: int,
    notif_type: str,
    title: str,
    task_columns: Optional[set[str]] = None,
    exclude_employee_id: Optional[str] = None,
) -> None:
    excluded = str(exclude_employee_id or "").strip()
    for employee_id in _get_task_assignee_ids(cur, task_id, task_columns):
        if excluded and employee_id == excluded:
            continue
        _insert_notification(cur, employee_id, notif_type, title)


def _generate_learning_path_employees(team_members: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    team_payload = {"team": team_members}
    messages = learning_path_node([HumanMessage(content=json.dumps(team_payload))])
    try:
        learning_payload = json.loads(messages[-1].content)
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc

    if learning_payload.get("error"):
        raise HTTPException(status_code=400, detail=learning_payload["error"])

    employees = learning_payload.get("employees", [])
    if not employees:
        raise HTTPException(status_code=400, detail="No learning paths were generated.")
    return employees


def _send_generated_learning_paths(cur, employees: List[Dict[str, Any]]) -> Dict[str, Any]:
    sent = []
    skipped = []
    failed = []

    for employee in employees:
        employee_id = str(employee.get("employee_id") or "").strip()
        employee_email = str(employee.get("employee_email") or "").strip()
        employee_name = str(employee.get("employee_name") or "Employee").strip() or "Employee"
        focus_skill = str(employee.get("focus_skill") or "").strip()
        learning_plan = employee.get("learning_plan") or []

        if not employee_id or not focus_skill or not learning_plan:
            skipped.append(
                {
                    "employee_id": employee_id,
                    "employee_name": employee_name,
                    "reason": "Missing employee ID, focus skill, or learning plan.",
                }
            )
            continue

        if not employee_email:
            cur.execute(
                "SELECT email, full_name FROM employee WHERE employee_id::text = %s",
                (employee_id,),
            )
            row = cur.fetchone()
            if row:
                employee_email = str(row[0] or "").strip()
                if row[1]:
                    employee_name = str(row[1]).strip() or employee_name

        if not employee_email:
            skipped.append(
                {
                    "employee_id": employee_id,
                    "employee_name": employee_name,
                    "reason": "Employee email not found.",
                }
            )
            continue

        try:
            _send_learning_path_email(
                employee_email, employee_name, focus_skill, learning_plan
            )
            _insert_notification(
                cur,
                employee_id,
                "learning_path_sent",
                f"Learning path sent for: {focus_skill}",
            )
            sent.append(
                {
                    "employee_id": employee_id,
                    "employee_name": employee_name,
                    "employee_email": employee_email,
                    "focus_skill": focus_skill,
                }
            )
        except HTTPException as exc:
            failed.append(
                {
                    "employee_id": employee_id,
                    "employee_name": employee_name,
                    "employee_email": employee_email,
                    "reason": exc.detail,
                }
            )

    return {
        "generated": len(employees),
        "sent": sent,
        "failed": failed,
        "skipped": skipped,
        "employees": employees,
    }


def _project_row_to_dict(row):
    if not row:
        return None
    values = list(row)
    project_id, name, description, budget, start_date, end_date, deadline, manager_id = values[:8]
    project_status = values[8] if len(values) > 8 else None
    completed_at = values[9] if len(values) > 9 else None
    closed_at = values[10] if len(values) > 10 else None
    close_summary = values[11] if len(values) > 11 else None
    requested_team_size = values[12] if len(values) > 12 else None
    return {
        "project_id": project_id,
        "name": name,
        "description": description,
        "budget": budget,
        "start_date": _serialize_date(start_date),
        "end_date": _serialize_date(end_date),
        "deadline": _serialize_date(deadline),
        "manager_id": manager_id,
        "status": project_status or "active",
        "completed_at": _serialize_date(completed_at),
        "closed_at": _serialize_date(closed_at),
        "close_summary": close_summary or "",
        "requested_team_size": requested_team_size,
    }


def _load_project_members(
    cur, project_ids: List[int]
) -> Dict[int, List[Dict[str, Any]]]:
    if not project_ids:
        return {}

    member_table, employee_column = _find_project_member_table(cur)
    if not member_table or not employee_column:
        return {}

    employee_columns = _get_table_columns(cur, "employee")
    role_columns = _get_table_columns(cur, "role")
    role_join = ""
    if "role_id" in employee_columns and "role_id" in role_columns:
        role_join = "LEFT JOIN role r ON r.role_id = e.role_id"
    role_expression = get_role_name_select_expression(cur)

    cur.execute(
        f"""
        SELECT
            pm.project_id,
            e.employee_id::text AS employee_id,
            e.full_name,
            e.email,
            {role_expression} AS role_name
        FROM {member_table} pm
        JOIN employee e ON e.employee_id::text = pm.{employee_column}::text
        {role_join}
        WHERE pm.project_id = ANY(%s)
        ORDER BY pm.project_id, e.full_name, e.email
        """,
        (project_ids,),
    )

    members_by_project: Dict[int, List[Dict[str, Any]]] = {}
    seen_keys = set()

    for project_id, employee_id, full_name, email, role_name in cur.fetchall():
        if project_id is None or employee_id is None:
            continue
        if is_project_manager_role(role_name):
            continue
        unique_key = (int(project_id), str(employee_id))
        if unique_key in seen_keys:
            continue
        seen_keys.add(unique_key)
        members_by_project.setdefault(int(project_id), []).append(
            {
                "id": str(employee_id),
                "employee_id": str(employee_id),
                "name": full_name or email or "Member",
                "employee_filename": full_name or email or "Member",
                "email": email or "",
                "employee_email": email or "",
                "role": role_name or "",
                "employee_role": role_name or "",
            }
        )

    return members_by_project


def _load_employees_by_ids(cur, employee_ids: List[Any]) -> Dict[str, Dict[str, Any]]:
    normalized_ids = []
    seen_ids = set()
    for value in employee_ids or []:
        text = str(value or "").strip()
        if not text or text in seen_ids:
            continue
        seen_ids.add(text)
        normalized_ids.append(text)

    if not normalized_ids:
        return {}

    employee_columns = _get_table_columns(cur, "employee")
    role_columns = _get_table_columns(cur, "role")
    role_join = ""
    if "role_id" in employee_columns and "role_id" in role_columns:
        role_join = "LEFT JOIN role r ON r.role_id = e.role_id"
    role_expression = get_role_name_select_expression(cur)

    cur.execute(
        f"""
        SELECT
            e.employee_id::text AS employee_id,
            e.full_name,
            e.email,
            {role_expression} AS role_name
        FROM employee e
        {role_join}
        WHERE e.employee_id::text = ANY(%s)
        """,
        (normalized_ids,),
    )

    employees_by_id: Dict[str, Dict[str, Any]] = {}
    for employee_id, full_name, email, role_name in cur.fetchall():
        if employee_id is None:
            continue
        employee_key = str(employee_id)
        employees_by_id[employee_key] = {
            "id": employee_key,
            "employee_id": employee_key,
            "name": full_name or email or "Member",
            "employee_filename": full_name or email or "Member",
            "email": email or "",
            "employee_email": email or "",
            "role": role_name or "",
            "employee_role": role_name or "",
        }

    return employees_by_id


def _load_employee_skills_map(cur, employee_ids: List[Any]) -> Dict[str, set[str]]:
    normalized_ids = []
    seen_ids = set()
    for value in employee_ids or []:
        text = str(value or "").strip()
        if not text or text in seen_ids:
            continue
        seen_ids.add(text)
        normalized_ids.append(text)

    if not normalized_ids:
        return {}

    employee_skill_columns = _get_table_columns(cur, "employee_skill")
    skill_columns = _get_table_columns(cur, "skill")
    employee_col = _get_employee_link_column(employee_skill_columns)
    if (
        "skill_id" not in employee_skill_columns
        or not employee_col
        or "skill_id" not in skill_columns
        or "skill_name" not in skill_columns
    ):
        return {}

    cur.execute(
        f"""
        SELECT es.{employee_col}::text AS employee_id, s.skill_name
        FROM employee_skill es
        JOIN skill s ON s.skill_id = es.skill_id
        WHERE es.{employee_col}::text = ANY(%s)
        """,
        (normalized_ids,),
    )

    skills_by_employee: Dict[str, set[str]] = {employee_id: set() for employee_id in normalized_ids}
    for employee_id, skill_name in cur.fetchall():
        employee_key = str(employee_id or "").strip()
        skill = str(skill_name or "").strip().lower()
        if employee_key and skill:
            skills_by_employee.setdefault(employee_key, set()).add(skill)
    return skills_by_employee


def _skill_similarity_score(left: str, right: str) -> float:
    left_text = str(left or "").strip().lower()
    right_text = str(right or "").strip().lower()
    if not left_text or not right_text:
        return 0.0
    if left_text == right_text:
        return 1.0
    if left_text in right_text or right_text in left_text:
        return 0.75
    left_tokens = {token for token in left_text.replace("-", " ").replace("_", " ").split() if token}
    right_tokens = {token for token in right_text.replace("-", " ").replace("_", " ").split() if token}
    if not left_tokens or not right_tokens:
        return 0.0
    overlap = len(left_tokens & right_tokens)
    union = len(left_tokens | right_tokens)
    return overlap / union if union else 0.0


def _calculate_skill_match(task_skills: List[Any], employee_skills: set[str]) -> Dict[str, Any]:
    required_lookup = {
        str(skill or "").strip().lower(): str(skill or "").strip()
        for skill in task_skills or []
        if str(skill or "").strip()
    }
    required = set(required_lookup.keys())
    if not required:
        return {
            "skills_match": [],
            "missing_skills": [],
            "semantic_match_score": 0,
        }

    matched_keys = set()
    missing_keys = set()
    max_scores = []
    for required_skill in required:
        best_score = max(
            (_skill_similarity_score(required_skill, employee_skill) for employee_skill in employee_skills),
            default=0.0,
        )
        max_scores.append(best_score)
        if best_score >= 0.5:
            matched_keys.add(required_skill)
        else:
            missing_keys.add(required_skill)

    return {
        "skills_match": sorted(required_lookup[key] for key in matched_keys),
        "missing_skills": sorted(required_lookup[key] for key in missing_keys),
        "semantic_match_score": round(sum(max_scores) / len(max_scores), 4) if max_scores else 0,
    }


def _ensure_team_assignment_match_table(cur) -> None:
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


def _load_saved_assignment_matches(cur, project_id: int) -> Dict[tuple[int, str], Dict[str, Any]]:
    _ensure_team_assignment_match_table(cur)
    cur.execute(
        """
        SELECT task_id, employee_id, skills_match, missing_skills, semantic_match_score
        FROM team_assignment_match
        WHERE project_id = %s
        """,
        (project_id,),
    )
    matches: Dict[tuple[int, str], Dict[str, Any]] = {}
    for task_id, employee_id, skills_match, missing_skills, score in cur.fetchall():
        matches[(int(task_id), str(employee_id))] = {
            "skills_match": skills_match if isinstance(skills_match, list) else [],
            "missing_skills": missing_skills if isinstance(missing_skills, list) else [],
            "semantic_match_score": float(score or 0),
        }
    return matches


def _attach_task_assignments(cur, tasks_by_id: Dict[int, Dict[str, Any]]) -> None:
    if not tasks_by_id:
        return

    for task in tasks_by_id.values():
        task.setdefault("assigneeIds", [])
        task.setdefault("memberIds", [])
        task.setdefault("assignees", [])
        task.setdefault("members", [])
        if "progress" not in task and "progress_percent" in task:
            task["progress"] = task.get("progress_percent")

    employee_task_columns = _get_table_columns(cur, "employee_task")
    employee_task_employee_col = _get_employee_link_column(employee_task_columns)
    if "task_id" not in employee_task_columns or not employee_task_employee_col:
        return

    employee_columns = _get_table_columns(cur, "employee")
    role_columns = _get_table_columns(cur, "role")
    role_join = ""
    if "role_id" in employee_columns and "role_id" in role_columns:
        role_join = "LEFT JOIN role r ON r.role_id = e.role_id"
    role_expression = get_role_name_select_expression(cur)
    task_ids = list(tasks_by_id.keys())

    cur.execute(
        f"""
        SELECT
            et.task_id,
            e.employee_id::text AS employee_id,
            e.full_name,
            e.email,
            {role_expression} AS role_name
        FROM employee_task et
        JOIN employee e ON e.employee_id::text = et.{employee_task_employee_col}::text
        {role_join}
        WHERE et.task_id = ANY(%s)
        ORDER BY et.task_id, e.full_name, e.email
        """,
        (task_ids,),
    )
    for task_id, employee_id, full_name, email, role_name in cur.fetchall():
        task = tasks_by_id.get(int(task_id))
        if not task:
            continue
        if is_project_manager_role(role_name):
            continue
        assignee = {
            "id": str(employee_id),
            "employee_id": str(employee_id),
            "name": full_name or email or "Member",
            "email": email or "",
            "role": role_name or "",
            "employee_role": role_name or "",
        }
        task["assignees"].append(assignee)
        task["members"].append(assignee)
        task["assigneeIds"].append(str(employee_id))
        task["memberIds"].append(str(employee_id))
        task.setdefault("assigned_to", str(employee_id))
        task.setdefault("assignedTo", str(employee_id))

    # employee_task is the canonical assignment source. owner_employee_id is a
    # legacy primary-owner mirror and must never add a second/stale assignee.


def _filter_project_tasks_for_employee(
    employee: Dict[str, Any],
    tasks_by_project: Dict[int, List[Dict[str, Any]]],
) -> Dict[int, List[Dict[str, Any]]]:
    if is_project_manager(employee):
        return tasks_by_project

    filtered: Dict[int, List[Dict[str, Any]]] = {}
    for project_id, tasks in tasks_by_project.items():
        filtered[project_id] = [
            task for task in tasks if can_view_task_record(employee, task)
        ]
    return filtered


@router.get("")
def list_projects(user=Depends(get_current_user)):
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        project_columns = _get_table_columns(cur, "project")
        project_select = _project_select_clause(project_columns)
        accessible_project_ids = get_accessible_project_ids(cur, current_employee)
        if not accessible_project_ids:
            return {"projects": []}

        query = f"SELECT {project_select} FROM project"
        params: List[Any] = [sorted(accessible_project_ids)]
        query += " WHERE project_id = ANY(%s)"
        if "status" in project_columns:
            query += " AND COALESCE(LOWER(status::text), '') NOT IN ('archived')"
        query += " ORDER BY project_id DESC"
        cur.execute(query, params)
        rows = cur.fetchall()
        project_ids = [row[0] for row in rows]
        project_members_by_project = _load_project_members(cur, project_ids)
        tasks_by_project: Dict[int, List[Dict[str, Any]]] = {
            project_id: [] for project_id in project_ids
        }

        tasks_by_id: Dict[int, Dict[str, Any]] = {}
        if project_ids:
            task_columns = _get_table_columns(cur, "task")
            task_name_col = _get_task_name_column(task_columns)
            if "project_id" in task_columns and task_name_col:
                select_cols = [
                    col for col in ("task_id", "project_id") if col in task_columns
                ]
                select_cols.append(f"{task_name_col} AS name")
                select_cols.extend(
                    col
                    for col in (
                        "description",
                        "status",
                        "progress_percent",
                        "estimated_hours",
                        "priority",
                        "deadline",
                        "owner_employee_id",
                        "category",
                        "tag",
                        "start_days_from_kickoff",
                        "duration_days",
                    )
                    if col in task_columns
                )
                if select_cols:
                    cur.execute(
                        f"""
                        SELECT {", ".join(select_cols)}
                        FROM task
                        WHERE project_id = ANY(%s)
                        ORDER BY task_id
                        """,
                        (project_ids,),
                    )
                    task_rows = cur.fetchall()
                    task_cols = [desc[0] for desc in cur.description]
                    for row in task_rows:
                        task = dict(zip(task_cols, row))
                        if "deadline" in task:
                            task["deadline"] = _serialize_task_value(task["deadline"])
                        task.setdefault("depends_on", [])
                        task.setdefault("skills", [])
                        if "progress_percent" in task and "progress" not in task:
                            task["progress"] = task.get("progress_percent")
                        project_id = task.get("project_id")
                        if project_id in tasks_by_project:
                            tasks_by_project[project_id].append(task)
                        if "task_id" in task and task["task_id"] is not None:
                            tasks_by_id[task["task_id"]] = task

                    task_ids = list(tasks_by_id.keys())
                    if task_ids:
                        task_dependency_columns = _get_table_columns(
                            cur, "task_dependency"
                        )
                        dep_id_cols = [
                            col
                            for col in (
                                "dependent_on_task_id",
                                "depends_on_task_id",
                                "dependency_task_id",
                                "depends_on_id",
                                "dependency_id",
                            )
                            if col in task_dependency_columns
                        ]
                        dep_name_cols = [
                            col
                            for col in ("depends_on_name", "dependency_name")
                            if col in task_dependency_columns
                        ]

                        if task_dependency_columns and "task_id" in task_dependency_columns:
                            select_dep_cols = ["task_id"]
                            if dep_id_cols:
                                select_dep_cols.append(dep_id_cols[0])
                            elif dep_name_cols:
                                select_dep_cols.append(dep_name_cols[0])
                            if len(select_dep_cols) > 1:
                                if "project_id" in task_dependency_columns:
                                    cur.execute(
                                        f"""
                                        SELECT {", ".join(select_dep_cols)}
                                        FROM task_dependency
                                        WHERE project_id = ANY(%s)
                                        """,
                                        (project_ids,),
                                    )
                                else:
                                    cur.execute(
                                        f"""
                                        SELECT {", ".join(select_dep_cols)}
                                        FROM task_dependency
                                        WHERE task_id = ANY(%s)
                                        """,
                                        (task_ids,),
                                    )
                                dep_rows = cur.fetchall()
                                dep_cols = [desc[0] for desc in cur.description]
                                for dep_row in dep_rows:
                                    dep = dict(zip(dep_cols, dep_row))
                                    task_id = dep.get("task_id")
                                    if task_id not in tasks_by_id:
                                        continue
                                    if dep_id_cols and dep_id_cols[0] in dep:
                                        dep_task_id = dep.get(dep_id_cols[0])
                                        dep_task = tasks_by_id.get(dep_task_id)
                                        if dep_task and dep_task.get("name"):
                                            tasks_by_id[task_id]["depends_on"].append(
                                                dep_task["name"]
                                            )
                                    elif dep_name_cols and dep_name_cols[0] in dep:
                                        dep_name = dep.get(dep_name_cols[0])
                                        if dep_name:
                                            tasks_by_id[task_id]["depends_on"].append(
                                                dep_name
                                            )

                        task_skill_columns = _get_table_columns(cur, "task_skill")
                        skill_columns = _get_table_columns(cur, "skill")
                        if (
                            task_skill_columns
                            and "task_id" in task_skill_columns
                            and "skill_id" in task_skill_columns
                            and "skill_id" in skill_columns
                            and "skill_name" in skill_columns
                        ):
                            cur.execute(
                                """
                                SELECT ts.task_id, s.skill_name
                                FROM task_skill ts
                                JOIN skill s ON s.skill_id = ts.skill_id
                                WHERE ts.task_id = ANY(%s)
                                """,
                                (task_ids,),
                            )
                            skill_rows = cur.fetchall()
                            for task_id, skill_name in skill_rows:
                                if task_id in tasks_by_id:
                                    tasks_by_id[task_id]["skills"].append(skill_name)

                    _attach_task_assignments(cur, tasks_by_id)
                    tasks_by_project = _filter_project_tasks_for_employee(
                        current_employee,
                        tasks_by_project,
                    )

        team_by_project: Dict[int, Dict[str, Any]] = {}
        if project_ids and tasks_by_id:
            task_name_col = _get_task_name_column(_get_table_columns(cur, "task"))
            employee_task_columns = _get_table_columns(cur, "employee_task")
            employee_task_employee_col = _get_employee_link_column(employee_task_columns)
            assignment_rows = []
            if (
                task_name_col
                and "task_id" in employee_task_columns
                and employee_task_employee_col
            ):
                employee_columns = _get_table_columns(cur, "employee")
                role_columns = _get_table_columns(cur, "role")
                role_join = ""
                if "role_id" in employee_columns and "role_id" in role_columns:
                    role_join = "LEFT JOIN role r ON r.role_id = e.role_id"
                role_expression = get_role_name_select_expression(cur)
                cur.execute(
                    f"""
                    SELECT t.project_id,
                           e.employee_id,
                           e.full_name,
                           e.email,
                           {role_expression} AS role,
                           t.task_id,
                           t.{task_name_col}
                    FROM employee_task et
                    JOIN task t ON t.task_id = et.task_id
                    JOIN employee e ON e.employee_id::text = et.{employee_task_employee_col}::text
                    {role_join}
                    WHERE t.project_id = ANY(%s)
                    ORDER BY t.project_id, e.full_name, t.{task_name_col}
                    """,
                    (project_ids,),
                )
                assignment_rows = cur.fetchall()

            employee_lookup = _load_employees_by_ids(
                cur,
                [
                    task.get("owner_employee_id")
                    for task in tasks_by_id.values()
                    if task.get("owner_employee_id")
                ],
            )
            existing_assignment_keys = {
                (int(task_id), str(emp_id))
                for proj_id, emp_id, emp_name, emp_email, emp_role, task_id, task_name in assignment_rows
                if task_id is not None and emp_id is not None
            }
            for task_id, task in tasks_by_id.items():
                owner_employee_id = str(task.get("owner_employee_id") or "").strip()
                if not owner_employee_id:
                    continue
                assignment_key = (int(task_id), owner_employee_id)
                if assignment_key in existing_assignment_keys:
                    continue
                employee = employee_lookup.get(owner_employee_id, {})
                assignment_rows.append(
                    (
                        task.get("project_id"),
                        owner_employee_id,
                        employee.get("employee_filename") or employee.get("name") or f"Employee {owner_employee_id}",
                        employee.get("employee_email") or employee.get("email") or "",
                        employee.get("employee_role") or employee.get("role") or "",
                        task_id,
                        task.get("name"),
                    )
                )
                existing_assignment_keys.add(assignment_key)

            members_map: Dict[int, Dict[str, Dict[str, Any]]] = {}
            assigned_tasks: Dict[int, set] = {}
            employee_skills_by_id = _load_employee_skills_map(
                cur,
                [emp_id for _, emp_id, _, _, _, _, _ in assignment_rows],
            )
            saved_matches_by_project = {
                int(project_id): _load_saved_assignment_matches(cur, int(project_id))
                for project_id in project_ids
            }

            for proj_id, emp_id, emp_name, emp_email, emp_role, task_id, task_name in assignment_rows:
                if is_project_manager_role(emp_role):
                    continue
                task = tasks_by_id.get(task_id, {})
                start_day = task.get("start_days_from_kickoff") or 0
                duration = _resolve_task_duration(task)
                end_day = start_day + duration
                skills = task.get("skills") or []
                saved_skill_match = saved_matches_by_project.get(int(proj_id), {}).get(
                    (int(task_id), str(emp_id))
                )
                if not saved_skill_match or float(saved_skill_match.get("semantic_match_score") or 0) <= 0:
                    skill_match = _calculate_skill_match(
                        skills,
                        employee_skills_by_id.get(str(emp_id), set()),
                    )
                else:
                    skill_match = saved_skill_match
                assigned_tasks.setdefault(proj_id, set()).add(task_name)

                project_members = members_map.setdefault(proj_id, {})
                member_entry = project_members.setdefault(
                    str(emp_id),
                    {
                        "employee_id": str(emp_id),
                        "employee_filename": emp_name or "Member",
                        "employee_email": emp_email,
                        "employee_role": emp_role,
                        "assignments": [],
                    },
                )
                member_entry["assignments"].append(
                    {
                        "task_name": task_name,
                        "start_day": int(start_day),
                        "end_day": int(end_day),
                        "skills_match": skill_match["skills_match"],
                        "missing_skills": skill_match["missing_skills"],
                        "semantic_match_score": skill_match["semantic_match_score"],
                    }
                )

            for proj_id in project_ids:
                if proj_id not in members_map and proj_id not in assigned_tasks:
                    continue
                team_list = list(members_map.get(proj_id, {}).values())
                unassigned = []
                for task in tasks_by_project.get(proj_id, []):
                    task_name = task.get("name")
                    if task_name and task_name not in assigned_tasks.get(proj_id, set()):
                        unassigned.append(task_name)
                team_by_project[proj_id] = {
                    "team": team_list,
                    "unassigned_tasks": unassigned,
                    "num_employees": len(team_list),
                    "rationale": "Loaded from saved assignments.",
                }

        for project_id in project_ids:
            project_members = project_members_by_project.get(project_id, [])
            if not project_members:
                continue

            mapped_members = [
                {
                    "employee_id": member["employee_id"],
                    "employee_filename": member["employee_filename"],
                    "employee_email": member["employee_email"],
                    "employee_role": member["employee_role"],
                    "assignments": [],
                }
                for member in project_members
            ]

            if project_id not in team_by_project:
                team_by_project[project_id] = {
                    "team": mapped_members,
                    "unassigned_tasks": [
                        task.get("name")
                        for task in tasks_by_project.get(project_id, [])
                        if task.get("name")
                    ],
                    "num_employees": len(mapped_members),
                    "rationale": "Loaded from saved team members.",
                }
                continue

            existing_team = team_by_project[project_id].get("team", [])
            existing_member_ids = {
                str(member.get("employee_id") or "").strip()
                for member in existing_team
                if member.get("employee_id") is not None
            }
            for member in mapped_members:
                member_id = str(member.get("employee_id") or "").strip()
                if not member_id or member_id in existing_member_ids:
                    continue
                existing_team.append(member)
                existing_member_ids.add(member_id)
            team_by_project[project_id]["team"] = existing_team
            team_by_project[project_id]["num_employees"] = len(existing_team)

        projects: List[Dict[str, Any]] = []
        for row in rows:
            project_dict = _project_row_to_dict(row)
            if project_dict:
                project_id = project_dict.get("project_id")
                project_tasks = tasks_by_project.get(project_id, [])
                project_members = project_members_by_project.get(project_id, [])
                completed_count = sum(
                    1 for task in project_tasks if _is_completed_task_status(task.get("status"))
                )
                total_tasks = len(project_tasks)
                team_member_ids = {
                    str(member.get("employee_id") or "")
                    for member in project_members
                    if member.get("employee_id") is not None
                }
                for task in project_tasks:
                    for member_id in task.get("memberIds") or task.get("assigneeIds") or []:
                        if member_id is not None:
                            team_member_ids.add(str(member_id))
                project_dict["tasks"] = project_tasks
                project_dict["members"] = project_members
                project_dict["assignedUsers"] = project_members_by_project.get(
                    project_id, []
                )
                project_dict["total_tasks"] = total_tasks
                project_dict["completed_tasks"] = completed_count
                project_dict["progress"] = (
                    round((completed_count / total_tasks) * 100) if total_tasks else 0
                )
                project_dict["team_size"] = len([value for value in team_member_ids if value])
                if project_id in team_by_project:
                    project_dict["team"] = team_by_project[project_id]
                projects.append(project_dict)
        return {"projects": projects}
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


def _load_project_tasks(cur, project_id: int):
    tasks_by_project: Dict[int, List[Dict[str, Any]]] = {project_id: []}
    tasks_by_id: Dict[int, Dict[str, Any]] = {}

    task_columns = _get_table_columns(cur, "task")
    task_name_col = _get_task_name_column(task_columns)
    if "project_id" not in task_columns or not task_name_col:
        return tasks_by_project, tasks_by_id

    select_cols = [
        col for col in ("task_id", "project_id") if col in task_columns
    ]
    select_cols.append(f"{task_name_col} AS name")
    select_cols.extend(
        col
        for col in (
            "description",
            "status",
            "progress_percent",
            "estimated_hours",
            "priority",
            "deadline",
            "owner_employee_id",
            "category",
            "tag",
            "start_days_from_kickoff",
            "duration_days",
        )
        if col in task_columns
    )
    if not select_cols:
        return tasks_by_project, tasks_by_id

    cur.execute(
        f"""
        SELECT {", ".join(select_cols)}
        FROM task
        WHERE project_id = %s
        ORDER BY task_id
        """,
        (project_id,),
    )
    task_rows = cur.fetchall()
    task_cols = [desc[0] for desc in cur.description]
    for row in task_rows:
        task = dict(zip(task_cols, row))
        if "deadline" in task:
            task["deadline"] = _serialize_task_value(task["deadline"])
        task.setdefault("depends_on", [])
        task.setdefault("skills", [])
        if "progress_percent" in task and "progress" not in task:
            task["progress"] = task.get("progress_percent")
        tasks_by_project[project_id].append(task)
        if "task_id" in task and task["task_id"] is not None:
            tasks_by_id[task["task_id"]] = task

    task_ids = list(tasks_by_id.keys())
    if not task_ids:
        return tasks_by_project, tasks_by_id

    task_dependency_columns = _get_table_columns(cur, "task_dependency")
    dep_id_cols = [
        col
        for col in (
            "dependent_on_task_id",
            "depends_on_task_id",
            "dependency_task_id",
            "depends_on_id",
            "dependency_id",
        )
        if col in task_dependency_columns
    ]
    dep_name_cols = [
        col
        for col in ("depends_on_name", "dependency_name")
        if col in task_dependency_columns
    ]

    if task_dependency_columns and "task_id" in task_dependency_columns:
        select_dep_cols = ["task_id"]
        if dep_id_cols:
            select_dep_cols.append(dep_id_cols[0])
        elif dep_name_cols:
            select_dep_cols.append(dep_name_cols[0])
        if len(select_dep_cols) > 1:
            if "project_id" in task_dependency_columns:
                cur.execute(
                    f"""
                    SELECT {", ".join(select_dep_cols)}
                    FROM task_dependency
                    WHERE project_id = %s
                    """,
                    (project_id,),
                )
            else:
                cur.execute(
                    f"""
                    SELECT {", ".join(select_dep_cols)}
                    FROM task_dependency
                    WHERE task_id = ANY(%s)
                    """,
                    (task_ids,),
                )
            dep_rows = cur.fetchall()
            dep_cols = [desc[0] for desc in cur.description]
            for dep_row in dep_rows:
                dep = dict(zip(dep_cols, dep_row))
                task_id = dep.get("task_id")
                if task_id not in tasks_by_id:
                    continue
                if dep_id_cols and dep_id_cols[0] in dep:
                    dep_task_id = dep.get(dep_id_cols[0])
                    dep_task = tasks_by_id.get(dep_task_id)
                    if dep_task and dep_task.get("name"):
                        tasks_by_id[task_id]["depends_on"].append(dep_task["name"])
                elif dep_name_cols and dep_name_cols[0] in dep:
                    dep_name = dep.get(dep_name_cols[0])
                    if dep_name:
                        tasks_by_id[task_id]["depends_on"].append(dep_name)

    task_skill_columns = _get_table_columns(cur, "task_skill")
    skill_columns = _get_table_columns(cur, "skill")
    if (
        task_skill_columns
        and "task_id" in task_skill_columns
        and "skill_id" in task_skill_columns
        and "skill_id" in skill_columns
        and "skill_name" in skill_columns
    ):
        cur.execute(
            """
            SELECT ts.task_id, s.skill_name
            FROM task_skill ts
            JOIN skill s ON s.skill_id = ts.skill_id
            WHERE ts.task_id = ANY(%s)
            """,
            (task_ids,),
        )
        skill_rows = cur.fetchall()
        for task_id, skill_name in skill_rows:
            if task_id in tasks_by_id:
                tasks_by_id[task_id]["skills"].append(skill_name)

    _attach_task_assignments(cur, tasks_by_id)
    return tasks_by_project, tasks_by_id


def _load_project_team(cur, project_id: int, tasks_by_project, tasks_by_id):
    members_map: Dict[str, Dict[str, Any]] = {}
    assigned_task_names: set = set()

    if tasks_by_id:
        task_name_col = _get_task_name_column(_get_table_columns(cur, "task"))
        employee_task_columns = _get_table_columns(cur, "employee_task")
        employee_task_employee_col = _get_employee_link_column(employee_task_columns)
        employee_columns = _get_table_columns(cur, "employee")
        role_columns = _get_table_columns(cur, "role")
        role_join = ""
        if "role_id" in employee_columns and "role_id" in role_columns:
            role_join = "LEFT JOIN role r ON r.role_id = e.role_id"
        assignment_rows = []
        if task_name_col and "task_id" in employee_task_columns and employee_task_employee_col:
            cur.execute(
                f"""
                SELECT t.project_id,
                       e.employee_id,
                       e.full_name,
                       e.email,
                       {get_role_name_select_expression(cur)} AS role,
                       t.task_id,
                       t.{task_name_col}
                FROM employee_task et
                JOIN task t ON t.task_id = et.task_id
                JOIN employee e ON e.employee_id::text = et.{employee_task_employee_col}::text
                {role_join}
                WHERE t.project_id = %s
                ORDER BY e.full_name, t.{task_name_col}
                """,
                (project_id,),
            )
            assignment_rows = cur.fetchall()

        employee_lookup = _load_employees_by_ids(
            cur,
            [
                task.get("owner_employee_id")
                for task in tasks_by_id.values()
                if task.get("owner_employee_id")
            ],
        )
        existing_assignment_keys = {
            (int(task_id), str(emp_id))
            for _, emp_id, _, _, _, task_id, _ in assignment_rows
            if task_id is not None and emp_id is not None
        }
        for task_id, task in tasks_by_id.items():
            owner_employee_id = str(task.get("owner_employee_id") or "").strip()
            task_name = task.get("name")
            if not owner_employee_id or not task_name:
                continue
            assignment_key = (int(task_id), owner_employee_id)
            if assignment_key in existing_assignment_keys:
                continue
            employee = employee_lookup.get(owner_employee_id, {})
            assignment_rows.append(
                (
                    project_id,
                    owner_employee_id,
                    employee.get("employee_filename") or employee.get("name") or f"Employee {owner_employee_id}",
                    employee.get("employee_email") or employee.get("email") or "",
                    employee.get("employee_role") or employee.get("role") or "",
                    task_id,
                    task_name,
                )
            )
            existing_assignment_keys.add(assignment_key)

        employee_skills_by_id = _load_employee_skills_map(
            cur,
            [emp_id for _, emp_id, _, _, _, _, _ in assignment_rows],
        )
        saved_matches = _load_saved_assignment_matches(cur, project_id)

        for _, emp_id, emp_name, emp_email, emp_role, task_id, task_name in assignment_rows:
            if is_project_manager_role(emp_role):
                continue
            task = tasks_by_id.get(task_id, {})
            start_day = task.get("start_days_from_kickoff") or 0
            duration = _resolve_task_duration(task)
            end_day = start_day + duration
            skills = task.get("skills") or []
            saved_skill_match = saved_matches.get((int(task_id), str(emp_id)))
            if not saved_skill_match or float(saved_skill_match.get("semantic_match_score") or 0) <= 0:
                skill_match = _calculate_skill_match(
                    skills,
                    employee_skills_by_id.get(str(emp_id), set()),
                )
            else:
                skill_match = saved_skill_match
            assigned_task_names.add(task_name)

            member_entry = members_map.setdefault(
                str(emp_id),
                {
                    "employee_id": str(emp_id),
                    "employee_filename": emp_name or "Member",
                    "employee_email": emp_email,
                    "employee_role": emp_role,
                    "assignments": [],
                },
            )
            member_entry["assignments"].append(
                {
                    "task_name": task_name,
                    "start_day": int(start_day),
                    "end_day": int(end_day),
                    "skills_match": skill_match["skills_match"],
                    "missing_skills": skill_match["missing_skills"],
                    "semantic_match_score": skill_match["semantic_match_score"],
                }
            )

    unassigned = []
    for task in tasks_by_project.get(project_id, []):
        task_name = task.get("name")
        if task_name and task_name not in assigned_task_names:
            unassigned.append(task_name)

    team_list = list(members_map.values())
    return {
        "team": team_list,
        "unassigned_tasks": unassigned,
        "num_employees": len(team_list),
        "rationale": "Loaded from saved assignments.",
    }


@router.get("/employees")
def list_employees(user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee)
        employee_columns = _get_table_columns(cur, "employee")
        role_columns = _get_table_columns(cur, "role")
        role_join = ""
        if "role_id" in employee_columns and "role_id" in role_columns:
            role_join = "LEFT JOIN role r ON r.role_id = e.role_id"
        cur.execute(
            f"""
            SELECT e.employee_id, e.full_name, e.email, {get_role_name_select_expression(cur)} AS role
            FROM employee e
            {role_join}
            ORDER BY e.full_name, e.email
            """
        )
        rows = cur.fetchall()
        employees = [
            {"id": str(emp_id), "name": name, "email": email, "role": role}
            for emp_id, name, email, role in rows
            if not is_project_manager_role(role)
        ]
        return {"employees": employees}
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.get("/me")
def list_my_projects(user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        project_columns = _get_table_columns(cur, "project")
        project_name_col = _get_project_name_column(project_columns)
        if "project_id" not in project_columns or not project_name_col:
            raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})

        project_ids = sorted(get_accessible_project_ids(cur, current_employee))
        if not project_ids:
            return {"projects": []}

        select_cols = [
            "project_id",
            f"{project_name_col} AS name",
            "status" if "status" in project_columns else "NULL AS status",
            "manager_id" if "manager_id" in project_columns else "NULL AS manager_id",
        ]
        cur.execute(
            f"""
            SELECT {", ".join(select_cols)}
            FROM project
            WHERE project_id = ANY(%s)
              AND COALESCE(LOWER(status::text), '') NOT IN ('archived', 'completed', 'complete', 'done', 'closed')
            ORDER BY {project_name_col}
            """,
            (project_ids,),
        )
        current_employee_id = str(
            current_employee.get("employee_id") or current_employee.get("id") or ""
        )
        projects = []
        for project_id, name, project_status, manager_id in cur.fetchall():
            role = (
                "manager"
                if str(manager_id or "") == current_employee_id
                else "member"
            )
            projects.append(
                {
                    "project_id": int(project_id),
                    "name": name or f"Project {project_id}",
                    "role": role,
                    "status": project_status or "active",
                }
            )
        return {"projects": projects}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.get("/archived")
def list_archived_projects(user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        if not is_project_manager(current_employee):
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN"})
        manager_id = str(current_employee.get("employee_id") or current_employee.get("id") or "")

        project_columns = _get_table_columns(cur, "project")
        task_columns = _get_table_columns(cur, "task")
        project_name_col = _get_project_name_column(project_columns)
        if "project_id" not in project_columns or "manager_id" not in project_columns or not project_name_col:
            raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})

        task_join = ""
        completion_expr = "0"
        total_expr = "0"
        if "task_id" in task_columns and "project_id" in task_columns:
            task_join = "LEFT JOIN task t ON t.project_id = p.project_id"
            total_expr = "COUNT(t.task_id)"
            task_status_expr = "t.status" if "status" in task_columns else "NULL"
            task_progress_expr = "t.progress_percent" if "progress_percent" in task_columns else "0"
            completion_expr = (
                "SUM(CASE WHEN COALESCE(LOWER("
                f"{task_status_expr}::text), '') IN ('completed', 'complete', 'done', 'closed') "
                f"OR COALESCE({task_progress_expr}, 0) >= 100 THEN 1 ELSE 0 END)"
            )

        cur.execute(
            f"""
            SELECT
                p.project_id,
                p.{project_name_col} AS name,
                {"p.description" if "description" in project_columns else "NULL AS description"},
                {"p.status" if "status" in project_columns else "NULL AS status"},
                {"p.start_date" if "start_date" in project_columns else "NULL AS start_date"},
                {"p.end_date" if "end_date" in project_columns else "NULL AS end_date"},
                {"p.deadline" if "deadline" in project_columns else "NULL AS deadline"},
                {total_expr} AS total_tasks,
                {completion_expr} AS completed_tasks
            FROM project p
            {task_join}
            WHERE p.manager_id::text = %s
              AND COALESCE(LOWER(p.status::text), '') = 'archived'
            GROUP BY p.project_id, p.{project_name_col}
                {", p.description" if "description" in project_columns else ""}
                {", p.status" if "status" in project_columns else ""}
                {", p.start_date" if "start_date" in project_columns else ""}
                {", p.end_date" if "end_date" in project_columns else ""}
                {", p.deadline" if "deadline" in project_columns else ""}
            ORDER BY {"p.end_date" if "end_date" in project_columns else "p.project_id"} DESC NULLS LAST, p.project_id DESC
            """,
            (manager_id,),
        )
        cols = [desc[0] for desc in cur.description]
        projects = []
        for row in cur.fetchall():
            item = dict(zip(cols, row))
            total_tasks = int(item.get("total_tasks") or 0)
            completed_tasks = int(item.get("completed_tasks") or 0)
            item["total_tasks"] = total_tasks
            item["completed_tasks"] = completed_tasks
            item["completion_percentage"] = (
                round((completed_tasks / total_tasks) * 100) if total_tasks else 0
            )
            projects.append(item)
        return {"projects": projects}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.get("/{project_id}")
def get_project(
    project_id: int,
    user=Depends(get_current_user),
):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_access(cur, current_employee, project_id)
        project_columns = _get_table_columns(cur, "project")
        project_select = _project_select_clause(project_columns)
        cur.execute(
            f"""
            SELECT {project_select}
            FROM project
            WHERE project_id = %s
            """,
            (project_id,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})

        project_dict = _project_row_to_dict(row)
        project_members = _load_project_members(cur, [project_id]).get(project_id, [])
        tasks_by_project, tasks_by_id = _load_project_tasks(cur, project_id)
        tasks_by_project = _filter_project_tasks_for_employee(
            current_employee,
            tasks_by_project,
        )
        project_dict["tasks"] = tasks_by_project.get(project_id, [])
        project_dict["members"] = project_members
        project_dict["assignedUsers"] = project_members
        project_tasks = project_dict["tasks"]
        completed_count = sum(
            1 for task in project_tasks if _is_completed_task_status(task.get("status"))
        )
        total_tasks = len(project_tasks)
        team_member_ids = {
            str(member.get("employee_id") or "")
            for member in project_members
            if member.get("employee_id") is not None
        }
        for task in project_tasks:
            for member_id in task.get("memberIds") or task.get("assigneeIds") or []:
                if member_id is not None:
                    team_member_ids.add(str(member_id))
        project_dict["total_tasks"] = total_tasks
        project_dict["completed_tasks"] = completed_count
        project_dict["progress"] = (
            round((completed_count / total_tasks) * 100) if total_tasks else 0
        )
        project_dict["team_size"] = len([value for value in team_member_ids if value])
        team_payload = _load_project_team(
            cur, project_id, tasks_by_project, tasks_by_id
        )
        if team_payload["team"] or team_payload["unassigned_tasks"]:
            project_dict["team"] = team_payload
        return project_dict
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.get("/{project_id}/team")
def get_project_team(project_id: int, user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_team_access(cur, current_employee, project_id)

        tasks_by_project, tasks_by_id = _load_project_tasks(cur, project_id)
        team_payload = _load_project_team(cur, project_id, tasks_by_project, tasks_by_id)
        return {
            "project_id": project_id,
            **team_payload,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.put("/{project_id}/archive")
def archive_project_endpoint(project_id: int, user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, project_id)
        project_columns = _get_table_columns(cur, "project")
        if "status" not in project_columns:
            raise HTTPException(status_code=400, detail="Project status is not supported.")

        updates = ["status = %s"]
        params: List[Any] = [PROJECT_ARCHIVED_STATUS]
        if "end_date" in project_columns:
            updates.append("end_date = COALESCE(end_date, CURRENT_DATE)")
        if "completed_at" in project_columns:
            updates.append("completed_at = COALESCE(completed_at, NOW())")
        if "closed_at" in project_columns:
            updates.append("closed_at = COALESCE(closed_at, NOW())")

        cur.execute(
            f"""
            UPDATE project
            SET {", ".join(updates)}
            WHERE project_id = %s
            RETURNING project_id
            """,
            params + [project_id],
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        conn.commit()
        dw_refreshed = refresh_dw_safely(conn)
        return {"status": PROJECT_ARCHIVED_STATUS, "dw_refreshed": bool(dw_refreshed)}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.put("/{project_id}/unarchive")
def unarchive_project_endpoint(project_id: int, user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, project_id)
        project_columns = _get_table_columns(cur, "project")
        if "status" not in project_columns:
            raise HTTPException(status_code=400, detail="Project status is not supported.")

        cur.execute(
            """
            UPDATE project
            SET status = %s
            WHERE project_id = %s
            RETURNING project_id
            """,
            ("in_progress", project_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        conn.commit()
        refresh_dw_safely(conn)
        return {"status": "restored"}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.delete("/{project_id}")
def delete_project_endpoint(project_id: int, user=Depends(get_current_user)):
    """Compatibility path: project removal is archival, never physical deletion."""
    return archive_project_endpoint(project_id, user)


@router.post("/{project_id}/close")
def close_project_endpoint(
    project_id: int,
    payload: Optional[ProjectCloseRequest] = None,
    user=Depends(get_current_user),
):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, project_id)
        summary = None
        if payload:
            summary = payload.summary or payload.close_summary or payload.retrospective_note
            if summary is not None:
                summary = str(summary).strip() or None
        stats = close_project_workflow(cur, project_id, summary)
        generated_by = current_employee.get("employee_id") or current_employee.get("id") or user.get("id")
        report = build_project_report(cur, project_id, generated_by=generated_by)
        report = save_project_report(cur, report)
        conn.commit()
        refresh_dw_safely(conn)
        return {"project": stats, "stats": stats, "report": report}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.post("/{project_id}/reopen")
def reopen_project_endpoint(project_id: int, user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, project_id)
        stats = reopen_project_workflow(cur, project_id)
        conn.commit()
        refresh_dw_safely(conn)
        return {"project": stats, "stats": stats}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.put("/{project_id}/status")
def update_project_status(
    project_id: int,
    payload: ProjectStatusUpdateRequest,
    user=Depends(get_current_user),
):
    """Update operational project status, then refresh the analytical warehouse."""
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, project_id)
        project_columns = _get_table_columns(cur, "project")
        if "status" not in project_columns:
            raise HTTPException(status_code=400, detail="Project status is not supported.")
        update_data: Dict[str, Any] = {"status": payload.status.strip()}
        normalized = _status_key(payload.status)
        if "completed_at" in project_columns and normalized in PROJECT_COMPLETED_STATUSES:
            update_data["completed_at"] = datetime.utcnow()
        set_clause = ", ".join(f"{column} = %s" for column in update_data)
        cur.execute(
            f"""
            UPDATE project
            SET {set_clause}
            WHERE project_id = %s
            RETURNING {_project_select_clause(project_columns)}
            """,
            list(update_data.values()) + [project_id],
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        conn.commit()
        refresh_dw_safely(conn)
        return _project_row_to_dict(row)
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


def _extract_pdf_text(upload: UploadFile) -> str:
    if upload.content_type and upload.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    try:
        reader = PdfReader(upload.file)
        text = ""
        for page in reader.pages:
            text += page.extract_text() or ""
        return text.strip()
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"code": "BAD_REQUEST"}) from exc


@router.post("/analyze")
def analyze_project(
    user=Depends(get_current_user),
    name: str = Form(...),
    description: Optional[str] = Form(None),
    skills: Optional[str] = Form(None),
    project_deadline_days: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee)
    finally:
        cur.close()
        release_connection(conn)

    if not name.strip():
        raise HTTPException(status_code=400, detail="Project name is required.")

    pdf_text = ""
    if file:
        pdf_text = _extract_pdf_text(file)
        file.file.close()
        if len(pdf_text) > MAX_PDF_CHARS:
            pdf_text = f"{pdf_text[:MAX_PDF_CHARS]}..."

    if not (description and description.strip()) and not pdf_text:
        raise HTTPException(
            status_code=400,
            detail="Provide a description or upload a PDF brief.",
        )

    skill_list = []
    if skills:
        skill_list = [item.strip() for item in skills.split(",") if item.strip()]

    deadline_days = 0
    if project_deadline_days is not None and str(project_deadline_days).strip() != "":
        try:
            deadline_days = max(0, int(project_deadline_days))
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail="Project duration must be a whole number of days.",
            ) from exc

    parts = [f"Project name: {name.strip()}"]
    if description and description.strip():
        parts.append(f"Description: {description.strip()}")
    if pdf_text:
        parts.append(f"Brief: {pdf_text}")

    payload = {
        "skills": skill_list,
        "description": "\n\n".join(parts),
    }
    if deadline_days > 0:
        payload["project_deadline_days"] = deadline_days

    try:
        messages = project_analyzer_node([HumanMessage(content=json.dumps(payload))])
        analysis_text = messages[-1].content if messages else "{}"
        try:
            analysis = json.loads(analysis_text)
        except Exception:
            analysis = {
                "provided_skills": skill_list,
                "tasks": [],
                "all_skills": [],
                "rationale": "Analysis returned invalid JSON.",
                "raw_response": analysis_text,
            }
    except HTTPException:
        raise
    except ProjectAnalyzerRateLimitError as exc:
        raise HTTPException(
            status_code=429,
            detail={
                "code": "PROJECT_ANALYZER_RATE_LIMITED",
                "message": str(exc),
            },
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc

    return {"project_name": name.strip(), "analysis": analysis}


@router.post("")
@router.post("/save", include_in_schema=False)
def save_project(payload: ProjectSaveRequest, user=Depends(get_current_user)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Project name is required.")

    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        task_vector_updates = []
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, payload.project_id)
        project_columns = _ensure_project_requested_team_size_column(cur)
        project_name_col = _get_project_name_column(project_columns)
        project_budget_col = _get_project_budget_column(project_columns)
        if not project_name_col or "manager_id" not in project_columns:
            raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
        project_select = _project_select_clause(project_columns)
        if payload.project_id:
            update_data: Dict[str, Any] = {project_name_col: name}
            if "description" in project_columns:
                update_data["description"] = (payload.description or "").strip() or None
            if project_budget_col:
                update_data[project_budget_col] = payload.budget
            if payload.requested_team_size is not None:
                update_data["requested_team_size"] = payload.requested_team_size
            set_clause = ", ".join(f"{column} = %s" for column in update_data)
            cur.execute(
                f"""
                UPDATE project
                SET {set_clause}
                WHERE project_id = %s
                RETURNING {project_select}
                """,
                list(update_data.values()) + [payload.project_id],
            )
        else:
            insert_data: Dict[str, Any] = {project_name_col: name}
            if "description" in project_columns:
                insert_data["description"] = (payload.description or "").strip() or None
            if project_budget_col:
                insert_data[project_budget_col] = payload.budget
            if "start_date" in project_columns:
                insert_data["start_date"] = None
            if "end_date" in project_columns:
                insert_data["end_date"] = None
            if "deadline" in project_columns:
                insert_data["deadline"] = None
            insert_data["requested_team_size"] = payload.requested_team_size or 3
            insert_data["manager_id"] = current_employee.get("employee_id") or current_employee.get("id")
            insert_columns = list(insert_data)
            placeholders = ", ".join(["%s"] * len(insert_columns))
            cur.execute(
                f"""
                INSERT INTO project ({", ".join(insert_columns)})
                VALUES ({placeholders})
                RETURNING {project_select}
                """,
                [insert_data[column] for column in insert_columns],
            )

        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Project not found.")

        if payload.tasks is not None:
            task_columns = _get_table_columns(cur, "task")
            task_name_col = _get_task_name_column(task_columns)
            if "project_id" not in task_columns or not task_name_col:
                raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})

            project_id = row[0]
            project_start = row[4]
            project_display_name = row[1] or name
            existing_task_ids = []
            existing_task_id_by_name: Dict[str, int] = {}
            existing_task_snapshot: Dict[int, Dict[str, Any]] = {}
            if "task_id" in task_columns:
                snapshot_columns = ["task_id", task_name_col]
                snapshot_aliases = ["task_id", "name"]
                for column in (
                    "status",
                    "deadline",
                    "start_date",
                    "start_days_from_kickoff",
                    "duration_days",
                    "estimated_hours",
                ):
                    if column in task_columns:
                        snapshot_columns.append(column)
                        snapshot_aliases.append(column)
                cur.execute(
                    f"SELECT {', '.join(snapshot_columns)} FROM task WHERE project_id = %s",
                    (project_id,),
                )
                existing_task_rows = cur.fetchall()
                existing_task_ids = [r[0] for r in existing_task_rows]
                for raw_row in existing_task_rows:
                    task_snapshot = dict(zip(snapshot_aliases, raw_row))
                    task_id = int(task_snapshot["task_id"])
                    existing_name = task_snapshot.get("name")
                    existing_task_snapshot[task_id] = task_snapshot
                    clean_name = str(existing_name or "").strip()
                    if clean_name and clean_name not in existing_task_id_by_name:
                        existing_task_id_by_name[clean_name] = task_id
            existing_task_id_set = {int(task_id) for task_id in existing_task_ids}
            requested_existing_task_ids = set()
            for task in payload.tasks:
                raw_task_id = task.task_id if task.task_id is not None else task.id
                try:
                    task_id = int(raw_task_id)
                except Exception:
                    continue
                if task_id in existing_task_id_set:
                    requested_existing_task_ids.add(task_id)

            task_dependency_columns = _get_table_columns(cur, "task_dependency")
            task_skill_columns = _get_table_columns(cur, "task_skill")

            if existing_task_ids:
                if task_dependency_columns:
                    if "project_id" in task_dependency_columns:
                        cur.execute(
                            "DELETE FROM task_dependency WHERE project_id = %s",
                            (project_id,),
                        )
                    else:
                        dep_id_cols = [
                            col
                            for col in (
                                "dependent_on_task_id",
                                "depends_on_task_id",
                                "dependency_task_id",
                                "depends_on_id",
                                "dependency_id",
                            )
                            if col in task_dependency_columns
                        ]
                        where_parts = []
                        params = []
                        if "task_id" in task_dependency_columns:
                            where_parts.append("task_id = ANY(%s)")
                            params.append(existing_task_ids)
                        if dep_id_cols:
                            where_parts.append(f"{dep_id_cols[0]} = ANY(%s)")
                            params.append(existing_task_ids)
                        if where_parts:
                            cur.execute(
                                f"DELETE FROM task_dependency WHERE {' OR '.join(where_parts)}",
                                params,
                            )

                if task_skill_columns and "task_id" in task_skill_columns:
                    cur.execute(
                        "DELETE FROM task_skill WHERE task_id = ANY(%s)",
                        (existing_task_ids,),
                    )

                employee_task_columns = _get_table_columns(cur, "employee_task")
                if employee_task_columns and "task_id" in employee_task_columns:
                    cur.execute(
                        "DELETE FROM employee_task WHERE task_id = ANY(%s)",
                        (existing_task_ids,),
                    )

            name_to_task_id = {}
            saved_task_ids = set()
            task_assignments: List[tuple[str, int]] = []
            timeline_changed_tasks: Dict[int, str] = {}
            employee_task_columns = _get_table_columns(cur, "employee_task")
            employee_task_employee_col = _get_employee_link_column(employee_task_columns)
            for task in payload.tasks:
                estimated_hours = (
                    max(0.5, float(task.estimated_hours))
                    if task.estimated_hours is not None
                    else max(1.0, float(task.duration_days) * TASK_HOURS_PER_DAY)
                )
                minimum_duration = max(
                    1,
                    ceil(estimated_hours / TASK_HOURS_PER_DAY),
                )
                task_duration_days = max(task.duration_days, minimum_duration)
                task_deadline = _compute_task_deadline(
                    project_start, task.start_days_from_kickoff, task_duration_days
                )
                normalized_status = _normalize_task_status(task.status or "Not Started")
                task_progress = _normalize_task_progress(task.progress, normalized_status)
                assignee_ids = _extract_task_assignee_ids(task)
                assignable_ids = get_task_assignable_employee_ids(cur, assignee_ids)
                assignee_ids = [
                    assignee_id for assignee_id in assignee_ids if assignee_id in assignable_ids
                ]
                primary_assignee = assignee_ids[0] if assignee_ids else None
                task_data = {
                    "project_id": project_id,
                    "emp_id": primary_assignee,
                    "owner_employee_id": primary_assignee,
                    task_name_col: task.name,
                    "description": (task.description or "").strip() or None,
                    "status": normalized_status,
                    "progress_percent": task_progress,
                    "estimated_hours": estimated_hours,
                    "priority": "Medium",
                    "category": (task.category or task.tag or "").strip() or None,
                    "tag": (task.tag or task.category or "").strip() or None,
                    "deadline": task_deadline,
                    "start_date": (
                        _compute_task_start(project_start, task.start_days_from_kickoff)
                        if project_start
                        else None
                    ),
                    "start_days_from_kickoff": task.start_days_from_kickoff,
                    "duration_days": task_duration_days,
                }
                columns = [key for key in task_data if key in task_columns]
                if not columns:
                    continue
                values = [task_data[key] for key in columns]
                placeholders = ", ".join(["%s"] * len(columns))
                column_list = ", ".join(columns)
                raw_task_id = task.task_id if task.task_id is not None else task.id
                try:
                    existing_task_id = int(raw_task_id)
                except Exception:
                    existing_task_id = None
                if existing_task_id not in requested_existing_task_ids:
                    existing_task_id = None
                if existing_task_id is None:
                    existing_task_id = existing_task_id_by_name.get(str(task.name or "").strip())
                if existing_task_id in saved_task_ids:
                    existing_task_id = None

                if existing_task_id and "task_id" in task_columns:
                    update_columns = [column for column in columns if column != "task_id"]
                    update_values = [task_data[column] for column in update_columns]
                    set_clause = ", ".join(f"{column} = %s" for column in update_columns)
                    cur.execute(
                        f"""
                        UPDATE task
                        SET {set_clause}
                        WHERE task_id = %s AND project_id = %s
                        RETURNING task_id
                        """,
                        update_values + [existing_task_id, project_id],
                    )
                    updated_row = cur.fetchone()
                    if not updated_row:
                        continue
                    saved_id = int(updated_row[0])
                    name_to_task_id[task.name] = saved_id
                    saved_task_ids.add(saved_id)
                    previous_task = existing_task_snapshot.get(saved_id, {})
                    timeline_fields = (
                        "deadline",
                        "start_date",
                        "start_days_from_kickoff",
                        "duration_days",
                        "estimated_hours",
                    )
                    if any(
                        column in task_data
                        and column in previous_task
                        and _serialize_task_value(previous_task.get(column)) != _serialize_task_value(task_data.get(column))
                        for column in timeline_fields
                    ):
                        timeline_changed_tasks[saved_id] = task.name
                    if employee_task_employee_col:
                        for assignee_id in assignee_ids:
                            task_assignments.append((assignee_id, saved_id))
                elif "task_id" in task_columns:
                    cur.execute(
                        f"INSERT INTO task ({column_list}) VALUES ({placeholders}) RETURNING task_id",
                        values,
                    )
                    inserted_id = cur.fetchone()[0]
                    name_to_task_id[task.name] = inserted_id
                    saved_task_ids.add(int(inserted_id))
                    if employee_task_employee_col:
                        for assignee_id in assignee_ids:
                            task_assignments.append((assignee_id, int(inserted_id)))
                else:
                    cur.execute(
                        f"INSERT INTO task ({column_list}) VALUES ({placeholders})",
                        values,
                    )

            removed_task_ids = [task_id for task_id in existing_task_ids if int(task_id) not in saved_task_ids]
            if removed_task_ids:
                cur.execute(
                    "DELETE FROM task WHERE project_id = %s AND task_id = ANY(%s)",
                    (project_id, removed_task_ids),
                )

            if (
                task_assignments
                and "task_id" in employee_task_columns
                and employee_task_employee_col
            ):
                cur.executemany(
                    f"""
                    INSERT INTO employee_task ({employee_task_employee_col}, task_id)
                    VALUES (%s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    task_assignments,
                )

            for task_id, task_name in timeline_changed_tasks.items():
                _notify_task_assignees(
                    cur,
                    task_id,
                    "task_timeline_updated",
                    f"Timeline updated for {project_display_name}: {task_name}",
                    task_columns,
                    str(current_employee.get("employee_id") or current_employee.get("id") or ""),
                )

            if name_to_task_id:
                task_dependency_columns = task_dependency_columns or _get_table_columns(
                    cur, "task_dependency"
                )
                task_skill_columns = task_skill_columns or _get_table_columns(cur, "task_skill")
                skill_columns = _get_table_columns(cur, "skill")

                dep_id_cols = [
                    col
                    for col in (
                        "dependent_on_task_id",
                        "depends_on_task_id",
                        "dependency_task_id",
                        "depends_on_id",
                        "dependency_id",
                    )
                    if col in task_dependency_columns
                ]
                dep_name_cols = [
                    col
                    for col in ("depends_on_name", "dependency_name")
                    if col in task_dependency_columns
                ]

                if task_dependency_columns and "task_id" in task_dependency_columns:
                    for task in payload.tasks:
                        task_id = name_to_task_id.get(task.name)
                        if not task_id:
                            continue
                        depends = [d for d in (task.depends_on or []) if isinstance(d, str)]
                        if not depends:
                            continue
                        for dep_name in depends:
                            dep_data = {"task_id": task_id}
                            if "project_id" in task_dependency_columns:
                                dep_data["project_id"] = project_id
                            if dep_id_cols and dep_name in name_to_task_id:
                                dep_data[dep_id_cols[0]] = name_to_task_id[dep_name]
                            elif dep_name_cols:
                                dep_data[dep_name_cols[0]] = dep_name
                            else:
                                continue
                            dep_columns = [key for key in dep_data if key in task_dependency_columns]
                            dep_values = [dep_data[key] for key in dep_columns]
                            placeholders = ", ".join(["%s"] * len(dep_columns))
                            cur.execute(
                                f"INSERT INTO task_dependency ({', '.join(dep_columns)}) VALUES ({placeholders})",
                                dep_values,
                            )

                if (
                    task_skill_columns
                    and "task_id" in task_skill_columns
                    and "skill_id" in task_skill_columns
                    and "skill_id" in skill_columns
                    and "skill_name" in skill_columns
                ):
                    for task in payload.tasks:
                        task_id = name_to_task_id.get(task.name)
                        if not task_id:
                            continue
                        vector_skill_names = []
                        for skill_name in task.skills or []:
                            if not isinstance(skill_name, str) or not skill_name.strip():
                                continue
                            clean_name = skill_name.strip()
                            vector_skill_names.append(clean_name)
                            cur.execute(
                                "SELECT skill_id FROM skill WHERE skill_name = %s",
                                (clean_name,),
                            )
                            row_skill = cur.fetchone()
                            if row_skill:
                                skill_id = row_skill[0]
                            else:
                                cur.execute(
                                    "INSERT INTO skill (skill_name) VALUES (%s) RETURNING skill_id",
                                    (clean_name,),
                                )
                                skill_id = cur.fetchone()[0]
                            link_data = {"task_id": task_id, "skill_id": skill_id}
                            if "project_id" in task_skill_columns:
                                link_data["project_id"] = project_id
                            link_columns = [key for key in link_data if key in task_skill_columns]
                            link_values = [link_data[key] for key in link_columns]
                            placeholders = ", ".join(["%s"] * len(link_columns))
                            cur.execute(
                                f"INSERT INTO task_skill ({', '.join(link_columns)}) VALUES ({placeholders})",
                                link_values,
                            )
                        task_vector_updates.append((task_id, vector_skill_names))

        timeline_status_updates = advance_ready_tasks(cur, project_id=row[0])
        conn.commit()
        for task_id, vector_skill_names in task_vector_updates:
            try:
                upsert_task_skill_vectors(task_id, vector_skill_names, project_id=project_id)
            except Exception as exc:
                print(f"Task skill vector upsert failed for task {task_id}: {exc}")
        if not payload.project_id:
            refresh_dw_safely(conn)
        schedule_deadline_alert_agent(project_id=row[0])
        response = _project_row_to_dict(row)
        response["timeline_status_updates"] = timeline_status_updates
        return response
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.post("/start")
def start_project(payload: ProjectStartRequest, user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    start_time = datetime.utcnow()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, payload.project_id)
        project_columns = _get_table_columns(cur, "project")
        if "manager_id" not in project_columns:
            raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
        team_counts = _get_project_team_assignment_counts(cur, payload.project_id)
        if team_counts["task_count"] <= 0:
            raise HTTPException(
                status_code=400,
                detail="Create and save project tasks before starting the project.",
            )
        if team_counts["assigned_task_count"] < team_counts["task_count"]:
            raise HTTPException(
                status_code=400,
                detail="Build and save a team with every task assigned before starting the project.",
            )
        capacity_conflicts = _project_start_capacity_conflicts(cur, payload.project_id)
        if capacity_conflicts:
            names = ", ".join(conflict["employee_name"] for conflict in capacity_conflicts[:3])
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "WORKLOAD_CONFLICT",
                    "message": (
                        "Some assigned employees would be overloaded if this project starts: "
                        f"{names}. Rebuild the team or reduce planned workload."
                    ),
                    "conflicts": capacity_conflicts,
                },
            )
        duration_days = _calculate_project_duration_days(
            cur,
            payload.project_id,
            payload.duration_days,
        )
        deadline = start_time + timedelta(days=duration_days)
        update_data: Dict[str, Any] = {}
        if "start_date" in project_columns:
            update_data["start_date"] = start_time
        if "deadline" in project_columns:
            update_data["deadline"] = deadline
        if "end_date" in project_columns:
            update_data["end_date"] = deadline
        if "status" in project_columns:
            update_data["status"] = "In Progress"
        if not update_data:
            raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
        set_clause = ", ".join(f"{column} = %s" for column in update_data)
        cur.execute(
            f"""
            UPDATE project
            SET {set_clause}
            WHERE project_id = %s
            RETURNING {_project_select_clause(project_columns)}
            """,
            list(update_data.values()) + [payload.project_id],
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Project not found.")
        task_deadlines_updated = _refresh_task_deadlines_for_project(
            cur, payload.project_id, start_time
        )
        timeline_status_updates = advance_ready_tasks(cur, project_id=payload.project_id)
        conn.commit()
        refresh_dw_safely(conn)
        schedule_deadline_alert_agent(project_id=payload.project_id)
        response = _project_row_to_dict(row)
        response["timeline_status_updates"] = timeline_status_updates
        response["task_deadlines_updated"] = task_deadlines_updated
        return response
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.patch("/tasks/{task_id}/status")
def update_task_status(
    task_id: int,
    payload: TaskStatusUpdateRequest,
    user=Depends(get_current_user),
):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})
    next_status = _normalize_task_status(payload.status)

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_task_move_access(cur, current_employee, task_id)
        user_id = str(current_employee.get("employee_id") or current_employee.get("id") or "")
        task_columns = _get_table_columns(cur, "task")
        if "task_id" not in task_columns or "status" not in task_columns:
            raise HTTPException(status_code=400, detail="Task status is not supported by the current schema.")
        cur.execute(
            f"""
            SELECT t.project_id
            FROM task t
            WHERE t.task_id = %s
            LIMIT 1
            """,
            (task_id,),
        )
        project_row = cur.fetchone()
        if not project_row:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        project_id = int(project_row[0])

        if (
            not is_project_manager(current_employee)
            and _task_status_requires_completed_dependencies(next_status)
        ):
            incomplete_dependencies = _load_incomplete_task_dependencies(cur, task_id)
            if incomplete_dependencies:
                dependency_names = ", ".join(
                    item["task_name"] for item in incomplete_dependencies[:3]
                )
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "TASK_DEPENDENCIES_INCOMPLETE",
                        "message": (
                            "This task cannot move forward until its dependency "
                            f"{'is' if len(incomplete_dependencies) == 1 else 'tasks are'} "
                            f"completed: {dependency_names}."
                        ),
                        "dependencies": incomplete_dependencies,
                    },
                )

        update_data: Dict[str, Any] = {"status": next_status}
        if "progress_percent" in task_columns:
            update_data["progress_percent"] = _task_status_progress_hint(next_status)
        if "status_updated_by" in task_columns:
            update_data["status_updated_by"] = user_id
        elif "status_changed_by" in task_columns:
            update_data["status_changed_by"] = user_id
        elif "updated_by" in task_columns:
            update_data["updated_by"] = user_id

        now = datetime.utcnow()
        if "status_updated_at" in task_columns:
            update_data["status_updated_at"] = now
        elif "status_changed_at" in task_columns:
            update_data["status_changed_at"] = now
        elif "updated_at" in task_columns:
            update_data["updated_at"] = now

        set_clause = ", ".join(f"{column} = %s" for column in update_data)
        values = list(update_data.values())

        task_name_col = _get_task_name_column(task_columns)
        returning_exprs = []
        returning_cols = []
        for col in (
            "task_id",
            "project_id",
            "name",
            "description",
            "status",
            "estimated_hours",
            "priority",
            "deadline",
            "start_days_from_kickoff",
            "duration_days",
        ):
            if col == "name":
                if task_name_col:
                    returning_exprs.append(f"{task_name_col} AS name")
                    returning_cols.append("name")
                continue
            if col in task_columns:
                returning_exprs.append(col)
                returning_cols.append(col)
        cur.execute(
            f"""
            UPDATE task
            SET {set_clause}
            WHERE task_id = %s
            RETURNING {", ".join(returning_exprs)}
            """,
            values + [task_id],
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})

        timeline_status_updates = {"activated_task_ids": [], "activated_count": 0}
        if _is_completed_task_status(next_status):
            timeline_status_updates = advance_ready_tasks(cur, project_id=project_id)

        task = dict(zip(returning_cols, row))
        if "deadline" in task:
            task["deadline"] = _serialize_task_value(task["deadline"])
        task_name = str(task.get("name") or f"Task {task_id}").strip()
        project_name = _get_project_display_name(cur, project_id)
        _notify_task_assignees(
            cur,
            task_id,
            "task_status_updated",
            f"Task status changed to {next_status}: {project_name} / {task_name}",
            task_columns,
            user_id,
        )
        completion_state = update_project_completion_state(cur, project_id)

        conn.commit()
        refresh_dw_safely(conn)

        if completion_state.get("status") not in {"completed", "closed"}:
            schedule_deadline_alert_agent(project_id=project_id)

        return {
            "task": task,
            "timeline_status_updates": timeline_status_updates,
            "project_completion": completion_state,
        }
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.post("/build-team")
def build_team(payload: TeamBuildRequest, user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee)
    finally:
        cur.close()
        release_connection(conn)

    project_name = payload.project_name.strip()
    if not project_name:
        raise HTTPException(status_code=400, detail="Project name is required.")

    if not payload.analysis:
        raise HTTPException(status_code=400, detail="Project analysis is required.")

    try:
        analysis = ProjectAnalysisOutput(**payload.analysis)
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"code": "BAD_REQUEST"}) from exc

    if not analysis.tasks:
        raise HTTPException(status_code=400, detail="Analysis has no tasks to assign.")

    try:
        result = team_builder_node(
            {
                "num_employees": payload.num_employees,
                "project_analysis": analysis.model_dump(),
                "team": {},
            }
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc

    return {
        "project_name": project_name,
        "team": result.get("team", {}),
        "num_employees": payload.num_employees,
    }


@router.post("/save-team")
def save_team(payload: TeamSaveRequest, user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, payload.project_id)
        project_columns = _get_table_columns(cur, "project")
        project_name_col = _get_project_name_column(project_columns)
        if not project_name_col:
            raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
        cur.execute(
            f"""
            SELECT project_id, {project_name_col} AS name
            FROM project
            WHERE project_id = %s
            """,
            (payload.project_id,),
        )
        project_row = cur.fetchone()
        if not project_row:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        project_name = str(project_row[1] or "Project").strip() or "Project"

        task_columns = _get_table_columns(cur, "task")
        task_name_col = _get_task_name_column(task_columns)
        if "task_id" not in task_columns or "project_id" not in task_columns or not task_name_col:
            raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})

        cur.execute(
            f"SELECT task_id, {task_name_col} AS name FROM task WHERE project_id = %s",
            (payload.project_id,),
        )
        task_rows = cur.fetchall()
        if not task_rows:
            raise HTTPException(status_code=400, detail={"code": "BAD_REQUEST"})

        task_map = {row[1]: row[0] for row in task_rows}
        task_name_by_id = {int(row[0]): str(row[1]) for row in task_rows}
        task_ids = [row[0] for row in task_rows]
        task_skills_by_id: Dict[int, List[str]] = {int(task_id): [] for task_id in task_ids}
        task_skill_columns = _get_table_columns(cur, "task_skill")
        skill_columns = _get_table_columns(cur, "skill")
        if (
            task_skill_columns
            and "task_id" in task_skill_columns
            and "skill_id" in task_skill_columns
            and "skill_id" in skill_columns
            and "skill_name" in skill_columns
        ):
            cur.execute(
                """
                SELECT ts.task_id, s.skill_name
                FROM task_skill ts
                JOIN skill s ON s.skill_id = ts.skill_id
                WHERE ts.task_id = ANY(%s)
                """,
                (task_ids,),
            )
            for task_id, skill_name in cur.fetchall():
                if task_id is not None and skill_name:
                    task_skills_by_id.setdefault(int(task_id), []).append(str(skill_name))
        employee_task_columns = _get_table_columns(cur, "employee_task")
        employee_task_employee_col = _get_employee_link_column(employee_task_columns)
        if "task_id" not in employee_task_columns or not employee_task_employee_col:
            raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})

        cur.execute(
            f"""
            SELECT {employee_task_employee_col}, task_id
            FROM employee_task
            WHERE task_id = ANY(%s)
            """,
            (task_ids,),
        )
        existing_assignments = {
            (str(emp_id), int(task_id))
            for emp_id, task_id in cur.fetchall()
            if emp_id is not None and task_id is not None
        }

        cur.execute("SELECT employee_id, full_name, email FROM employee")
        emp_rows = cur.fetchall()
        valid_emp_ids = set()
        emp_by_name = {}
        emp_by_email = {}
        for emp_id, name, email in emp_rows:
            emp_text = str(emp_id)
            valid_emp_ids.add(emp_text)
            if name:
                key = str(name).strip().lower()
                if key and key not in emp_by_name:
                    emp_by_name[key] = emp_text
            if email:
                key = str(email).strip().lower()
                if key and key not in emp_by_email:
                    emp_by_email[key] = emp_text

        valid_emp_ids = get_task_assignable_employee_ids(cur, list(valid_emp_ids))
        employee_skills_by_id = _load_employee_skills_map(cur, list(valid_emp_ids))
        assignments = []
        assignment_match_payloads = []
        assignment_keys = set()
        team_emp_ids = set()
        for member in payload.team:
            raw_emp_id = str(member.employee_id or "").strip()
            emp_id = raw_emp_id if raw_emp_id in valid_emp_ids else None
            if not emp_id and member.employee_email:
                emp_id = emp_by_email.get(str(member.employee_email).strip().lower())
            if not emp_id and member.employee_filename:
                emp_id = emp_by_name.get(str(member.employee_filename).strip().lower())
            if not emp_id:
                continue
            team_emp_ids.add(str(emp_id))
            for assignment in member.assignments:
                task_id = task_map.get(assignment.task_name)
                if task_id:
                    key = (str(emp_id), int(task_id))
                    if key in assignment_keys:
                        continue
                    assignment_keys.add(key)
                    assignments.append(key)
                    saved_match = {
                        "skills_match": assignment.skills_match or [],
                        "missing_skills": assignment.missing_skills or [],
                        "semantic_match_score": float(assignment.semantic_match_score or 0),
                    }
                    if (
                        saved_match["semantic_match_score"] <= 0
                        or (
                            not saved_match["skills_match"]
                            and not saved_match["missing_skills"]
                        )
                    ):
                        saved_match = _calculate_skill_match(
                            task_skills_by_id.get(int(task_id), []),
                            employee_skills_by_id.get(str(emp_id), set()),
                        )
                    assignment_match_payloads.append(
                        (
                            payload.project_id,
                            int(task_id),
                            str(emp_id),
                            json.dumps(saved_match["skills_match"]),
                            json.dumps(saved_match["missing_skills"]),
                            float(saved_match["semantic_match_score"] or 0),
                        )
                    )

        # Clear existing assignments for this project.
        cur.execute(
            "DELETE FROM employee_task WHERE task_id = ANY(%s)",
            (task_ids,),
        )
        _ensure_team_assignment_match_table(cur)
        cur.execute(
            "DELETE FROM team_assignment_match WHERE project_id = %s",
            (payload.project_id,),
        )

        if assignments:
            cur.executemany(
                f"""
                INSERT INTO employee_task ({employee_task_employee_col}, task_id)
                VALUES (%s, %s)
                ON CONFLICT DO NOTHING
                """,
                assignments,
            )
            cur.executemany(
                """
                INSERT INTO team_assignment_match (
                    project_id,
                    task_id,
                    employee_id,
                    skills_match,
                    missing_skills,
                    semantic_match_score,
                    updated_at
                )
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, CURRENT_TIMESTAMP)
                ON CONFLICT (project_id, task_id, employee_id)
                DO UPDATE SET
                    skills_match = EXCLUDED.skills_match,
                    missing_skills = EXCLUDED.missing_skills,
                    semantic_match_score = EXCLUDED.semantic_match_score,
                    updated_at = CURRENT_TIMESTAMP
                """,
                assignment_match_payloads,
            )

        if "owner_employee_id" in task_columns:
            primary_by_task: Dict[int, str] = {}
            for employee_id, task_id in assignments:
                primary_by_task.setdefault(int(task_id), str(employee_id))
            cur.executemany(
                "UPDATE task SET owner_employee_id = %s WHERE task_id = %s",
                [
                    (primary_by_task.get(int(task_id)), int(task_id))
                    for task_id in task_ids
                ],
            )

        new_assignments = [item for item in assignments if item not in existing_assignments]
        for employee_id, task_id in new_assignments:
            _insert_notification(
                cur,
                employee_id,
                "task_assigned",
                _build_task_assignment_notification_title(
                    project_name=project_name,
                    task_name=task_name_by_id.get(task_id, "Task"),
                ),
            )

        removed_assignments = [item for item in existing_assignments if item not in assignments]
        for employee_id, task_id in removed_assignments:
            _insert_notification(
                cur,
                employee_id,
                "task_unassigned",
                f"You have been unassigned from task: {task_name_by_id.get(task_id, 'Task')} in project {project_name}"
            )

        # Persist team members on the project (if a join table exists).
        member_table, emp_col = _find_project_member_table(cur)
        if member_table and emp_col and team_emp_ids:
            cur.execute(
                f"DELETE FROM {member_table} WHERE project_id = %s",
                (payload.project_id,),
            )
            cur.executemany(
                f"INSERT INTO {member_table} (project_id, {emp_col}) VALUES (%s, %s)",
                [(payload.project_id, emp_id) for emp_id in sorted(team_emp_ids)],
            )

        conn.commit()
        schedule_deadline_alert_agent(project_id=payload.project_id)
        return {"saved": len(assignments)}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.post("/send-learning-paths")
def send_learning_paths(
    payload: SendLearningPathsRequest, user=Depends(get_current_user)
):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    if not payload.team:
        raise HTTPException(status_code=400, detail="Team data is required.")

    employees = _generate_learning_path_employees(
        [member.model_dump() for member in payload.team]
    )

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee)
        result = _send_generated_learning_paths(cur, employees)
        conn.commit()
        return result
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.post("/{project_id}/report")
def generate_project_report(project_id: int, user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, project_id)
        generated_by = current_employee.get("employee_id") or current_employee.get("id") or user.get("id")
        report = build_project_report(cur, project_id, generated_by=generated_by)
        report = save_project_report(cur, report)
        conn.commit()
        return {"report": report}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.get("/{project_id}/report")
def get_latest_project_report(project_id: int, user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, project_id)
        report = load_latest_project_report(cur, project_id)
        if not report:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        return {"report": report}
    finally:
        cur.close()
        release_connection(conn)


@router.get("/notifications/me")
def list_my_notifications(user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        # Fail soft for inbox reads when the DB pool is temporarily exhausted.
        return {"notifications": []}
    cur = conn.cursor()

    try:
        employee_identifiers = _current_employee_identifiers(cur, user)
        if not employee_identifiers:
            return {"notifications": []}
        cur.execute(
            """
            SELECT id, employee_id, type, title, is_read, created_at
            FROM notifications
            WHERE employee_id::text = ANY(%s)
            ORDER BY created_at DESC, id DESC
            """,
            (employee_identifiers,),
        )
        rows = cur.fetchall()
        return {"notifications": [_notification_row_to_dict(row) for row in rows]}
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.post("/alerts/run")
def run_my_alerts(payload: AlertRunRequest, user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, payload.project_id)
    finally:
        cur.close()
        release_connection(conn)

    if payload.project_id is not None:
        pass

    try:
        return run_deadline_alert_agent(
            project_id=payload.project_id,
            due_soon_days=payload.due_soon_days,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc


@router.get("/alerts/me")
def list_my_alerts(user=Depends(get_current_user)):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        # Fail soft for alerts so transient DB pool issues do not break the whole inbox UI.
        return {"alerts": []}
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        alert_columns = _get_table_columns(cur, "alert")
        if not alert_columns or "alert_id" not in alert_columns:
            return {"alerts": []}

        parts = _build_alert_query_parts(cur, alert_columns)
        query = f"""
            SELECT {parts["select"]}
            FROM alert a
            {parts["joins"]}
        """
        where_parts: List[str] = []
        params: List[Any] = []

        if is_project_manager(current_employee):
            manager_id = str(current_employee.get("employee_id") or current_employee.get("id") or "").strip()
            if (
                not manager_id
                or not parts["project_join"]
                or "manager_id" not in parts["project_columns"]
            ):
                return {"alerts": []}
            where_parts.append("p.manager_id::text = %s")
            params.append(manager_id)
            active_project_condition = _active_project_alert_condition(parts["project_columns"])
            if active_project_condition:
                where_parts.append(active_project_condition)
        else:
            # Review requests are actionable only by the manager of the project.
            # The alert's employee_id identifies the submitter, so without this
            # restriction the submitting employee would see their own request.
            if "alert_type" in alert_columns:
                where_parts.append(
                    "COALESCE(a.alert_type::text, '') <> 'task_needs_review'"
                )

            employee_identifiers = _current_employee_identifiers(cur, user)
            if not employee_identifiers or "employee_id" not in alert_columns:
                return {"alerts": []}
            # Employee alerts are private per-recipient. Task or project access
            # does not grant access to another assignee's alert record.
            where_parts.append("a.employee_id::text = ANY(%s)")
            params.append(employee_identifiers)
            if parts["task_join"]:
                where_parts.append("(a.task_id IS NULL OR t.task_id IS NOT NULL)")
            if parts["project_ref"] and parts["project_join"]:
                where_parts.append(f"({parts['project_ref']} IS NULL OR p.project_id IS NOT NULL)")
                active_project_condition = _active_project_alert_condition(parts["project_columns"])
                if active_project_condition:
                    where_parts.append(
                        f"({parts['project_ref']} IS NULL OR ({active_project_condition}))"
                    )
            unresolved_condition = _unresolved_alert_condition(alert_columns)
            if unresolved_condition:
                where_parts.append(unresolved_condition)

        if where_parts:
            query += " WHERE " + " AND ".join(where_parts)

        order_parts = []
        if "is_resolved" in alert_columns:
            order_parts.append("a.is_resolved ASC")
        elif "status" in alert_columns:
            order_parts.append("CASE WHEN LOWER(COALESCE(a.status::text, '')) IN ('resolved', 'closed') THEN 1 ELSE 0 END ASC")
        elif "resolved_at" in alert_columns:
            order_parts.append("a.resolved_at ASC NULLS FIRST")
        if "alert_date" in alert_columns:
            order_parts.append("a.alert_date DESC")
        if "alert_id" in alert_columns:
            order_parts.append("a.alert_id DESC")
        if order_parts:
            query += " ORDER BY " + ", ".join(order_parts)

        cur.execute(query, params)
        rows = cur.fetchall()
        cols = [desc[0] for desc in cur.description]
        serialized = []
        for raw_row in rows:
            row_dict = dict(zip(cols, raw_row))
            if "is_resolved" not in row_dict:
                status_value = str(row_dict.get("status") or "").strip().lower()
                row_dict["is_resolved"] = bool(row_dict.get("resolved_at")) or status_value in {"resolved", "closed"}
            serialized.append(_alert_row_to_dict(row_dict))
        return {"alerts": serialized}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


def _resolve_alert_for_manager(
    alert_id: int,
    resolution_note: Optional[str],
    user,
    next_status: Optional[str] = None,
) -> Dict[str, Any]:
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        current_employee = fetch_current_employee(cur, user)
        if not is_project_manager(current_employee):
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN"})

        alert_columns = _get_table_columns(cur, "alert")
        if not alert_columns or "alert_id" not in alert_columns:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})

        alert_columns = _ensure_alert_resolution_columns(cur, alert_columns)
        parts = _build_alert_query_parts(cur, alert_columns)
        # Step 1: Fetch the alert itself to get its project_id
        project_columns = parts.get("project_columns", set())
        manager_id = str(current_employee.get("employee_id") or current_employee.get("id") or "").strip()
        if not manager_id:
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN"})

        # Build a minimal query: just get the project_id from the alert (or via task)
        project_ref = parts.get("project_ref")
        if not project_ref:
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN"})

        cur.execute(
            f"""
            SELECT {project_ref} AS project_id
            FROM alert a
            {parts["joins"]}
            WHERE a.alert_id = %s
            LIMIT 1
            """,
            (alert_id,),
        )
        ref_row = cur.fetchone()
        if not ref_row:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        alert_project_id = ref_row[0]
        if alert_project_id is None:
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN"})

        # Step 2: Verify the current user is the project manager for this project
        if "manager_id" not in project_columns:
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN"})
        cur.execute(
            "SELECT manager_id::text FROM project WHERE project_id = %s LIMIT 1",
            (alert_project_id,),
        )
        proj_row = cur.fetchone()
        if not proj_row or str(proj_row[0] or "").strip() != manager_id:
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN"})

        current_alert_row = _fetch_alert_row(cur, alert_id, alert_columns)
        if not current_alert_row:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        current_alert = _alert_row_to_dict(current_alert_row)
        if str(current_alert.get("alert_type") or "") == "burnout_warning":
            overloaded_employee_id = current_alert.get("employee_id")
            workload = calculate_employee_workload(cur, overloaded_employee_id)
            workload_hours = workload["required_daily_hours"]
            workload_state = workload["busy_status"]
            if workload_state == "Overloaded":
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "WORKLOAD_STILL_HIGH",
                        "message": (
                            f"Workload is still {workload_hours:g} hours/day. "
                            "Reassign a task or extend its deadline before resolving this alert."
                        ),
                        "workload_hours": workload_hours,
                        "workload_status": workload_state,
                    },
                )

        updates = []
        update_params: List[Any] = []
        if "is_resolved" in alert_columns:
            updates.append("is_resolved = TRUE")
        if "status" in alert_columns:
            updates.append("status = %s")
            update_params.append("resolved")
        if "resolved_at" in alert_columns:
            updates.append("resolved_at = CURRENT_TIMESTAMP")
        if "resolved_by" in alert_columns:
            updates.append("resolved_by = %s")
            update_params.append(manager_id)
        if "resolution_note" in alert_columns and resolution_note is not None:
            updates.append("resolution_note = %s")
            update_params.append(resolution_note)

        if not updates:
            raise HTTPException(status_code=400, detail="Alert resolution is not supported by the current schema.")

        resolution_conditions = ["alert_id = %s"]
        if "is_resolved" in alert_columns:
            resolution_conditions.append("COALESCE(is_resolved, FALSE) = FALSE")
        elif "status" in alert_columns:
            resolution_conditions.append(
                "COALESCE(LOWER(status::text), 'open') NOT IN ('resolved', 'closed')"
            )
        elif "resolved_at" in alert_columns:
            resolution_conditions.append("resolved_at IS NULL")

        cur.execute(
            f"""
            UPDATE alert
            SET {', '.join(updates)}
            WHERE {' AND '.join(resolution_conditions)}
            """,
            update_params + [alert_id],
        )
        if cur.rowcount == 0:
            existing_row = _fetch_alert_row(cur, alert_id, alert_columns)
            if not existing_row:
                raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
            # Resolving an already-resolved alert is a successful no-op. This
            # prevents duplicate notifications from retries or double clicks.
            conn.commit()
            return {"alert": _alert_row_to_dict(existing_row)}

        row_dict = _fetch_alert_row(cur, alert_id, alert_columns)
        if not row_dict:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})

        alert_dict = _alert_row_to_dict(row_dict)
        alert_type = str(alert_dict.get("alert_type") or "")
        requested_next_status = next_status or (
            "Completed" if alert_type == "task_needs_review" else None
        )
        if (
            alert_type in {
                "task_blocked",
                "task_needs_review",
                "task_overdue",
                "task_critical_path_delay",
            }
            and alert_dict.get("task_id") is not None
            and requested_next_status
        ):
            task_columns = _get_table_columns(cur, "task")
            resolved_next_status = _normalize_task_status(requested_next_status)
            task_updates: Dict[str, Any] = {}
            if "status" in task_columns:
                task_updates["status"] = resolved_next_status
            if "progress_percent" in task_columns:
                task_updates["progress_percent"] = _task_status_progress_hint(resolved_next_status)
            if "updated_at" in task_columns:
                task_updates["updated_at"] = datetime.utcnow()
            if task_updates:
                task_set_clause = ", ".join(f"{column} = %s" for column in task_updates)
                cur.execute(
                    f"UPDATE task SET {task_set_clause} WHERE task_id = %s",
                    list(task_updates.values()) + [alert_dict["task_id"]],
                )

        if alert_dict.get("employee_id"):
            task_name = alert_dict.get("task_name") or "your task"
            project_name = alert_dict.get("project_name") or "your project"
            resolver_name = (
                str(current_employee.get("full_name") or current_employee.get("name") or "").strip()
                or "Project manager"
            )
            note_part = f' Manager note: "{resolution_note.strip()}"' if resolution_note and resolution_note.strip() else ""
            notification_title = (
                f"{resolver_name} resolved the alert for task '{task_name}' in project '{project_name}'.{note_part}"
            )
            _insert_notification(
                cur,
                alert_dict["employee_id"],
                "alert_resolved",
                notification_title,
                is_read=True,
            )

        conn.commit()
        return {"alert": alert_dict}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.patch("/alerts/resolve")
def resolve_my_alert(payload: AlertResolveRequest, user=Depends(get_current_user)):
    return _resolve_alert_for_manager(
        payload.alert_id,
        _get_resolution_note(payload),
        user,
        _get_next_status(payload),
    )


@router.patch("/alerts/{alert_id}/resolve")
def resolve_alert_by_id(
    alert_id: int,
    payload: AlertResolveBody,
    user=Depends(get_current_user),
):
    return _resolve_alert_for_manager(
        alert_id,
        _get_resolution_note(payload),
        user,
        _get_next_status(payload),
    )


@router.patch("/notifications/read")
def mark_notification_read(
    payload: NotificationReadRequest, user=Depends(get_current_user)
):
    if not user.get("id"):
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})

    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()

    try:
        employee_identifiers = _current_employee_identifiers(cur, user)
        if not employee_identifiers:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        cur.execute(
            """
            UPDATE notifications
            SET is_read = TRUE
            WHERE id = %s AND employee_id::text = ANY(%s)
            RETURNING id, employee_id, type, title, is_read, created_at
            """,
            (payload.notification_id, employee_identifiers),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        conn.commit()
        return {"notification": _notification_row_to_dict(row)}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)
