from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.alert_agent import schedule_deadline_alert_agent
from app.auth_guard import get_current_user
from app.db import get_connection, release_connection
from app.dw import refresh_dw_safely
from app.permissions import (
    ensure_project_management_access,
    ensure_task_move_access,
    ensure_task_view_access,
    fetch_current_employee,
    get_accessible_project_ids,
    get_role_name_select_expression,
    is_project_manager,
    is_project_manager_role,
    is_task_assignable_employee,
)
from app.project_completion import update_project_completion_state
from app.project_work_style.storage import load_work_style_reports
from app.task_utils import (
    calculate_employee_workload,
    get_table_columns,
    get_task_name_column as _get_task_name_column,
    get_project_name_column as _get_project_name_column,
    get_employee_link_column,
    project_workload_with_additional_task,
    working_days_left,
    workload_status,
)
from app.recommendation_service import rank_candidates
from app.skill_matching import upsert_task_skill_vectors


router = APIRouter(prefix="/tasks", tags=["tasks"])

COMPLETED_STATUSES = {"completed", "complete", "done", "closed"}


class TaskCreateRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    title: str = Field(..., min_length=1, max_length=150)
    description: Optional[str] = ""
    category: Optional[str] = None
    status: Optional[str] = "Not Started"
    priority: Optional[str] = "Medium"
    progress: Optional[int] = Field(0, ge=0, le=100)
    deadline: Optional[str] = None
    assignee_ids: List[str] = Field(default_factory=list)
    skills: List[str] = Field(default_factory=list)


class TaskUpdateRequest(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=150)
    description: Optional[str] = None
    category: Optional[str] = None
    status: Optional[str] = None
    priority: Optional[str] = None
    progress: Optional[int] = Field(None, ge=0, le=100)
    deadline: Optional[str] = None
    assignee_ids: Optional[List[str]] = None
    skills: Optional[List[str]] = None


class TaskBlockerRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)


class TaskAssigneeRequest(BaseModel):
    employee_id: str = Field(..., min_length=1)
    add_to_project_if_missing: bool = False


# _get_task_name_column, _get_project_name_column are imported from app.task_utils above.


def _serialize(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _status_key(value: Any) -> str:
    return str(value or "").strip().replace("_", " ").lower()


def _normalize_task_status(value: Any) -> str:
    normalized = _status_key(value)
    aliases = {
        "": "Not Started",
        "todo": "Not Started",
        "to do": "Not Started",
        "not started": "Not Started",
        "pending": "Not Started",
        "new": "Not Started",
        "progress": "In Progress",
        "in progress": "In Progress",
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
    return aliases.get(normalized, str(value or "Not Started").strip() or "Not Started")


def _status_progress_hint(status_value: Any) -> int:
    normalized = _status_key(status_value)
    if normalized in COMPLETED_STATUSES:
        return 100
    if normalized in {"review", "in review", "qa"}:
        return 80
    if normalized in {"in progress", "progress", "doing"}:
        return 55
    if normalized == "blocked":
        return 35
    if normalized in {"delayed", "delay"}:
        return 45
    return 10


def _parse_date(value: Optional[str]) -> Any:
    if value is None or str(value).strip() == "":
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Deadline must be a valid date.") from exc


def _fetch_task_project_id(cur, task_id: int) -> int:
    cur.execute("SELECT project_id FROM task WHERE task_id = %s LIMIT 1", (task_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "NOT_FOUND"})
    return int(row[0])


def _fetch_task_status(cur, task_id: int) -> str:
    task_columns = get_table_columns(cur, "task")
    if "status" not in task_columns:
        return "Not Started"
    cur.execute("SELECT status FROM task WHERE task_id = %s LIMIT 1", (task_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "NOT_FOUND"})
    return _normalize_task_status(row[0])


def _project_name(cur, project_id: int) -> str:
    project_columns = get_table_columns(cur, "project")
    name_col = _get_project_name_column(project_columns)
    if not name_col:
        return f"Project {project_id}"
    cur.execute(f"SELECT {name_col} FROM project WHERE project_id = %s", (project_id,))
    row = cur.fetchone()
    return str(row[0] or f"Project {project_id}") if row else f"Project {project_id}"


def _employee_exists(cur, employee_id: str) -> bool:
    cur.execute(
        "SELECT 1 FROM employee WHERE employee_id::text = %s LIMIT 1",
        (str(employee_id),),
    )
    return cur.fetchone() is not None


def _insert_notification(cur, employee_id: str, notif_type: str, title: str) -> None:
    notification_columns = get_table_columns(cur, "notifications")
    if not {"employee_id", "type", "title"}.issubset(notification_columns):
        return
    cur.execute(
        "INSERT INTO notifications (employee_id, type, title) VALUES (%s, %s, %s)",
        (str(employee_id), notif_type, title),
    )


def _open_alert_condition(alert_columns: Set[str]) -> str:
    if "is_resolved" in alert_columns:
        return "COALESCE(is_resolved, FALSE) = FALSE"
    if "status" in alert_columns:
        return "COALESCE(LOWER(status::text), 'open') NOT IN ('resolved', 'closed')"
    if "resolved_at" in alert_columns:
        return "resolved_at IS NULL"
    return "TRUE"


def _insert_task_blocked_alert(
    cur,
    task_id: int,
    project_id: int,
    employee_id: str,
    reason: str,
) -> Optional[int]:
    alert_columns = get_table_columns(cur, "alert")
    if not {"task_id", "project_id", "message", "alert_type"}.issubset(alert_columns):
        return None

    open_condition = _open_alert_condition(alert_columns)
    select_expr = "alert_id" if "alert_id" in alert_columns else "1"
    if "employee_id" in alert_columns:
        cur.execute(
            f"""
            SELECT {select_expr}
            FROM alert
            WHERE task_id = %s
              AND project_id = %s
              AND employee_id = %s
              AND alert_type::text = %s
              AND {open_condition}
            LIMIT 1
            """,
            (task_id, project_id, str(employee_id), "task_blocked"),
        )
    else:
        cur.execute(
            f"""
            SELECT {select_expr}
            FROM alert
            WHERE task_id = %s
              AND project_id = %s
              AND alert_type::text = %s
              AND {open_condition}
            LIMIT 1
            """,
            (task_id, project_id, "task_blocked"),
    )
    row = cur.fetchone()
    if row:
        return int(row[0]) if "alert_id" in alert_columns else None

    insert_data = {
        "task_id": task_id,
        "project_id": project_id,
        "message": reason,
        "alert_type": "task_blocked",
        "severity": "high",
        "employee_id": str(employee_id),
        "status": "open",
    }
    insert_columns = [column for column in insert_data if column in alert_columns]
    returning_sql = " RETURNING alert_id" if "alert_id" in alert_columns else ""
    placeholders = ", ".join(["%s"] * len(insert_columns))
    cur.execute(
        f"""
        INSERT INTO alert ({", ".join(insert_columns)})
        VALUES ({placeholders})
        ON CONFLICT DO NOTHING
        {returning_sql}
        """,
        [insert_data[column] for column in insert_columns],
    )
    returned = cur.fetchone() if returning_sql else None
    return int(returned[0]) if returned else None


def _insert_task_review_alert(
    cur,
    task_id: int,
    project_id: int,
    employee_id: str,
    task_name: str,
    employee_name: str,
) -> Optional[int]:
    alert_columns = get_table_columns(cur, "alert")
    if not {"task_id", "project_id", "message", "alert_type"}.issubset(alert_columns):
        return None

    open_condition = _open_alert_condition(alert_columns)
    select_expr = "alert_id" if "alert_id" in alert_columns else "1"
    cur.execute(
        f"""
        SELECT {select_expr}
        FROM alert
        WHERE task_id = %s
          AND project_id = %s
          AND alert_type::text = %s
          AND {open_condition}
        LIMIT 1
        """,
        (task_id, project_id, "task_needs_review"),
    )
    row = cur.fetchone()
    if row:
        return int(row[0]) if "alert_id" in alert_columns else None

    submitter = employee_name.strip() or "An employee"
    message = f"{submitter} moved {task_name or f'Task {task_id}'} to Review. Please review and approve it as Done."
    insert_data = {
        "task_id": task_id,
        "project_id": project_id,
        "message": message,
        "alert_type": "task_needs_review",
        "severity": "medium",
        "employee_id": str(employee_id),
        "status": "open",
    }
    insert_columns = [column for column in insert_data if column in alert_columns]
    returning_sql = " RETURNING alert_id" if "alert_id" in alert_columns else ""
    placeholders = ", ".join(["%s"] * len(insert_columns))
    cur.execute(
        f"""
        INSERT INTO alert ({", ".join(insert_columns)})
        VALUES ({placeholders})
        ON CONFLICT DO NOTHING
        {returning_sql}
        """,
        [insert_data[column] for column in insert_columns],
    )
    returned = cur.fetchone() if returning_sql else None
    return int(returned[0]) if returned else None


def _resolve_task_review_alerts(cur, task_id: int, project_id: int) -> int:
    alert_columns = get_table_columns(cur, "alert")
    if not {"task_id", "project_id", "alert_type"}.issubset(alert_columns):
        return 0

    updates = []
    params: List[Any] = []
    if "is_resolved" in alert_columns:
        updates.append("is_resolved = TRUE")
    if "status" in alert_columns:
        updates.append("status = %s")
        params.append("resolved")
    if "resolved_at" in alert_columns:
        updates.append("resolved_at = CURRENT_TIMESTAMP")
    if "resolution_note" in alert_columns:
        updates.append("resolution_note = COALESCE(resolution_note, %s)")
        params.append("Task marked completed by the project manager.")
    if not updates:
        return 0

    open_condition = _open_alert_condition(alert_columns)
    cur.execute(
        f"""
        UPDATE alert
        SET {", ".join(updates)}
        WHERE task_id = %s
          AND project_id = %s
          AND alert_type::text = %s
          AND {open_condition}
        """,
        params + [task_id, project_id, "task_needs_review"],
    )
    return int(cur.rowcount or 0)


def _task_assignee_ids(cur, task_id: int) -> List[str]:
    employee_task_columns = get_table_columns(cur, "employee_task")
    employee_col = get_employee_link_column(employee_task_columns)
    values: List[str] = []
    has_assignment_table = "task_id" in employee_task_columns and bool(employee_col)
    if has_assignment_table:
        cur.execute(
            f"SELECT {employee_col} FROM employee_task WHERE task_id = %s",
            (task_id,),
        )
        values.extend(str(row[0]) for row in cur.fetchall() if row[0] is not None)
    # employee_task is canonical whenever it exists. Reading the legacy owner
    # alongside it can resurrect an employee who was already unassigned.
    task_columns = get_table_columns(cur, "task")
    if not has_assignment_table and "owner_employee_id" in task_columns:
        cur.execute("SELECT owner_employee_id FROM task WHERE task_id = %s", (task_id,))
        row = cur.fetchone()
        if row and row[0] is not None:
            values.append(str(row[0]))
    seen = set()
    result = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return [
        employee_id
        for employee_id in result
        if is_task_assignable_employee(cur, employee_id)
    ]


def _replace_assignees(cur, task_id: int, employee_ids: List[str]) -> None:
    employee_task_columns = get_table_columns(cur, "employee_task")
    employee_col = get_employee_link_column(employee_task_columns)
    task_columns = get_table_columns(cur, "task")
    clean_ids = []
    for employee_id in employee_ids or []:
        text = str(employee_id or "").strip()
        if text and text not in clean_ids:
            clean_ids.append(text)
    for employee_id in clean_ids:
        if not _employee_exists(cur, employee_id):
            raise HTTPException(status_code=404, detail="Assignee not found.")
        if not is_task_assignable_employee(cur, employee_id):
            raise HTTPException(
                status_code=400,
                detail="Project managers cannot be assigned to tasks.",
            )
    if "task_id" in employee_task_columns and employee_col:
        cur.execute("DELETE FROM employee_task WHERE task_id = %s", (task_id,))
        if clean_ids:
            cur.executemany(
                f"""
                INSERT INTO employee_task ({employee_col}, task_id)
                VALUES (%s, %s)
                ON CONFLICT DO NOTHING
                """,
                [(employee_id, task_id) for employee_id in clean_ids],
            )
    if "owner_employee_id" in task_columns:
        cur.execute(
            "UPDATE task SET owner_employee_id = %s WHERE task_id = %s",
            (clean_ids[0] if clean_ids else None, task_id),
        )


def _task_detail(cur, task_id: int) -> Dict[str, Any]:
    task_columns = get_table_columns(cur, "task")
    project_columns = get_table_columns(cur, "project")
    task_name_col = _get_task_name_column(task_columns)
    project_name_col = _get_project_name_column(project_columns)
    if not task_name_col:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    select_cols = [
        "t.task_id",
        "t.project_id",
        f"t.{task_name_col} AS task_name",
        f"p.{project_name_col} AS project_name" if project_name_col else "NULL AS project_name",
        "t.description" if "description" in task_columns else "NULL AS description",
        "t.status" if "status" in task_columns else "NULL AS status",
        "t.progress_percent AS progress" if "progress_percent" in task_columns else "0 AS progress",
        "t.priority" if "priority" in task_columns else "NULL AS priority",
        "t.deadline" if "deadline" in task_columns else "NULL AS deadline",
        "t.estimated_hours" if "estimated_hours" in task_columns else "NULL AS estimated_hours",
        "t.duration_days" if "duration_days" in task_columns else "1 AS duration_days",
        "t.category" if "category" in task_columns else "NULL AS category",
        "t.tag" if "tag" in task_columns else "NULL AS tag",
        "t.owner_employee_id" if "owner_employee_id" in task_columns else "NULL AS owner_employee_id",
    ]
    cur.execute(
        f"""
        SELECT {", ".join(select_cols)}
        FROM task t
        JOIN project p ON p.project_id = t.project_id
        WHERE t.task_id = %s
        LIMIT 1
        """,
        (task_id,),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
    task = dict(zip([desc[0] for desc in cur.description], row))
    task["deadline"] = _serialize(task.get("deadline"))
    task["progress"] = int(float(task.get("progress") or 0))
    task["assignees"] = _load_assignees(cur, [task_id]).get(task_id, [])
    task["skills"] = _load_task_skills(cur, [task_id]).get(task_id, [])
    task["dependencies"] = _load_dependencies(cur, [task_id]).get(task_id, [])
    return task


def _load_assignees(cur, task_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    result = {int(task_id): [] for task_id in task_ids}
    if not task_ids:
        return result
    employee_task_columns = get_table_columns(cur, "employee_task")
    employee_col = get_employee_link_column(employee_task_columns)
    if "task_id" not in employee_task_columns or not employee_col:
        return result
    employee_columns = get_table_columns(cur, "employee")
    role_columns = get_table_columns(cur, "role")
    department_columns = get_table_columns(cur, "department")
    role_join = "LEFT JOIN role r ON r.role_id = e.role_id" if "role_id" in employee_columns and "role_id" in role_columns else ""
    department_join = "LEFT JOIN department d ON d.department_id = e.department_id" if "department_id" in employee_columns and "department_id" in department_columns else ""
    role_expr = "r.role_name" if role_join and "role_name" in role_columns else "NULL"
    department_expr = "d.department_name" if department_join and "department_name" in department_columns else "NULL"
    cur.execute(
        f"""
        SELECT et.task_id, e.employee_id::text, e.full_name, e.email,
               {role_expr} AS role, {department_expr} AS department
        FROM employee_task et
        JOIN employee e ON e.employee_id::text = et.{employee_col}::text
        {role_join}
        {department_join}
        WHERE et.task_id = ANY(%s)
        ORDER BY e.full_name, e.email
        """,
        (task_ids,),
    )
    for task_id, employee_id, name, email, role, department in cur.fetchall():
        if is_project_manager_role(role):
            continue
        result.setdefault(int(task_id), []).append(
            {
                "id": str(employee_id),
                "employee_id": str(employee_id),
                "name": name or email or "Employee",
                "email": email or "",
                "role": role or "",
                "department": department or "",
            }
        )
    return result


def _load_task_skills(cur, task_ids: List[int]) -> Dict[int, List[str]]:
    result = {int(task_id): [] for task_id in task_ids}
    if not task_ids:
        return result
    task_skill_columns = get_table_columns(cur, "task_skill")
    skill_columns = get_table_columns(cur, "skill")
    if not {"task_id", "skill_id"}.issubset(task_skill_columns) or not {"skill_id", "skill_name"}.issubset(skill_columns):
        return result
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
    for task_id, skill_name in cur.fetchall():
        if skill_name:
            result.setdefault(int(task_id), []).append(str(skill_name))
    return result


def _load_dependencies(cur, task_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    result = {int(task_id): [] for task_id in task_ids}
    dep_columns = get_table_columns(cur, "task_dependency")
    if not {"task_id", "depends_on_task_id"}.issubset(dep_columns) or not task_ids:
        return result
    task_columns = get_table_columns(cur, "task")
    task_name_col = _get_task_name_column(task_columns)
    name_expr = f"dt.{task_name_col}" if task_name_col else "dt.task_id::text"
    cur.execute(
        f"""
        SELECT td.task_id, td.depends_on_task_id, {name_expr} AS dependency_name
        FROM task_dependency td
        JOIN task dt ON dt.task_id = td.depends_on_task_id
        WHERE td.task_id = ANY(%s)
        ORDER BY dependency_name
        """,
        (task_ids,),
    )
    for task_id, dep_id, dep_name in cur.fetchall():
        result.setdefault(int(task_id), []).append(
            {"task_id": int(dep_id), "task_name": dep_name or f"Task {dep_id}"}
        )
    return result


def _load_incomplete_dependencies(cur, task_id: int) -> List[Dict[str, Any]]:
    dep_columns = get_table_columns(cur, "task_dependency")
    if not {"task_id", "depends_on_task_id"}.issubset(dep_columns):
        return []

    task_columns = get_table_columns(cur, "task")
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


def _status_requires_completed_dependencies(status_value: Any) -> bool:
    status_key = _status_key(status_value)
    return status_key in {"in progress", "review"} or status_key in COMPLETED_STATUSES


def _employee_skills(cur, employee_ids: List[str]) -> Dict[str, List[str]]:
    result = {str(employee_id): [] for employee_id in employee_ids}
    if not employee_ids:
        return result
    employee_skill_columns = get_table_columns(cur, "employee_skill")
    employee_col = get_employee_link_column(employee_skill_columns)
    skill_columns = get_table_columns(cur, "skill")
    if not employee_col or not {"skill_id", "skill_name"}.issubset(skill_columns):
        return result
    cur.execute(
        f"""
        SELECT es.{employee_col}::text, s.skill_name
        FROM employee_skill es
        JOIN skill s ON s.skill_id = es.skill_id
        WHERE es.{employee_col}::text = ANY(%s)
        ORDER BY s.skill_name
        """,
        (employee_ids,),
    )
    for employee_id, skill in cur.fetchall():
        if skill:
            result.setdefault(str(employee_id), []).append(str(skill))
    return result


def _assignment_counts(cur, employee_ids: List[str]) -> Dict[str, int]:
    result = {str(employee_id): 0 for employee_id in employee_ids}
    if not employee_ids:
        return result
    employee_task_columns = get_table_columns(cur, "employee_task")
    employee_col = get_employee_link_column(employee_task_columns)
    if "task_id" not in employee_task_columns or not employee_col:
        return result
    cur.execute(
        f"""
        SELECT et.{employee_col}::text, COUNT(DISTINCT et.task_id)
        FROM employee_task et
        JOIN task t ON t.task_id = et.task_id
        WHERE et.{employee_col}::text = ANY(%s)
          AND COALESCE(LOWER(t.status), '') NOT IN ('completed', 'complete', 'done', 'closed')
        GROUP BY et.{employee_col}
        """,
        (employee_ids,),
    )
    for employee_id, count in cur.fetchall():
        result[str(employee_id)] = int(count or 0)
    return result


def _project_member_ids(cur, project_id: int) -> Set[str]:
    employee_task_columns = get_table_columns(cur, "employee_task")
    employee_col = get_employee_link_column(employee_task_columns)
    if "task_id" not in employee_task_columns or not employee_col:
        return set()
    cur.execute(
        f"""
        SELECT DISTINCT et.{employee_col}::text
        FROM employee_task et
        JOIN task t ON t.task_id = et.task_id
        WHERE t.project_id = %s
        """,
        (project_id,),
    )
    return {str(row[0]) for row in cur.fetchall() if row[0] is not None}


def _set_task_skills(cur, task_id: int, skills: List[str]) -> None:
    task_skill_columns = get_table_columns(cur, "task_skill")
    skill_columns = get_table_columns(cur, "skill")
    if not {"task_id", "skill_id"}.issubset(task_skill_columns) or not {"skill_id", "skill_name"}.issubset(skill_columns):
        return
    cur.execute("DELETE FROM task_skill WHERE task_id = %s", (task_id,))
    for raw_skill in skills or []:
        skill_name = str(raw_skill or "").strip()
        if not skill_name:
            continue
        cur.execute("SELECT skill_id FROM skill WHERE LOWER(skill_name) = LOWER(%s)", (skill_name,))
        row = cur.fetchone()
        if row:
            skill_id = row[0]
        else:
            cur.execute("INSERT INTO skill (skill_name) VALUES (%s) RETURNING skill_id", (skill_name,))
            skill_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO task_skill (task_id, skill_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (task_id, skill_id),
        )


def _visible_project_ids_or_403(cur, employee: Dict[str, Any]) -> Set[int]:
    project_ids = get_accessible_project_ids(cur, employee)
    return {int(project_id) for project_id in project_ids}


@router.get("")
def list_tasks(
    project_id: str = Query("all"),
    status_filter: Optional[str] = Query(None, alias="status"),
    priority: Optional[str] = None,
    assignee_id: Optional[str] = None,
    search: Optional[str] = None,
    blocked: bool = False,
    unassigned: bool = False,
    sort: str = "status",
    page: int = Query(1, ge=1),
    limit: int = Query(250, ge=1, le=500),
    user=Depends(get_current_user),
):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        accessible_project_ids = _visible_project_ids_or_403(cur, employee)
        if not accessible_project_ids:
            return {"tasks": [], "total": 0, "page": page, "limit": limit}
        selected_project_ids = accessible_project_ids
        if project_id and project_id not in {"all", "visible", "my"}:
            try:
                selected = int(project_id)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="Invalid project filter.") from exc
            if selected not in accessible_project_ids:
                raise HTTPException(status_code=403, detail={"code": "FORBIDDEN"})
            selected_project_ids = {selected}

        task_columns = get_table_columns(cur, "task")
        project_columns = get_table_columns(cur, "project")
        task_name_col = _get_task_name_column(task_columns)
        project_name_col = _get_project_name_column(project_columns)
        if not task_name_col or "project_id" not in task_columns:
            raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})

        joins = ["JOIN project p ON p.project_id = t.project_id"]
        where = [
            "t.project_id = ANY(%s)",
            "COALESCE(LOWER(p.status::text), '') NOT IN ('archived', 'completed', 'complete', 'done', 'closed')",
        ]
        params: List[Any] = [sorted(selected_project_ids)]

        if not is_project_manager(employee):
            employee_id = str(employee.get("employee_id") or employee.get("id") or "")
            employee_task_columns = get_table_columns(cur, "employee_task")
            employee_col = get_employee_link_column(employee_task_columns)
            access_parts = []
            if "owner_employee_id" in task_columns:
                access_parts.append("t.owner_employee_id::text = %s")
                params.append(employee_id)
            if "task_id" in employee_task_columns and employee_col:
                access_parts.append(
                    f"EXISTS (SELECT 1 FROM employee_task et_access WHERE et_access.task_id = t.task_id AND et_access.{employee_col}::text = %s)"
                )
                params.append(employee_id)
            if not access_parts:
                return {"tasks": [], "total": 0, "page": page, "limit": limit}
            where.append(f"({' OR '.join(access_parts)})")

        if status_filter:
            where.append("LOWER(t.status) = LOWER(%s)")
            params.append(_normalize_task_status(status_filter))
        if priority:
            where.append("LOWER(COALESCE(t.priority, '')) = LOWER(%s)")
            params.append(priority)
        if blocked:
            where.append("LOWER(COALESCE(t.status, '')) IN ('blocked', 'delayed')")
        employee_task_columns_for_filters = get_table_columns(cur, "employee_task")
        employee_col_for_filters = get_employee_link_column(employee_task_columns_for_filters)
        if unassigned and "task_id" in employee_task_columns_for_filters:
            where.append("NOT EXISTS (SELECT 1 FROM employee_task et_unassigned WHERE et_unassigned.task_id = t.task_id)")
        if assignee_id and "task_id" in employee_task_columns_for_filters and employee_col_for_filters:
            where.append(f"EXISTS (SELECT 1 FROM employee_task et_assignee WHERE et_assignee.task_id = t.task_id AND et_assignee.{employee_col_for_filters}::text = %s)")
            params.append(str(assignee_id))
        if search and search.strip():
            needle = f"%{search.strip()}%"
            where.append(
                f"""(
                    t.{task_name_col} ILIKE %s
                    OR COALESCE(t.description, '') ILIKE %s
                    OR COALESCE(t.category, '') ILIKE %s
                    OR COALESCE(t.priority, '') ILIKE %s
                    OR COALESCE(t.status, '') ILIKE %s
                    OR p.{project_name_col} ILIKE %s
                    OR EXISTS (
                        SELECT 1 FROM employee_task et_s
                        JOIN employee e_s ON e_s.employee_id::text = et_s.{employee_col_for_filters or 'employee_id'}::text
                        WHERE et_s.task_id = t.task_id
                          AND (e_s.full_name ILIKE %s OR e_s.email ILIKE %s)
                    )
                    OR EXISTS (
                        SELECT 1 FROM task_skill ts_s
                        JOIN skill s_s ON s_s.skill_id = ts_s.skill_id
                        WHERE ts_s.task_id = t.task_id
                          AND s_s.skill_name ILIKE %s
                    )
                )"""
            )
            params.extend([needle] * 9)

        order = "t.task_id DESC"
        if sort == "deadline":
            order = "t.deadline NULLS LAST, t.task_id DESC"
        elif sort == "priority":
            order = "COALESCE(t.priority, '') DESC, t.deadline NULLS LAST"
        elif sort == "alphabetical":
            order = f"t.{task_name_col} ASC"

        count_query = f"SELECT COUNT(DISTINCT t.task_id) FROM task t {' '.join(joins)} WHERE {' AND '.join(where)}"
        cur.execute(count_query, params)
        total = int(cur.fetchone()[0] or 0)

        select_cols = [
            "t.task_id",
            "t.project_id",
            f"t.{task_name_col} AS task_name",
            f"p.{project_name_col} AS project_name" if project_name_col else "NULL AS project_name",
            "t.description" if "description" in task_columns else "NULL AS description",
            "t.status" if "status" in task_columns else "NULL AS status",
            "t.progress_percent AS progress" if "progress_percent" in task_columns else "0 AS progress",
            "t.priority" if "priority" in task_columns else "NULL AS priority",
            "t.deadline" if "deadline" in task_columns else "NULL AS deadline",
            "t.category" if "category" in task_columns else "NULL AS category",
            "t.tag" if "tag" in task_columns else "NULL AS tag",
        ]
        offset = (page - 1) * limit
        cur.execute(
            f"""
            SELECT {", ".join(select_cols)}
            FROM task t
            {' '.join(joins)}
            WHERE {" AND ".join(where)}
            ORDER BY {order}
            LIMIT %s OFFSET %s
            """,
            params + [limit, offset],
        )
        rows = cur.fetchall()
        cols = [desc[0] for desc in cur.description]
        tasks = [dict(zip(cols, row)) for row in rows]
        task_ids = [int(task["task_id"]) for task in tasks]
        assignees = _load_assignees(cur, task_ids)
        skills = _load_task_skills(cur, task_ids)
        dependencies = _load_dependencies(cur, task_ids)
        for task in tasks:
            task_id_int = int(task["task_id"])
            task["deadline"] = _serialize(task.get("deadline"))
            task["progress"] = int(float(task.get("progress") or 0))
            task["assignees"] = assignees.get(task_id_int, [])
            task["skills"] = skills.get(task_id_int, [])
            task["dependencies"] = dependencies.get(task_id_int, [])
        return {"tasks": tasks, "total": total, "page": page, "limit": limit}
    finally:
        cur.close()
        release_connection(conn)


@router.post("")
def create_task(payload: TaskCreateRequest, user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, employee, payload.project_id)
        task_columns = get_table_columns(cur, "task")
        task_name_col = _get_task_name_column(task_columns)
        if not task_name_col:
            raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
        status_value = _normalize_task_status(payload.status)
        if _status_key(status_value) == "blocked":
            raise HTTPException(
                status_code=400,
                detail="Use the blocker report flow to mark a task as blocked.",
            )
        progress_value = payload.progress if payload.progress is not None else _status_progress_hint(status_value)
        data = {
            "project_id": payload.project_id,
            task_name_col: payload.title.strip(),
            "description": (payload.description or "").strip() or None,
            "status": status_value,
            "progress_percent": progress_value,
            "priority": payload.priority or "Medium",
            "category": payload.category or None,
            "tag": payload.category or None,
            "deadline": _parse_date(payload.deadline),
            "owner_employee_id": payload.assignee_ids[0] if payload.assignee_ids else None,
        }
        columns = [column for column in data if column in task_columns]
        cur.execute(
            f"""
            INSERT INTO task ({", ".join(columns)})
            VALUES ({", ".join(["%s"] * len(columns))})
            RETURNING task_id
            """,
            [data[column] for column in columns],
        )
        task_id = int(cur.fetchone()[0])
        _replace_assignees(cur, task_id, payload.assignee_ids)
        _set_task_skills(cur, task_id, payload.skills)
        project_name = _project_name(cur, payload.project_id)
        for employee_id in _task_assignee_ids(cur, task_id):
            _insert_notification(
                cur,
                employee_id,
                "task_assigned",
                f"You were assigned to {project_name}: {payload.title.strip()}",
            )
        conn.commit()
        try:
            upsert_task_skill_vectors(task_id, payload.skills)
        except Exception as exc:
            print(f"Task skill vector upsert failed for task {task_id}: {exc}")
        refresh_dw_safely(conn)
        schedule_deadline_alert_agent(project_id=payload.project_id)
        return {"task": _task_detail(cur, task_id)}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.get("/{task_id}")
def get_task(task_id: int, user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        project_id = _fetch_task_project_id(cur, task_id)
        if is_project_manager(employee):
            ensure_project_management_access(cur, employee, project_id)
        else:
            ensure_task_view_access(cur, employee, task_id)
        return {"task": _task_detail(cur, task_id)}
    finally:
        cur.close()
        release_connection(conn)


@router.patch("/{task_id}")
def update_task(task_id: int, payload: TaskUpdateRequest, user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        project_id = _fetch_task_project_id(cur, task_id)
        manager = is_project_manager(employee)
        if manager:
            ensure_project_management_access(cur, employee, project_id)
        else:
            ensure_task_move_access(cur, employee, task_id)
        task_columns = get_table_columns(cur, "task")
        task_name_col = _get_task_name_column(task_columns)
        update_data: Dict[str, Any] = {}
        if manager:
            if payload.title is not None and task_name_col:
                update_data[task_name_col] = payload.title.strip()
            if payload.description is not None and "description" in task_columns:
                update_data["description"] = payload.description.strip() or None
            if payload.category is not None:
                if "category" in task_columns:
                    update_data["category"] = payload.category.strip() or None
                if "tag" in task_columns:
                    update_data["tag"] = payload.category.strip() or None
            if payload.priority is not None and "priority" in task_columns:
                update_data["priority"] = payload.priority
            if payload.deadline is not None and "deadline" in task_columns:
                update_data["deadline"] = _parse_date(payload.deadline)
        if payload.status is not None and "status" in task_columns:
            next_status = _normalize_task_status(payload.status)
            current_status = _fetch_task_status(cur, task_id)
            if (
                manager
                and _status_key(next_status) == "blocked"
                and _status_key(current_status) != "blocked"
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Use the blocker report flow to mark a task as blocked.",
                )
            if not manager:
                if _status_key(current_status) == "blocked" and _status_key(next_status) != "blocked":
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Blocked tasks must be unblocked by the project manager.",
                    )
                if _status_key(current_status) == "delayed" or _status_key(next_status) == "delayed":
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Delayed status is controlled by the project manager.",
                    )
                if _status_requires_completed_dependencies(next_status):
                    incomplete_dependencies = _load_incomplete_dependencies(cur, task_id)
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
                if _status_key(next_status) in COMPLETED_STATUSES:
                    next_status = "Review"
            update_data["status"] = next_status
            if payload.progress is None and "progress_percent" in task_columns:
                update_data["progress_percent"] = _status_progress_hint(update_data["status"])
        if payload.progress is not None and "progress_percent" in task_columns:
            update_data["progress_percent"] = payload.progress
        if "updated_at" in task_columns:
            update_data["updated_at"] = datetime.utcnow()
        if update_data:
            set_clause = ", ".join(f"{column} = %s" for column in update_data)
            cur.execute(
                f"UPDATE task SET {set_clause} WHERE task_id = %s",
                list(update_data.values()) + [task_id],
            )
        if manager and payload.assignee_ids is not None:
            previous_assignee_ids = _task_assignee_ids(cur, task_id)
            _replace_assignees(cur, task_id, payload.assignee_ids)
            next_assignee_ids = _task_assignee_ids(cur, task_id)
            added_assignee_ids = set(next_assignee_ids) - set(previous_assignee_ids)
            for added_employee_id in added_assignee_ids:
                workload = calculate_employee_workload(cur, added_employee_id)
                projected_hours = workload["required_daily_hours"]
                projected_status = workload["busy_status"]
                if projected_status == "Overloaded":
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "code": "ASSIGNEE_WOULD_BE_OVERLOADED",
                            "message": (
                                f"This assignment would schedule the selected employee for "
                                f"{projected_hours:g} hours/day. Choose another employee or "
                                "extend the deadline first."
                            ),
                            "workload_hours": projected_hours,
                        },
                    )
            task_detail = _task_detail(cur, task_id)
            task_label = task_detail.get("task_name") or task_detail.get("name") or f"Task {task_id}"
            project_label = task_detail.get("project_name") or "your project"
            for removed_employee_id in set(previous_assignee_ids) - set(next_assignee_ids):
                _insert_notification(
                    cur,
                    removed_employee_id,
                    "task_unassigned",
                    f"You have been unassigned from {project_label}: {task_label}",
                )
            for added_employee_id in added_assignee_ids:
                _insert_notification(
                    cur,
                    added_employee_id,
                    "task_assigned",
                    f"You were assigned to {project_label}: {task_label}",
                )
        if manager and payload.skills is not None:
            _set_task_skills(cur, task_id, payload.skills)
        if (
            not manager
            and payload.status is not None
            and _status_key(update_data.get("status")) == "review"
        ):
            detail = _task_detail(cur, task_id)
            employee_id = str(employee.get("employee_id") or employee.get("id") or "")
            employee_name = str(employee.get("full_name") or employee.get("name") or "").strip()
            _insert_task_review_alert(
                cur,
                task_id,
                project_id,
                employee_id,
                str(detail.get("task_name") or detail.get("name") or f"Task {task_id}"),
                employee_name,
            )
        if (
            manager
            and payload.status is not None
            and _status_key(update_data.get("status")) in COMPLETED_STATUSES
        ):
            _resolve_task_review_alerts(cur, task_id, project_id)
        completion_state = (
            update_project_completion_state(cur, project_id)
            if payload.status is not None
            else {"changed": False}
        )
        conn.commit()
        if manager and payload.skills is not None:
            try:
                upsert_task_skill_vectors(task_id, payload.skills)
            except Exception as exc:
                print(f"Task skill vector upsert failed for task {task_id}: {exc}")
        if payload.status is not None or payload.assignee_ids is not None:
            refresh_dw_safely(conn)
        if completion_state.get("status") not in {"completed", "closed"}:
            schedule_deadline_alert_agent(project_id=project_id)
        return {"task": _task_detail(cur, task_id), "project_completion": completion_state}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.post("/{task_id}/blocker")
def report_task_blocker(task_id: int, payload: TaskBlockerRequest, user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        project_id = _fetch_task_project_id(cur, task_id)
        manager = is_project_manager(employee)
        if manager:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Project managers resolve blockers instead of reporting them.",
            )
        else:
            ensure_task_move_access(cur, employee, task_id)

        task_columns = get_table_columns(cur, "task")
        reason = str(payload.reason or "").strip()
        update_data: Dict[str, Any] = {}
        if "status" in task_columns:
            update_data["status"] = "Blocked"
        if "progress_percent" in task_columns:
            update_data["progress_percent"] = _status_progress_hint("Blocked")
        if "updated_at" in task_columns:
            update_data["updated_at"] = datetime.utcnow()
        if update_data:
            set_clause = ", ".join(f"{column} = %s" for column in update_data)
            cur.execute(
                f"UPDATE task SET {set_clause} WHERE task_id = %s",
                list(update_data.values()) + [task_id],
            )

        reporter_id = str(employee.get("employee_id") or employee.get("id") or "")
        alert_id = _insert_task_blocked_alert(cur, task_id, project_id, reporter_id, reason)

        conn.commit()
        return {"task": _task_detail(cur, task_id), "alert_id": alert_id}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.delete("/{task_id}")
def delete_task(task_id: int, user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        project_id = _fetch_task_project_id(cur, task_id)
        ensure_project_management_access(cur, employee, project_id)
        for table in ("task_progress_history", "time_log", "quality_review", "task_assignment"):
            columns = get_table_columns(cur, table)
            if "task_id" in columns:
                cur.execute(f"DELETE FROM {table} WHERE task_id = %s", (task_id,))
        dep_columns = get_table_columns(cur, "task_dependency")
        if dep_columns:
            parts = []
            params = []
            if "task_id" in dep_columns:
                parts.append("task_id = %s")
                params.append(task_id)
            if "depends_on_task_id" in dep_columns:
                parts.append("depends_on_task_id = %s")
                params.append(task_id)
            if parts:
                cur.execute(f"DELETE FROM task_dependency WHERE {' OR '.join(parts)}", params)
        if "task_id" in get_table_columns(cur, "task_skill"):
            cur.execute("DELETE FROM task_skill WHERE task_id = %s", (task_id,))
        if "task_id" in get_table_columns(cur, "employee_task"):
            cur.execute("DELETE FROM employee_task WHERE task_id = %s", (task_id,))
        if "task_id" in get_table_columns(cur, "alert"):
            cur.execute("DELETE FROM alert WHERE task_id = %s", (task_id,))
        cur.execute("DELETE FROM task WHERE task_id = %s", (task_id,))
        if cur.rowcount < 1:
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
        conn.commit()
        return {"deleted": True, "task_id": task_id}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.post("/{task_id}/assignees")
def assign_task(task_id: int, payload: TaskAssigneeRequest, user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        project_id = _fetch_task_project_id(cur, task_id)
        ensure_project_management_access(cur, employee, project_id)
        if not _employee_exists(cur, payload.employee_id):
            raise HTTPException(status_code=404, detail="Employee not found.")
        current = _task_assignee_ids(cur, task_id)
        if payload.employee_id not in current:
            _replace_assignees(cur, task_id, current + [payload.employee_id])
            task = _task_detail(cur, task_id)
            _insert_notification(
                cur,
                payload.employee_id,
                "task_assigned",
                f"You were assigned to {task.get('project_name')}: {task.get('task_name')}",
            )
        conn.commit()
        refresh_dw_safely(conn)
        return {"task": _task_detail(cur, task_id)}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.delete("/{task_id}/assignees/{employee_id}")
def unassign_task(task_id: int, employee_id: str, user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        project_id = _fetch_task_project_id(cur, task_id)
        ensure_project_management_access(cur, employee, project_id)
        current = [item for item in _task_assignee_ids(cur, task_id) if item != str(employee_id)]
        _replace_assignees(cur, task_id, current)
        task = _task_detail(cur, task_id)
        _insert_notification(
            cur,
            employee_id,
            "task_unassigned",
            f"You have been unassigned from {task.get('project_name')}: {task.get('task_name')}",
        )
        conn.commit()
        return {"task": task}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"}) from exc
    finally:
        cur.close()
        release_connection(conn)


@router.get("/{task_id}/recommended-assignees")
def recommended_assignees(task_id: int, user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        project_id = _fetch_task_project_id(cur, task_id)
        ensure_project_management_access(cur, employee, project_id)
        task = _task_detail(cur, task_id)
        employee_columns = get_table_columns(cur, "employee")
        role_columns = get_table_columns(cur, "role")
        department_columns = get_table_columns(cur, "department")
        role_join = "LEFT JOIN role r ON r.role_id = e.role_id" if "role_id" in employee_columns and "role_id" in role_columns else ""
        department_join = "LEFT JOIN department d ON d.department_id = e.department_id" if "department_id" in employee_columns and "department_id" in department_columns else ""
        role_expr = get_role_name_select_expression(cur)
        department_expr = "d.department_name" if department_join and "department_name" in department_columns else "NULL"
        role_key_expr = (
            f"LOWER(REPLACE(REPLACE(REPLACE(COALESCE({role_expr}, ''), '-', ''), '_', ''), ' ', ''))"
        )
        cur.execute(
            f"""
            SELECT e.employee_id::text, e.full_name, e.email, {role_expr} AS role, {department_expr} AS department
            FROM employee e
            {role_join}
            {department_join}
            WHERE COALESCE(e.employment_status, 'active') = 'active'
              AND {role_key_expr} NOT IN ('pm', 'projectmanager')
            ORDER BY e.full_name
            LIMIT 200
            """
        )
        rows = cur.fetchall()
        candidates = [
            {
                "employee_id": employee_id,
                "id": employee_id,
                "name": name or email or "Employee",
                "email": email or "",
                "role": role or "",
                "department": department or "",
            }
            for employee_id, name, email, role, department in rows
        ]
        employee_ids = [item["employee_id"] for item in candidates]
        skills_by_employee = _employee_skills(cur, employee_ids)
        counts = _assignment_counts(cur, employee_ids)
        work_style_by_employee = load_work_style_reports(cur, employee_ids)
        try:
            estimated_hours = (
                float(task.get("estimated_hours"))
                if task.get("estimated_hours") is not None
                else max(1.0, float(task.get("duration_days") or 1) * 8.0)
            )
        except (TypeError, ValueError):
            estimated_hours = 8.0
        progress = min(100.0, max(0.0, float(task.get("progress") or 0)))
        remaining_hours = max(0.0, estimated_hours) * (1.0 - progress / 100.0)
        task_daily_hours = round(
            remaining_hours / working_days_left(task.get("deadline")), 2
        )
        current_assignee_ids = {
            str(item.get("employee_id") or item.get("id") or "")
            for item in task.get("assignees") or []
        }
        for candidate in candidates:
            candidate["skills"] = skills_by_employee.get(candidate["employee_id"], [])
            candidate["work_style"] = work_style_by_employee.get(
                candidate["employee_id"], {}
            )
            candidate["assigned_tasks"] = counts.get(candidate["employee_id"], 0)
            workload = calculate_employee_workload(cur, candidate["employee_id"])
            current_hours = workload["required_daily_hours"]
            current_status = workload["busy_status"]
            projected_hours = (
                current_hours
                if candidate["employee_id"] in current_assignee_ids
                else project_workload_with_additional_task(
                    workload,
                    task_daily_hours,
                    start=task.get("start_date"),
                    deadline=task.get("deadline"),
                    duration_days=task.get("duration_days") or 1,
                )
            )
            candidate["workload_hours"] = current_hours
            candidate["workload_status"] = current_status
            candidate["task_daily_hours"] = task_daily_hours
            candidate["projected_workload_hours"] = projected_hours
            candidate["projected_workload_status"] = workload_status(projected_hours)
        eligible_candidates = [
            candidate
            for candidate in candidates
            if candidate.get("projected_workload_status") != "Overloaded"
        ]
        ranked = rank_candidates(
            eligible_candidates,
            task.get("skills") or [],
            _project_member_ids(cur, project_id),
            " ".join(
                str(task.get(key) or "")
                for key in ("task_name", "description", "category", "tag")
            ),
        )
        return {
            "candidates": ranked[:20],
            "required_skills": task.get("skills") or [],
            "recommendation_basis": {
                "skill_match_weight": 55,
                "workload_weight": 25,
                "work_style_weight": 10,
                "project_membership_weight": 5,
                "role_relevance_weight": 5,
                "maximum_projected_hours": 8.5,
            },
        }
    finally:
        cur.close()
        release_connection(conn)
