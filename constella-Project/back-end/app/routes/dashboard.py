from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth_guard import get_current_user
from app.db import get_connection, release_connection
from app.permissions import fetch_current_employee, is_project_manager
from app.task_utils import (
    calculate_employee_workload,
    get_table_columns as _get_table_columns,
    get_task_name_column as _get_task_name_column,
    get_project_name_column as _get_project_name_column,
    get_employee_link_column as _get_employee_link_column,
)


router = APIRouter(prefix="/dashboard", tags=["dashboard"])

COMPLETED_STATUSES = {"completed", "complete", "done", "closed"}
BLOCKED_STATUSES = {"blocked"}
DELAYED_STATUSES = {"delayed", "delay"}
ACTIVE_PROJECT_EXCLUDED = {"completed", "complete", "done", "closed", "archived", "cancelled"}


def _today() -> date:
    return datetime.utcnow().date()


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except Exception:
        return None


def _serialize_date(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _deadline_status(value: Any) -> str:
    deadline = _as_date(value)
    if deadline is None:
        return "Due Soon"
    today = _today()
    if deadline < today:
        return "Overdue"
    if deadline == today:
        return "Due Today"
    if deadline == today + timedelta(days=1):
        return "Due Tomorrow"
    return "Due Soon"


def _status_key(value: Any) -> str:
    return str(value or "").strip().replace("_", " ").lower()


def _plural_phrase(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or f'{singular}s')}"


def _is_completed(value: Any) -> bool:
    return _status_key(value) in COMPLETED_STATUSES


def _is_open_project(project: Dict[str, Any]) -> bool:
    return _status_key(project.get("status")) not in ACTIVE_PROJECT_EXCLUDED


# _get_table_columns, _get_task_name_column, _get_project_name_column,
# _get_employee_link_column are imported from app.task_utils above.


def _open_alert_condition(alert_columns: set[str], alias: str = "a") -> str:
    if "is_resolved" in alert_columns:
        return f"COALESCE({alias}.is_resolved, FALSE) = FALSE"
    if "status" in alert_columns:
        return f"COALESCE(LOWER({alias}.status::text), 'open') NOT IN ('resolved', 'closed')"
    if "resolved_at" in alert_columns:
        return f"{alias}.resolved_at IS NULL"
    return "1 = 1"


def _project_progress(tasks: List[Dict[str, Any]]) -> int:
    if not tasks:
        return 0
    completed = sum(1 for task in tasks if _is_completed(task.get("status")))
    return round((completed / len(tasks)) * 100)


def _project_health(project: Dict[str, Any], tasks: List[Dict[str, Any]], alerts: List[Dict[str, Any]]) -> str:
    today = _today()
    critical_alerts = [
        alert for alert in alerts
        if str(alert.get("severity") or "").lower() == "critical"
    ]
    overdue = [
        task for task in tasks
        if not _is_completed(task.get("status"))
        and (deadline := _as_date(task.get("deadline")))
        and deadline < today
    ]
    blocked_or_delayed = [
        task for task in tasks
        if _status_key(task.get("status")) in BLOCKED_STATUSES | DELAYED_STATUSES
    ]
    deadline = _as_date(project.get("deadline") or project.get("end_date"))
    if critical_alerts or overdue:
        return "Delayed"
    if blocked_or_delayed or alerts or (deadline and deadline <= today + timedelta(days=7)):
        return "At Risk"
    return "On Track"


def _priority_from_task(task: Dict[str, Any]) -> str:
    raw = str(task.get("priority") or "").strip()
    if raw:
        return raw
    status = _status_key(task.get("status"))
    deadline = _as_date(task.get("deadline"))
    if status in BLOCKED_STATUSES | DELAYED_STATUSES:
        return "High"
    if deadline and deadline < _today():
        return "Critical"
    if deadline and deadline <= _today() + timedelta(days=3):
        return "High"
    return "Medium"


def _load_manager_projects(cur, manager_id: str) -> List[Dict[str, Any]]:
    project_columns = _get_table_columns(cur, "project")
    name_col = _get_project_name_column(project_columns)
    if "project_id" not in project_columns or "manager_id" not in project_columns or not name_col:
        return []
    select_cols = [
        "project_id",
        f"{name_col} AS name",
        "description" if "description" in project_columns else "NULL AS description",
        "status" if "status" in project_columns else "NULL AS status",
        "start_date" if "start_date" in project_columns else "NULL AS start_date",
        "end_date" if "end_date" in project_columns else "NULL AS end_date",
        "deadline" if "deadline" in project_columns else "NULL AS deadline",
        "created_at" if "created_at" in project_columns else "NULL AS created_at",
        "completed_at" if "completed_at" in project_columns else "NULL AS completed_at",
        "closed_at" if "closed_at" in project_columns else "NULL AS closed_at",
        "close_summary" if "close_summary" in project_columns else "NULL AS close_summary",
    ]
    cur.execute(
        f"""
        SELECT {", ".join(select_cols)}
        FROM project
        WHERE manager_id::text = %s
          AND COALESCE(LOWER(status::text), '') NOT IN ('archived')
        ORDER BY project_id DESC
        """,
        (manager_id,),
    )
    cols = [desc[0] for desc in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _load_employee_projects(cur, employee_id: str) -> List[Dict[str, Any]]:
    project_columns = _get_table_columns(cur, "project")
    task_columns = _get_table_columns(cur, "task")
    employee_task_columns = _get_table_columns(cur, "employee_task")
    employee_task_employee_col = _get_employee_link_column(employee_task_columns)
    name_col = _get_project_name_column(project_columns)
    if "project_id" not in project_columns or not name_col:
        return []
    filters = []
    params: List[Any] = []
    joins = ""
    if "project_id" in task_columns and "owner_employee_id" in task_columns:
        filters.append(
            """
            EXISTS (
                SELECT 1 FROM task t_owner
                WHERE t_owner.project_id = p.project_id
                  AND t_owner.owner_employee_id::text = %s
            )
            """
        )
        params.append(employee_id)
    if "task_id" in employee_task_columns and employee_task_employee_col:
        filters.append(
            f"""
            EXISTS (
                SELECT 1
                FROM employee_task et
                JOIN task t_assigned ON t_assigned.task_id = et.task_id
                WHERE t_assigned.project_id = p.project_id
                  AND et.{employee_task_employee_col}::text = %s
            )
            """
        )
        params.append(employee_id)
    if not filters:
        return []
    select_cols = [
        "p.project_id",
        f"p.{name_col} AS name",
        "p.description" if "description" in project_columns else "NULL AS description",
        "p.status" if "status" in project_columns else "NULL AS status",
        "p.start_date" if "start_date" in project_columns else "NULL AS start_date",
        "p.end_date" if "end_date" in project_columns else "NULL AS end_date",
        "p.deadline" if "deadline" in project_columns else "NULL AS deadline",
        "p.created_at" if "created_at" in project_columns else "NULL AS created_at",
    ]
    cur.execute(
        f"""
        SELECT DISTINCT {", ".join(select_cols)}
        FROM project p
        {joins}
        WHERE ({" OR ".join(filters)})
          AND COALESCE(LOWER(p.status::text), '') NOT IN ('archived', 'completed', 'complete', 'done', 'closed')
        ORDER BY p.project_id DESC
        """,
        params,
    )
    cols = [desc[0] for desc in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _load_tasks_for_projects(cur, project_ids: List[int]) -> List[Dict[str, Any]]:
    if not project_ids:
        return []
    task_columns = _get_table_columns(cur, "task")
    name_col = _get_task_name_column(task_columns)
    if "task_id" not in task_columns or "project_id" not in task_columns or not name_col:
        return []
    select_cols = [
        "task_id",
        "project_id",
        f"{name_col} AS name",
        "status" if "status" in task_columns else "NULL AS status",
        "progress_percent" if "progress_percent" in task_columns else "0 AS progress_percent",
        "priority" if "priority" in task_columns else "NULL AS priority",
        "deadline" if "deadline" in task_columns else "NULL AS deadline",
        "owner_employee_id" if "owner_employee_id" in task_columns else "NULL AS owner_employee_id",
        "created_at" if "created_at" in task_columns else "NULL AS created_at",
        "completed_at" if "completed_at" in task_columns else "NULL AS completed_at",
    ]
    cur.execute(
        f"""
        SELECT {", ".join(select_cols)}
        FROM task
        WHERE project_id = ANY(%s)
        ORDER BY deadline NULLS LAST, task_id DESC
        """,
        (project_ids,),
    )
    cols = [desc[0] for desc in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _load_employee_tasks(cur, employee_id: str) -> List[Dict[str, Any]]:
    task_columns = _get_table_columns(cur, "task")
    employee_task_columns = _get_table_columns(cur, "employee_task")
    employee_task_employee_col = _get_employee_link_column(employee_task_columns)
    project_columns = _get_table_columns(cur, "project")
    task_name_col = _get_task_name_column(task_columns)
    project_name_col = _get_project_name_column(project_columns)
    if "task_id" not in task_columns or "project_id" not in task_columns or not task_name_col:
        return []
    filters = []
    params: List[Any] = []
    join_assignment = ""
    if "owner_employee_id" in task_columns:
        filters.append("t.owner_employee_id::text = %s")
        params.append(employee_id)
    if "task_id" in employee_task_columns and employee_task_employee_col:
        join_assignment = "LEFT JOIN employee_task et ON et.task_id = t.task_id"
        filters.append(f"et.{employee_task_employee_col}::text = %s")
        params.append(employee_id)
    if not filters:
        return []
    select_cols = [
        "t.task_id",
        "t.project_id",
        f"t.{task_name_col} AS name",
        f"p.{project_name_col} AS project_name" if project_name_col else "NULL AS project_name",
        "t.status" if "status" in task_columns else "NULL AS status",
        "t.progress_percent" if "progress_percent" in task_columns else "0 AS progress_percent",
        "t.priority" if "priority" in task_columns else "NULL AS priority",
        "t.deadline" if "deadline" in task_columns else "NULL AS deadline",
        "t.created_at" if "created_at" in task_columns else "NULL AS created_at",
        "t.completed_at" if "completed_at" in task_columns else "NULL AS completed_at",
    ]
    cur.execute(
        f"""
        SELECT DISTINCT {", ".join(select_cols)}
        FROM task t
        JOIN project p ON p.project_id = t.project_id
        {join_assignment}
        WHERE ({" OR ".join(filters)})
          AND COALESCE(LOWER(p.status::text), '') NOT IN ('archived', 'completed', 'complete', 'done', 'closed')
        ORDER BY t.deadline NULLS LAST, t.task_id DESC
        """,
        params,
    )
    cols = [desc[0] for desc in cur.description]
    tasks = [dict(zip(cols, row)) for row in cur.fetchall()]
    _attach_task_skills(cur, tasks)
    return tasks


def _load_assignments(cur, task_ids: List[int]) -> Dict[int, List[str]]:
    assignments: Dict[int, List[str]] = {int(task_id): [] for task_id in task_ids}
    if not task_ids:
        return assignments
    employee_task_columns = _get_table_columns(cur, "employee_task")
    employee_task_employee_col = _get_employee_link_column(employee_task_columns)
    if "task_id" in employee_task_columns and employee_task_employee_col:
        cur.execute(
            f"""
            SELECT task_id, {employee_task_employee_col}
            FROM employee_task
            WHERE task_id = ANY(%s)
            """,
            (task_ids,),
        )
        for task_id, employee_id in cur.fetchall():
            if task_id is not None and employee_id is not None:
                assignments.setdefault(int(task_id), []).append(str(employee_id))
    task_columns = _get_table_columns(cur, "task")
    if "task_id" in task_columns and "owner_employee_id" in task_columns:
        cur.execute(
            """
            SELECT task_id, owner_employee_id
            FROM task
            WHERE task_id = ANY(%s) AND owner_employee_id IS NOT NULL
            """,
            (task_ids,),
        )
        for task_id, employee_id in cur.fetchall():
            employee_text = str(employee_id)
            bucket = assignments.setdefault(int(task_id), [])
            if employee_text not in bucket:
                bucket.append(employee_text)
    return assignments


def _attach_task_skills(cur, tasks: List[Dict[str, Any]]) -> None:
    task_ids = [int(task["task_id"]) for task in tasks if task.get("task_id") is not None]
    for task in tasks:
        task["skills"] = []
    if not task_ids:
        return
    task_skill_columns = _get_table_columns(cur, "task_skill")
    skill_columns = _get_table_columns(cur, "skill")
    if not {"task_id", "skill_id"}.issubset(task_skill_columns) or not {"skill_id", "skill_name"}.issubset(skill_columns):
        return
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
    by_task = defaultdict(list)
    for task_id, skill_name in cur.fetchall():
        if skill_name:
            by_task[int(task_id)].append(skill_name)
    for task in tasks:
        task["skills"] = by_task.get(int(task["task_id"]), [])


def _load_alerts_for_projects(cur, project_ids: List[int]) -> List[Dict[str, Any]]:
    if not project_ids:
        return []
    alert_columns = _get_table_columns(cur, "alert")
    if "alert_id" not in alert_columns:
        return []
    task_columns = _get_table_columns(cur, "task")
    project_columns = _get_table_columns(cur, "project")
    task_name_col = _get_task_name_column(task_columns)
    project_name_col = _get_project_name_column(project_columns)
    open_condition = _open_alert_condition(alert_columns)
    select_cols = [
        "a.alert_id",
        "a.task_id" if "task_id" in alert_columns else "NULL AS task_id",
        "a.project_id" if "project_id" in alert_columns else "t.project_id AS project_id",
        "a.message" if "message" in alert_columns else "'' AS message",
        "a.alert_type::text AS alert_type" if "alert_type" in alert_columns else "'' AS alert_type",
        "a.severity::text AS severity" if "severity" in alert_columns else "'medium' AS severity",
        "a.alert_date" if "alert_date" in alert_columns else "NULL AS alert_date",
        f"p.{project_name_col} AS project_name" if project_name_col else "NULL AS project_name",
        f"t.{task_name_col} AS task_name" if task_name_col else "NULL AS task_name",
    ]
    task_join = "LEFT JOIN task t ON t.task_id = a.task_id" if "task_id" in alert_columns and "task_id" in task_columns else ""
    project_ref = "COALESCE(a.project_id, t.project_id)" if "project_id" in alert_columns and task_join else "a.project_id"
    cur.execute(
        f"""
        SELECT {", ".join(select_cols)}
        FROM alert a
        {task_join}
        LEFT JOIN project p ON p.project_id = {project_ref}
        WHERE {project_ref} = ANY(%s)
          AND {open_condition}
        ORDER BY
          CASE LOWER(COALESCE(a.severity::text, 'medium'))
            WHEN 'critical' THEN 0
            WHEN 'high' THEN 1
            WHEN 'medium' THEN 2
            ELSE 3
          END,
          a.alert_date DESC NULLS LAST,
          a.alert_id DESC
        LIMIT 50
        """,
        (project_ids,),
    )
    cols = [desc[0] for desc in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _load_employee_alerts(cur, employee_id: str) -> List[Dict[str, Any]]:
    alert_columns = _get_table_columns(cur, "alert")
    if "alert_id" not in alert_columns or "employee_id" not in alert_columns:
        return []
    task_columns = _get_table_columns(cur, "task")
    project_columns = _get_table_columns(cur, "project")
    task_name_col = _get_task_name_column(task_columns)
    project_name_col = _get_project_name_column(project_columns)
    open_condition = _open_alert_condition(alert_columns)
    task_join = "LEFT JOIN task t ON t.task_id = a.task_id" if "task_id" in alert_columns and "task_id" in task_columns else ""
    project_ref = "COALESCE(a.project_id, t.project_id)" if "project_id" in alert_columns and task_join else "a.project_id"
    cur.execute(
        f"""
        SELECT a.alert_id,
               a.task_id,
               {project_ref} AS project_id,
               a.message,
               a.alert_type::text AS alert_type,
               a.severity::text AS severity,
               a.alert_date,
               {f"p.{project_name_col}" if project_name_col else "NULL"} AS project_name,
               {f"t.{task_name_col}" if task_name_col else "NULL"} AS task_name
        FROM alert a
        {task_join}
        LEFT JOIN project p ON p.project_id = {project_ref}
        WHERE a.employee_id::text = %s
          AND COALESCE(a.alert_type::text, '') <> 'task_needs_review'
          AND {open_condition}
        ORDER BY a.alert_date DESC NULLS LAST, a.alert_id DESC
        LIMIT 25
        """,
        (employee_id,),
    )
    cols = [desc[0] for desc in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _load_notifications(cur, employee_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    columns = _get_table_columns(cur, "notifications")
    if not {"id", "employee_id", "type", "title"}.issubset(columns):
        return []
    cur.execute(
        """
        SELECT id, employee_id, type, title, is_read, created_at
        FROM notifications
        WHERE employee_id::text = %s
        ORDER BY created_at DESC, id DESC
        LIMIT %s
        """,
        (employee_id, limit),
    )
    return [
        {
            "id": row[0],
            "employee_id": str(row[1]),
            "type": row[2],
            "title": row[3],
            "is_read": bool(row[4]),
            "created_at": _serialize_date(row[5]),
        }
        for row in cur.fetchall()
    ]


def _load_employees_for_capacity(cur, manager_project_ids: List[int]) -> List[Dict[str, Any]]:
    if not manager_project_ids:
        return []
    employee_columns = _get_table_columns(cur, "employee")
    role_columns = _get_table_columns(cur, "role")
    department_columns = _get_table_columns(cur, "department")
    employee_task_columns = _get_table_columns(cur, "employee_task")
    employee_task_employee_col = _get_employee_link_column(employee_task_columns)
    if not employee_task_employee_col:
        return []
    role_join = "LEFT JOIN role r ON r.role_id = e.role_id" if "role_id" in employee_columns and "role_id" in role_columns else ""
    department_join = "LEFT JOIN department d ON d.department_id = e.department_id" if "department_id" in employee_columns and "department_id" in department_columns else ""
    role_expr = "r.role_name" if role_join and "role_name" in role_columns else "NULL"
    department_expr = "d.department_name" if department_join and "department_name" in department_columns else "NULL"
    cur.execute(
        f"""
        SELECT e.employee_id::text,
               e.full_name,
               e.email,
               {role_expr} AS role_name,
               {department_expr} AS department_name,
               COUNT(DISTINCT t.task_id) FILTER (
                   WHERE COALESCE(LOWER(t.status), '') NOT IN ('completed', 'complete', 'done', 'closed')
               ) AS assigned_tasks
        FROM employee_task et
        JOIN task t ON t.task_id = et.task_id
        JOIN employee e ON e.employee_id::text = et.{employee_task_employee_col}::text
        {role_join}
        {department_join}
        WHERE t.project_id = ANY(%s)
        GROUP BY e.employee_id, e.full_name, e.email, role_name, department_name
        ORDER BY assigned_tasks DESC, e.full_name
        """,
        (manager_project_ids,),
    )
    rows = cur.fetchall()
    team = []
    for employee_id, name, email, role_name, department_name, assigned_tasks in rows:
        workload = calculate_employee_workload(cur, employee_id)
        workload_hours = workload["total_daily_workload"]
        workload_status = workload["status"]
        workload_percentage = round((workload_hours / 8) * 100)
        team.append(
            {
                "employee_id": employee_id,
                "name": name or email or "Employee",
                "role": role_name or department_name or "Team member",
                "assigned_tasks": int(assigned_tasks or 0),
                "workload_hours": workload_hours,
                "workload_status": workload_status,
                "workload_tasks": workload["tasks"],
                "workload_daily_loads": workload.get("daily_loads", []),
                "workload_percentage": workload_percentage,
                # Preserve the existing field for older dashboard clients.
                "status": workload_status,
            }
        )
    return team


def _build_skill_gaps(tasks: List[Dict[str, Any]], assignments: Dict[int, List[str]], employee_skills: Dict[str, set[str]]) -> List[Dict[str, Any]]:
    counter: Counter[str] = Counter()
    project_names: Dict[str, set[str]] = defaultdict(set)
    for task in tasks:
        task_id = int(task["task_id"])
        assigned = assignments.get(task_id, [])
        covered = set()
        for employee_id in assigned:
            covered.update(employee_skills.get(str(employee_id), set()))
        for skill in task.get("skills") or []:
            clean = str(skill).strip()
            if clean and clean.lower() not in covered:
                counter[clean] += 1
                if task.get("project_name"):
                    project_names[clean].add(str(task["project_name"]))
    return [
        {
            "skill": skill,
            "task_count": count,
            "projects": sorted(project_names.get(skill, []))[:3],
            "suggested_action": "Generate learning plans or rebuild team",
        }
        for skill, count in counter.most_common(12)
    ]


def _load_employee_skills_map(cur, employee_ids: List[str]) -> Dict[str, set[str]]:
    if not employee_ids:
        return {}
    employee_skill_columns = _get_table_columns(cur, "employee_skill")
    employee_col = _get_employee_link_column(employee_skill_columns)
    skill_columns = _get_table_columns(cur, "skill")
    if not employee_col or not {"skill_id", "skill_name"}.issubset(skill_columns):
        return {}
    cur.execute(
        f"""
        SELECT es.{employee_col}::text, s.skill_name
        FROM employee_skill es
        JOIN skill s ON s.skill_id = es.skill_id
        WHERE es.{employee_col}::text = ANY(%s)
        """,
        (employee_ids,),
    )
    result: Dict[str, set[str]] = defaultdict(set)
    for employee_id, skill_name in cur.fetchall():
        if skill_name:
            result[str(employee_id)].add(str(skill_name).strip().lower())
    return result


def _load_employee_names(cur, employee_ids: List[str]) -> Dict[str, str]:
    if not employee_ids:
        return {}
    employee_columns = _get_table_columns(cur, "employee")
    if "employee_id" not in employee_columns:
        return {}
    name_expr = "full_name" if "full_name" in employee_columns else ("email" if "email" in employee_columns else "employee_id::text")
    cur.execute(
        f"""
        SELECT employee_id::text, {name_expr} AS name
        FROM employee
        WHERE employee_id::text = ANY(%s)
        """,
        (employee_ids,),
    )
    return {str(employee_id): str(name or employee_id) for employee_id, name in cur.fetchall()}


def _build_upcoming_deadlines(
    tasks: List[Dict[str, Any]],
    assignments: Dict[int, List[str]],
    employee_names: Dict[str, str],
    limit: int = 8,
) -> List[Dict[str, Any]]:
    today = _today()
    window_end = today + timedelta(days=14)
    candidates = []
    for task in tasks:
        if _is_completed(task.get("status")):
            continue
        deadline = _as_date(task.get("deadline"))
        if deadline is None:
            continue
        if deadline > window_end:
            continue
        task_id = int(task["task_id"])
        assigned_ids = assignments.get(task_id, [])
        assignee = ""
        if assigned_ids:
            assignee = employee_names.get(str(assigned_ids[0]), str(assigned_ids[0]))
        candidates.append(
            {
                "task_id": task.get("task_id"),
                "task_name": task.get("name") or "Untitled task",
                "project_id": task.get("project_id"),
                "project_name": task.get("project_name") or "",
                "assignee": assignee,
                "deadline": _serialize_date(task.get("deadline")),
                "status": task.get("status") or "Not Started",
                "status_label": _deadline_status(task.get("deadline")),
                "_sort_deadline": deadline,
            }
        )
    candidates.sort(key=lambda item: (0 if item["status_label"] == "Overdue" else 1, item["_sort_deadline"], item["task_name"]))
    return [
        {key: value for key, value in item.items() if key != "_sort_deadline"}
        for item in candidates[:limit]
    ]


def _load_skill_profile(cur, employee_id: str) -> Dict[str, Any]:
    employee_skill_columns = _get_table_columns(cur, "employee_skill")
    employee_col = _get_employee_link_column(employee_skill_columns)
    skill_columns = _get_table_columns(cur, "skill")
    if not employee_col or not {"skill_id", "skill_name"}.issubset(skill_columns):
        return {"total_skills": 0, "hard_skills": [], "soft_skills": [], "tools": [], "languages": [], "cv_upload_status": "No skills saved"}
    category_expr = "COALESCE(NULLIF(BTRIM(s.category::text), ''), 'uncategorized')" if "category" in skill_columns else "'uncategorized'"
    cur.execute(
        f"""
        SELECT s.skill_name, {category_expr} AS category
        FROM employee_skill es
        JOIN skill s ON s.skill_id = es.skill_id
        WHERE es.{employee_col}::text = %s
        ORDER BY category, s.skill_name
        """,
        (employee_id,),
    )
    grouped = defaultdict(list)
    for skill_name, category in cur.fetchall():
        if skill_name:
            grouped[str(category)].append(skill_name)
    hard = grouped.get("hard_skill", [])
    soft = grouped.get("soft_skill", [])
    tools = grouped.get("tool_tech", [])
    languages = grouped.get("language", [])
    total = len(set(hard + soft + tools + languages + grouped.get("uncategorized", [])))
    return {
        "total_skills": total,
        "hard_skills": hard,
        "soft_skills": soft,
        "tools": tools,
        "languages": languages,
        "cv_upload_status": "Skills saved" if total else "No skills saved",
    }


def _dict_rows(cur) -> List[Dict[str, Any]]:
    columns = [description[0] for description in cur.description]
    return [dict(zip(columns, row)) for row in cur.fetchall()]


def _load_dw_manager_projects(cur, manager_id: str) -> List[Dict[str, Any]]:
    cur.execute(
        """
        SELECT project_key, project_id, project_name AS name, description,
               manager_id::text, start_date, end_date, deadline, status, priority,
               planned_budget, actual_cost
        FROM dw.dim_project
        WHERE manager_id::text = %s
        ORDER BY project_id DESC
        """,
        (manager_id,),
    )
    return _dict_rows(cur)


def _load_dw_task_progress(cur, project_keys: List[int]) -> List[Dict[str, Any]]:
    if not project_keys:
        return []
    cur.execute(
        """
        WITH latest_progress AS (
            SELECT DISTINCT ON (ftp.task_key)
                   ftp.task_key, ftp.progress_percent, ftp.new_status,
                   dd.full_date AS progress_date
            FROM dw.fact_task_progress ftp
            JOIN dw.dim_date dd ON dd.date_key = ftp.date_key
            ORDER BY ftp.task_key, ftp.date_key DESC, ftp.task_progress_fact_id DESC
        )
        SELECT dt.task_key, dt.task_id, dt.project_key, dp.project_id,
               dp.project_name, dt.task_name AS name,
               COALESCE(lp.new_status, dt.status, 'Not Started') AS status,
               COALESCE(lp.progress_percent, dt.progress_percent, 0) AS progress_percent,
               dt.estimated_hours, dt.actual_hours, dt.priority,
               dt.start_date, dt.deadline, dt.completed_at,
               dt.owner_employee_id::text,
               COALESCE(de.full_name, de.email, '') AS assignee,
               lp.progress_date
        FROM dw.dim_task dt
        JOIN dw.dim_project dp ON dp.project_key = dt.project_key
        LEFT JOIN latest_progress lp ON lp.task_key = dt.task_key
        LEFT JOIN dw.dim_employee de ON de.employee_id = dt.owner_employee_id
        WHERE dt.project_key = ANY(%s)
        ORDER BY dt.deadline NULLS LAST, dt.task_id
        """,
        (project_keys,),
    )
    return _dict_rows(cur)


def _load_dw_team_capacity(cur, project_keys: List[int]) -> List[Dict[str, Any]]:
    if not project_keys:
        return []
    cur.execute(
        """
        WITH project_team AS (
            SELECT DISTINCT de.employee_key
            FROM dw.dim_task dt
            JOIN dw.dim_employee de ON de.employee_id = dt.owner_employee_id
            WHERE dt.project_key = ANY(%s)
        ),
        latest_utilization AS (
            SELECT DISTINCT ON (fu.employee_key)
                   fu.employee_key, fu.available_hours, fu.logged_hours,
                   fu.utilization_rate, fu.overload_flag, fu.underutilized_flag
            FROM dw.fact_utilization fu
            ORDER BY fu.employee_key, fu.date_key DESC, fu.utilization_fact_id DESC
        )
        SELECT de.employee_id::text, COALESCE(de.full_name, de.email, 'Employee') AS name,
               COALESCE(dr.role_name, dd.department_name, 'Team member') AS role,
               COUNT(dt.task_key) FILTER (
                   WHERE LOWER(COALESCE(dt.status, '')) NOT IN ('completed', 'complete', 'done', 'closed')
               ) AS assigned_tasks,
               COALESCE(lu.available_hours, 0) AS available_hours,
               COALESCE(lu.logged_hours, 0) AS logged_hours,
               COALESCE(lu.utilization_rate, 0) AS utilization_rate,
               COALESCE(lu.overload_flag, FALSE) AS overload_flag,
               COALESCE(lu.underutilized_flag, FALSE) AS underutilized_flag
        FROM project_team pt
        JOIN dw.dim_employee de ON de.employee_key = pt.employee_key
        LEFT JOIN dw.dim_role dr ON dr.role_key = de.role_key
        LEFT JOIN dw.dim_department dd ON dd.department_key = de.department_key
        LEFT JOIN latest_utilization lu ON lu.employee_key = de.employee_key
        LEFT JOIN dw.dim_task dt
               ON dt.owner_employee_id = de.employee_id AND dt.project_key = ANY(%s)
        GROUP BY de.employee_id, de.full_name, de.email, dr.role_name, dd.department_name,
                 lu.available_hours, lu.logged_hours, lu.utilization_rate,
                 lu.overload_flag, lu.underutilized_flag
        ORDER BY utilization_rate DESC, name
        """,
        (project_keys, project_keys),
    )
    team = []
    for row in _dict_rows(cur):
        utilization = float(row.get("utilization_rate") or 0)
        overloaded = bool(row.get("overload_flag"))
        underutilized = bool(row.get("underutilized_flag"))
        workload_status = "Overloaded" if overloaded else ("Underutilized" if underutilized else "Balanced")
        team.append(
            {
                "employee_id": row["employee_id"],
                "name": row["name"],
                "role": row["role"],
                "assigned_tasks": int(row.get("assigned_tasks") or 0),
                "available_hours": float(row.get("available_hours") or 0),
                "logged_hours": float(row.get("logged_hours") or 0),
                "workload_hours": round(float(row.get("logged_hours") or 0) / 5, 2),
                "workload_status": workload_status,
                "workload_tasks": [],
                "workload_percentage": round(utilization),
                "utilization_rate": utilization,
                "overload_flag": overloaded,
                "status": workload_status,
            }
        )
    return team


def _working_days_remaining(deadline_value: Any) -> int:
    deadline = _as_date(deadline_value)
    if deadline is None:
        return 5
    today = _today()
    if deadline <= today:
        return 1
    day = today
    working_days = 0
    while day <= deadline:
        if day.weekday() < 5:
            working_days += 1
        day += timedelta(days=1)
    return max(1, working_days)


def _attach_dw_workload_tasks(
    team_capacity: List[Dict[str, Any]], tasks: List[Dict[str, Any]]
) -> None:
    """Attach DW task-level workload calculations expected by the dashboard UI."""
    active_by_employee: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for task in tasks:
        employee_id = str(task.get("owner_employee_id") or "")
        if not employee_id or _is_completed(task.get("status")):
            continue
        estimated_hours = max(0.0, float(task.get("estimated_hours") or 0))
        progress = max(0.0, min(100.0, float(task.get("progress_percent") or 0)))
        remaining_hours = max(0.0, estimated_hours * (1 - progress / 100))
        days_left = _working_days_remaining(task.get("deadline"))
        daily_hours = remaining_hours / days_left if days_left else remaining_hours
        active_by_employee[employee_id].append(
            {
                "task_id": task.get("task_id"),
                "task_name": task.get("name") or "Untitled task",
                "project_id": task.get("project_id"),
                "project_name": task.get("project_name") or "",
                "estimated_hours": estimated_hours,
                "actual_hours": float(task.get("actual_hours") or 0),
                "progress_percent": progress,
                "remaining_hours": round(remaining_hours, 2),
                "deadline": _serialize_date(task.get("deadline")),
                "working_days_left": days_left,
                "daily_hours_needed": round(daily_hours, 2),
                "estimate_source": "estimated_hours",
            }
        )

    for member in team_capacity:
        member_tasks = active_by_employee.get(str(member.get("employee_id") or ""), [])
        member["workload_tasks"] = sorted(
            member_tasks,
            key=lambda task: (task.get("deadline") or "9999-12-31", task.get("task_name") or ""),
        )
        member["assigned_tasks"] = len(member_tasks)
        member["workload_hours"] = round(
            sum(float(task["daily_hours_needed"]) for task in member_tasks), 2
        )


def _attach_live_employee_workload(cur, team_capacity: List[Dict[str, Any]]) -> None:
    """Attach the centralized, deadline-based operational workload to DW members."""
    for member in team_capacity:
        workload = calculate_employee_workload(cur, member["employee_id"])
        required_hours = float(workload["required_daily_hours"])
        busy_status = workload["busy_status"]
        member.update(
            {
                "required_daily_hours": required_hours,
                "busy_status": busy_status,
                # Compatibility fields used by the existing dashboard UI.
                "workload_hours": required_hours,
                "workload_status": busy_status,
                "workload_tasks": workload["tasks"],
                "workload_daily_loads": workload.get("daily_loads", []),
                "workload_percentage": round((required_hours / 8.0) * 100),
                "overload_flag": busy_status == "Overloaded",
                "status": busy_status,
            }
        )


def _load_dw_skill_gaps(cur, project_keys: List[int]) -> List[Dict[str, Any]]:
    if not project_keys:
        return []
    cur.execute(
        """
        WITH project_team AS (
            SELECT DISTINCT dt.project_key, de.employee_key
            FROM dw.dim_task dt
            JOIN dw.dim_employee de ON de.employee_id = dt.owner_employee_id
            WHERE dt.project_key = ANY(%s)
        ),
        coverage AS (
            SELECT req.project_key, req.skill_key, req.required_level,
                   COALESCE(req.required_count, 1) AS required_count,
                   COUNT(DISTINCT fes.employee_key) FILTER (
                       WHERE
                         CASE LOWER(COALESCE(fes.skill_level, 'unknown'))
                           WHEN 'expert' THEN 4 WHEN 'senior' THEN 3 WHEN 'advanced' THEN 3
                           WHEN 'mid-level' THEN 2 WHEN 'intermediate' THEN 2
                           WHEN 'junior' THEN 1 WHEN 'beginner' THEN 1 ELSE 0
                         END >=
                         CASE LOWER(COALESCE(req.required_level, 'unknown'))
                           WHEN 'expert' THEN 4 WHEN 'senior' THEN 3 WHEN 'advanced' THEN 3
                           WHEN 'mid-level' THEN 2 WHEN 'intermediate' THEN 2
                           WHEN 'junior' THEN 1 WHEN 'beginner' THEN 1 ELSE 0
                         END
                   ) AS covered_count
            FROM dw.fact_project_requirement req
            LEFT JOIN project_team pt ON pt.project_key = req.project_key
            LEFT JOIN dw.fact_employee_skill fes
                   ON fes.employee_key = pt.employee_key AND fes.skill_key = req.skill_key
            WHERE req.project_key = ANY(%s)
            GROUP BY req.project_key, req.skill_key, req.required_level, req.required_count
        )
        SELECT ds.skill_name AS skill, dp.project_name,
               c.required_level, c.required_count, c.covered_count,
               GREATEST(c.required_count - c.covered_count, 0) AS missing_count
        FROM coverage c
        JOIN dw.dim_skill ds ON ds.skill_key = c.skill_key
        JOIN dw.dim_project dp ON dp.project_key = c.project_key
        WHERE c.covered_count < c.required_count
        ORDER BY missing_count DESC, ds.skill_name
        """,
        (project_keys, project_keys),
    )
    return [
        {
            "skill": row["skill"],
            "task_count": int(row.get("missing_count") or 0),
            "required_count": int(row.get("required_count") or 0),
            "covered_count": int(row.get("covered_count") or 0),
            "required_level": row.get("required_level") or "Unknown",
            "projects": [row["project_name"]] if row.get("project_name") else [],
            "suggested_action": "Generate learning plans or rebuild team",
        }
        for row in _dict_rows(cur)
    ]


def _load_dw_available_skills(cur, project_keys: List[int]) -> List[Dict[str, Any]]:
    if not project_keys:
        return []
    cur.execute(
        """
        WITH project_team AS (
            SELECT DISTINCT de.employee_key
            FROM dw.dim_task dt
            JOIN dw.dim_employee de ON de.employee_id = dt.owner_employee_id
            WHERE dt.project_key = ANY(%s)
        )
        SELECT ds.skill_name AS skill, COUNT(DISTINCT fes.employee_key) AS employee_count
        FROM project_team pt
        JOIN dw.fact_employee_skill fes ON fes.employee_key = pt.employee_key
        JOIN dw.dim_skill ds ON ds.skill_key = fes.skill_key
        GROUP BY ds.skill_name
        ORDER BY employee_count DESC, ds.skill_name
        LIMIT 12
        """,
        (project_keys,),
    )
    return [
        {"skill": row["skill"], "employee_count": int(row["employee_count"] or 0)}
        for row in _dict_rows(cur)
    ]


def _load_dw_alerts_and_indicators(
    cur, project_keys: List[int]
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    if not project_keys:
        return [], []
    alert_columns = _get_table_columns(cur, "alert")
    live_review_filter = "COALESCE(fa.alert_type, '') <> 'task_needs_review'"
    if {"project_id", "task_id", "alert_type"}.issubset(alert_columns):
        live_review_filter = f"""
          (
              COALESCE(fa.alert_type, '') <> 'task_needs_review'
              OR EXISTS (
                  SELECT 1
                  FROM alert a
                  WHERE a.project_id = dp.project_id
                    AND a.task_id = dt.task_id
                    AND COALESCE(a.alert_type::text, '') = 'task_needs_review'
                    AND {_open_alert_condition(alert_columns, "a")}
              )
          )
        """
    cur.execute(
        f"""
        SELECT fa.alert_fact_id AS alert_id, fa.project_key, dp.project_id,
               dp.project_name, dt.task_id, dt.task_name,
               fa.alert_type, fa.severity, fa.status, fa.alert_count,
               dd.full_date AS alert_date
        FROM dw.fact_alert fa
        JOIN dw.dim_project dp ON dp.project_key = fa.project_key
        LEFT JOIN dw.dim_task dt ON dt.task_key = fa.task_key
        LEFT JOIN dw.dim_date dd ON dd.date_key = fa.date_key
        WHERE fa.project_key = ANY(%s)
          AND LOWER(COALESCE(fa.status, 'open')) NOT IN ('resolved', 'closed')
          AND {live_review_filter}
        ORDER BY CASE LOWER(COALESCE(fa.severity, 'medium'))
                   WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3
                 END,
                 fa.date_key DESC, fa.alert_fact_id DESC
        """,
        (project_keys,),
    )
    alerts = _dict_rows(cur)
    cur.execute(
        """
        SELECT fmi.monitoring_fact_id, fmi.project_key, dp.project_id,
               dp.project_name, de.employee_id::text, de.full_name AS employee_name,
               fmi.indicator_name, fmi.indicator_value, fmi.threshold_value,
               fmi.status, dd.full_date AS indicator_date
        FROM dw.fact_monitoring_indicator fmi
        JOIN dw.dim_project dp ON dp.project_key = fmi.project_key
        LEFT JOIN dw.dim_employee de ON de.employee_key = fmi.employee_key
        LEFT JOIN dw.dim_date dd ON dd.date_key = fmi.date_key
        WHERE fmi.project_key = ANY(%s)
          AND (
              LOWER(COALESCE(fmi.status, '')) IN ('warning', 'critical', 'breach')
              OR fmi.indicator_value > fmi.threshold_value
          )
        ORDER BY fmi.date_key DESC, fmi.monitoring_fact_id DESC
        """,
        (project_keys,),
    )
    return alerts, _dict_rows(cur)


def _merge_dashboard_alerts(
    warehouse_alerts: List[Dict[str, Any]],
    live_alerts: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Prefer live operational alerts, then add warehouse-only alert facts."""
    merged: List[Dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def key_for(alert: Dict[str, Any]) -> tuple[str, str, str]:
        return (
            str(alert.get("alert_type") or alert.get("type") or ""),
            str(alert.get("project_id") or ""),
            str(alert.get("task_id") or ""),
        )

    for alert in live_alerts:
        key = key_for(alert)
        if key in seen:
            continue
        seen.add(key)
        merged.append(alert)

    for alert in warehouse_alerts:
        key = key_for(alert)
        if key in seen:
            continue
        seen.add(key)
        merged.append(alert)

    return merged


def _build_blocked_task_alerts(tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    alerts: List[Dict[str, Any]] = []
    for task in tasks:
        if _status_key(task.get("status")) != "blocked":
            continue
        alerts.append(
            {
                "alert_id": None,
                "alert_type": "task_blocked",
                "severity": "high",
                "project_name": task.get("project_name") or "",
                "task_name": task.get("name") or "Untitled task",
                "message": "Task is blocked and needs project manager review.",
                "alert_date": task.get("updated_at") or task.get("deadline"),
                "project_id": task.get("project_id"),
                "task_id": task.get("task_id"),
                "alert_count": 1,
            }
        )
    return alerts


def _manager_dashboard_from_dw(cur, manager_id: str) -> Dict[str, Any]:
    projects = _load_dw_manager_projects(cur, manager_id)
    completed_statuses = {"completed", "complete", "done", "closed"}
    active_projects = [project for project in projects if _is_open_project(project)]
    completed_projects_source = [
        project
        for project in projects
        if _status_key(project.get("status")) in completed_statuses
    ]
    active_project_keys = [int(project["project_key"]) for project in active_projects]
    completed_project_keys = [int(project["project_key"]) for project in completed_projects_source]
    tasks = _load_dw_task_progress(cur, active_project_keys)
    completed_tasks = _load_dw_task_progress(cur, completed_project_keys)
    team_capacity = _load_dw_team_capacity(cur, active_project_keys)
    _attach_dw_workload_tasks(team_capacity, tasks)
    _attach_live_employee_workload(cur, team_capacity)
    skill_gaps = _load_dw_skill_gaps(cur, active_project_keys)
    most_available_skills = _load_dw_available_skills(cur, active_project_keys)
    warehouse_alerts, monitoring_indicators = _load_dw_alerts_and_indicators(cur, active_project_keys)
    active_project_ids = [
        int(project["project_id"])
        for project in active_projects
        if project.get("project_id") is not None
    ]
    live_alerts = _load_alerts_for_projects(cur, active_project_ids)
    active_project_names = {
        int(project["project_id"]): project.get("name") or project.get("project_name") or ""
        for project in active_projects
        if project.get("project_id") is not None
    }
    live_tasks = _load_tasks_for_projects(cur, active_project_ids)
    for task in live_tasks:
        try:
            task_project_id = int(task.get("project_id"))
        except Exception:
            task_project_id = None
        task["project_name"] = active_project_names.get(task_project_id, "")
    blocked_task_alerts = _build_blocked_task_alerts(tasks + live_tasks)
    delivery_alerts = _merge_dashboard_alerts(
        warehouse_alerts,
        live_alerts + blocked_task_alerts,
    )

    tasks_by_project: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for task in tasks:
        tasks_by_project[int(task["project_key"])].append(task)
    completed_tasks_by_project: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for task in completed_tasks:
        completed_tasks_by_project[int(task["project_key"])].append(task)
    alerts_by_project: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for alert in warehouse_alerts:
        alerts_by_project[int(alert["project_key"])].append(alert)
    indicators_by_project: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for indicator in monitoring_indicators:
        indicators_by_project[int(indicator["project_key"])].append(indicator)

    overdue_tasks = [
        task
        for task in tasks
        if not _is_completed(task.get("status"))
        and (deadline := _as_date(task.get("deadline")))
        and deadline < _today()
    ]
    unassigned_tasks = [
        task
        for task in tasks
        if not _is_completed(task.get("status")) and not task.get("owner_employee_id")
    ]

    project_health = []
    for project in active_projects:
        project_key = int(project["project_key"])
        project_tasks = tasks_by_project.get(project_key, [])
        completed_count = sum(
            1
            for task in project_tasks
            if _is_completed(task.get("status")) or float(task.get("progress_percent") or 0) >= 100
        )
        bottlenecks = [
            task
            for task in project_tasks
            if _status_key(task.get("status")) in BLOCKED_STATUSES | DELAYED_STATUSES
            or (
                not _is_completed(task.get("status"))
                and (progress_date := _as_date(task.get("progress_date"))) is not None
                and progress_date <= _today() - timedelta(days=7)
            )
        ]
        project_alerts = alerts_by_project.get(project_key, [])
        project_indicators = indicators_by_project.get(project_key, [])
        has_high_risk = any(
            str(alert.get("severity") or "").lower() in {"critical", "high"}
            for alert in project_alerts
        ) or any(str(item.get("status") or "").lower() == "critical" for item in project_indicators)
        has_overdue = any(task in overdue_tasks for task in project_tasks)
        health = (
            "Delayed"
            if has_high_risk or has_overdue
            else "At Risk"
            if bottlenecks or project_alerts or project_indicators
            else "On Track"
        )
        average_progress = (
            round(
                sum(float(task.get("progress_percent") or 0) for task in project_tasks)
                / len(project_tasks)
            )
            if project_tasks
            else 0
        )
        project_health.append(
            {
                "project_id": project["project_id"],
                "name": project.get("name") or "Untitled project",
                "progress": average_progress,
                "status": health,
                "deadline": _serialize_date(project.get("deadline") or project.get("end_date")),
                "completed_tasks": completed_count,
                "total_tasks": len(project_tasks),
                "blocked_or_delayed_tasks": len(bottlenecks),
                "bottleneck_tasks": [task.get("name") for task in bottlenecks[:5]],
                "team_size": len(
                    {task.get("owner_employee_id") for task in project_tasks if task.get("owner_employee_id")}
                ),
            }
        )

    projects_at_risk = sum(
        1 for project in project_health if project["status"] in {"At Risk", "Delayed"}
    )
    completed_projects = []
    for project in completed_projects_source:
        project_tasks = completed_tasks_by_project.get(int(project["project_key"]), [])
        completed_count = sum(
            1
            for task in project_tasks
            if _is_completed(task.get("status")) or float(task.get("progress_percent") or 0) >= 100
        )
        late_tasks = sum(
            1
            for task in project_tasks
            if _as_date(task.get("deadline"))
            and _as_date(task.get("completed_at"))
            and _as_date(task["completed_at"]) > _as_date(task["deadline"])
        )
        completed_projects.append(
            {
                "project_id": project["project_id"],
                "name": project.get("name") or "Untitled project",
                "status": project.get("status") or "completed",
                "completed_at": None,
                "closed_at": None,
                "completion_date": _serialize_date(project.get("end_date")),
                "close_summary": "",
                "total_tasks": len(project_tasks),
                "completed_tasks": completed_count,
                "progress": (
                    round(sum(float(task.get("progress_percent") or 0) for task in project_tasks) / len(project_tasks))
                    if project_tasks
                    else 0
                ),
                "team_size": len(
                    {task.get("owner_employee_id") for task in project_tasks if task.get("owner_employee_id")}
                ),
                "late_tasks": late_tasks,
                "on_time_tasks": max(0, len(project_tasks) - late_tasks),
                "days_from_start_to_completion": (
                    max(0, (_as_date(project["end_date"]) - _as_date(project["start_date"])).days)
                    if _as_date(project.get("start_date")) and _as_date(project.get("end_date"))
                    else None
                ),
            }
        )

    overloaded = [member for member in team_capacity if member["overload_flag"]]
    average_utilization = (
        round(sum(member["utilization_rate"] for member in team_capacity) / len(team_capacity))
        if team_capacity
        else 0
    )
    open_alert_count = sum(int(alert.get("alert_count") or 1) for alert in delivery_alerts)

    ai_insights = []
    if projects_at_risk:
        ai_insights.append({"type": "project_risk", "severity": "critical", "title": f"{_plural_phrase(projects_at_risk, 'project')} {'needs' if projects_at_risk == 1 else 'need'} attention", "description": "Warehouse KPIs identify delayed, stuck, or high-risk work.", "action": "View Projects"})
    if monitoring_indicators:
        ai_insights.append({"type": "kpi_breach", "severity": "warning", "title": f"{_plural_phrase(len(monitoring_indicators), 'KPI breach')} detected", "description": "Review monitoring indicators that exceeded their thresholds.", "action": "View Alerts"})
    if unassigned_tasks:
        ai_insights.append({"type": "unassigned_tasks", "severity": "warning", "title": f"{_plural_phrase(len(unassigned_tasks), 'task')} {'is' if len(unassigned_tasks) == 1 else 'are'} unassigned", "description": "Assign task owners before execution.", "action": "Build Team"})
    if overloaded:
        ai_insights.append({"type": "capacity", "severity": "warning", "title": f"{_plural_phrase(len(overloaded), 'employee')} {'is' if len(overloaded) == 1 else 'are'} overloaded", "description": "Rebalance assignments using warehouse utilization metrics.", "action": "Review Capacity"})
    if skill_gaps:
        ai_insights.append({"type": "skill_gap", "severity": "info", "title": f"{_plural_phrase(len(skill_gaps), 'skill gap')} detected", "description": "Project requirements exceed qualified team coverage.", "action": "Generate Learning Plans"})

    alerts = [
        {
            "alert_id": alert.get("alert_id"),
            "type": alert.get("alert_type") or "alert",
            "severity": alert.get("severity") or "medium",
            "project_name": alert.get("project_name") or "",
            "task_name": alert.get("task_name") or "",
            "description": alert.get("message")
            or f"{alert.get('alert_type') or 'Alert'} ({int(alert.get('alert_count') or 1)})",
            "created_at": _serialize_date(alert.get("alert_date")),
            "project_id": alert.get("project_id"),
            "task_id": alert.get("task_id"),
            "count": int(alert.get("alert_count") or 1),
        }
        for alert in delivery_alerts
    ]
    alerts.extend(
        {
            "alert_id": f"indicator-{item['monitoring_fact_id']}",
            "type": "kpi_breach",
            "severity": "critical" if str(item.get("status") or "").lower() == "critical" else "warning",
            "project_name": item.get("project_name") or "",
            "task_name": "",
            "description": f"{item.get('indicator_name')}: {float(item.get('indicator_value') or 0):g} (threshold {float(item.get('threshold_value') or 0):g})",
            "created_at": _serialize_date(item.get("indicator_date")),
            "project_id": item.get("project_id"),
            "task_id": None,
        }
        for item in monitoring_indicators
    )

    upcoming_deadlines = []
    for task in tasks:
        if _is_completed(task.get("status")) or not _as_date(task.get("deadline")):
            continue
        if _as_date(task["deadline"]) > _today() + timedelta(days=14):
            continue
        upcoming_deadlines.append(
            {
                "task_id": task.get("task_id"),
                "task_name": task.get("name") or "Untitled task",
                "project_id": task.get("project_id"),
                "project_name": task.get("project_name") or "",
                "assignee": task.get("assignee") or "",
                "deadline": _serialize_date(task.get("deadline")),
                "status": task.get("status") or "Not Started",
                "status_label": _deadline_status(task.get("deadline")),
            }
        )
    upcoming_deadlines.sort(key=lambda item: (item["deadline"] or "", item["task_name"]))

    notifications = _load_notifications(cur, manager_id, limit=10)
    recent_activity = [
        {"type": item["type"], "title": item["title"], "created_at": item["created_at"]}
        for item in notifications
    ]
    return {
        "kpis": {
            "active_projects": len(active_projects),
            "projects_at_risk": projects_at_risk,
            "open_alerts": open_alert_count,
            "overdue_tasks": len(overdue_tasks),
            "unassigned_tasks": len(unassigned_tasks),
            "average_team_utilization": average_utilization,
            "team_workload": len(overloaded),
            "kpi_breaches": len(monitoring_indicators),
        },
        "ai_insights": ai_insights,
        "project_health": project_health[:12],
        "active_projects": project_health,
        "completed_projects": completed_projects,
        "alerts": alerts,
        "monitoring_indicators": monitoring_indicators,
        "team_capacity": team_capacity,
        "skill_gaps": skill_gaps,
        "skill_intelligence": {"most_needed": skill_gaps[:12], "most_available": most_available_skills},
        "upcoming_deadlines": upcoming_deadlines[:8],
        "recent_activity": recent_activity[:10],
    }


@router.get("/manager")
def manager_dashboard(user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        if not is_project_manager(employee):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "FORBIDDEN"})
        manager_id = str(employee.get("employee_id") or employee.get("id") or "")
        return _manager_dashboard_from_dw(cur, manager_id)

        # Legacy public-schema implementation retained temporarily below for
        # response-shape reference. Analytical execution returns above.
        projects = _load_manager_projects(cur, manager_id)
        project_ids = [int(project["project_id"]) for project in projects]
        tasks = _load_tasks_for_projects(cur, project_ids)
        project_by_id = {int(project["project_id"]): project for project in projects}
        for task in tasks:
            project = project_by_id.get(int(task["project_id"]))
            task["project_name"] = project.get("name") if project else ""
        _attach_task_skills(cur, tasks)
        task_ids = [int(task["task_id"]) for task in tasks]
        assignments = _load_assignments(cur, task_ids)
        employee_ids = sorted({emp_id for values in assignments.values() for emp_id in values})
        employee_skills = _load_employee_skills_map(cur, employee_ids)
        employee_names = _load_employee_names(cur, employee_ids)
        alerts = _load_alerts_for_projects(cur, project_ids)
        alerts_by_project = defaultdict(list)
        for alert in alerts:
            if alert.get("project_id") is not None:
                alerts_by_project[int(alert["project_id"])].append(alert)

        active_projects = [project for project in projects if _is_open_project(project)]
        completed_projects_source = [
            project
            for project in projects
            if _status_key(project.get("status")) in {"completed", "complete", "done", "closed"}
        ]
        overdue_tasks = [
            task for task in tasks
            if not _is_completed(task.get("status"))
            and (deadline := _as_date(task.get("deadline")))
            and deadline < _today()
        ]
        unassigned_tasks = [
            task for task in tasks
            if not _is_completed(task.get("status"))
            and not assignments.get(int(task["task_id"]))
        ]
        project_health = []
        for project in active_projects:
            project_tasks = [task for task in tasks if int(task["project_id"]) == int(project["project_id"])]
            completed_count = sum(1 for task in project_tasks if _is_completed(task.get("status")))
            blocked_delayed = sum(1 for task in project_tasks if _status_key(task.get("status")) in BLOCKED_STATUSES | DELAYED_STATUSES)
            health = _project_health(project, project_tasks, alerts_by_project.get(int(project["project_id"]), []))
            project_health.append(
                {
                    "project_id": project["project_id"],
                    "name": project.get("name") or "Untitled project",
                    "progress": _project_progress(project_tasks),
                    "status": health,
                    "deadline": _serialize_date(project.get("deadline") or project.get("end_date")),
                    "completed_tasks": completed_count,
                    "total_tasks": len(project_tasks),
                    "blocked_or_delayed_tasks": blocked_delayed,
                    "team_size": len(
                        {
                            str(employee_id)
                            for task in project_tasks
                            for employee_id in assignments.get(int(task["task_id"]), [])
                        }
                    ),
                }
            )
        projects_at_risk = sum(1 for item in project_health if item["status"] in {"At Risk", "Delayed"})
        completed_projects = []
        for project in completed_projects_source:
            pid = int(project["project_id"])
            project_tasks = [task for task in tasks if int(task["project_id"]) == pid]
            completed_at = project.get("closed_at") or project.get("completed_at")
            completed_date = _as_date(completed_at) or _today()
            late_tasks = 0
            for task in project_tasks:
                deadline = _as_date(task.get("deadline"))
                task_done_date = _as_date(task.get("completed_at")) or completed_date
                if deadline and task_done_date and task_done_date > deadline:
                    late_tasks += 1
            team_ids = {
                str(employee_id)
                for task in project_tasks
                for employee_id in assignments.get(int(task["task_id"]), [])
            }
            start_date = _as_date(project.get("start_date"))
            completed_projects.append(
                {
                    "project_id": pid,
                    "name": project.get("name") or "Untitled project",
                    "status": project.get("status") or "completed",
                    "completed_at": _serialize_date(project.get("completed_at")),
                    "closed_at": _serialize_date(project.get("closed_at")),
                    "completion_date": _serialize_date(completed_at),
                    "close_summary": project.get("close_summary") or "",
                    "total_tasks": len(project_tasks),
                    "completed_tasks": sum(1 for task in project_tasks if _is_completed(task.get("status"))),
                    "progress": _project_progress(project_tasks),
                    "team_size": len(team_ids),
                    "late_tasks": late_tasks,
                    "on_time_tasks": max(0, len(project_tasks) - late_tasks),
                    "days_from_start_to_completion": (
                        max(0, (completed_date - start_date).days)
                        if start_date and completed_date
                        else None
                    ),
                }
            )
        team_capacity = _load_employees_for_capacity(cur, project_ids)
        avg_util = round(sum(item["workload_percentage"] for item in team_capacity) / len(team_capacity)) if team_capacity else 0
        skill_gaps = _build_skill_gaps(tasks, assignments, employee_skills)
        available_skill_counts = Counter(
            skill
            for skills in employee_skills.values()
            for skill in skills
            if skill
        )
        most_available_skills = [
            {"skill": skill, "employee_count": count}
            for skill, count in available_skill_counts.most_common(12)
        ]
        task_by_id = {int(task["task_id"]): task for task in tasks}
        required_by_employee = defaultdict(set)
        for task_id, assigned_employee_ids in assignments.items():
            task = task_by_id.get(int(task_id))
            if not task:
                continue
            for assigned_employee_id in assigned_employee_ids:
                required_by_employee[str(assigned_employee_id)].update(task.get("skills") or [])
        for member in team_capacity:
            member_id = str(member.get("employee_id") or "")
            required_skills = required_by_employee.get(member_id, set())
            saved_skills = employee_skills.get(member_id, set())
            member["skill_match_score"] = (
                round((len(required_skills & saved_skills) / len(required_skills)) * 100)
                if required_skills
                else None
            )

        ai_insights = []
        if projects_at_risk:
            ai_insights.append({"type": "project_risk", "severity": "critical", "title": f"{_plural_phrase(projects_at_risk, 'project')} {'needs' if projects_at_risk == 1 else 'need'} attention", "description": "Review delayed or at-risk project plans and unblock critical tasks.", "action": "View Projects"})
        if any(str(alert.get("alert_type")) == "task_critical_path_delay" for alert in alerts):
            ai_insights.append({"type": "critical_path", "severity": "critical", "title": "Critical path delays detected", "description": "One or more overdue tasks are blocking downstream work.", "action": "View Alerts"})
        if unassigned_tasks:
            unassigned_count = len(unassigned_tasks)
            ai_insights.append({"type": "unassigned_tasks", "severity": "warning", "title": f"{_plural_phrase(unassigned_count, 'task')} {'is' if unassigned_count == 1 else 'are'} unassigned", "description": "Build or update project teams before starting execution.", "action": "Build Team"})
        overloaded = [item for item in team_capacity if item["workload_status"] == "Overloaded"]
        if overloaded:
            overloaded_count = len(overloaded)
            ai_insights.append({"type": "capacity", "severity": "warning", "title": f"{_plural_phrase(overloaded_count, 'employee')} {'is' if overloaded_count == 1 else 'are'} overloaded", "description": "Rebalance assignments or adjust deadlines.", "action": "Review Capacity"})
        if skill_gaps:
            ai_insights.append({"type": "skill_gap", "severity": "info", "title": f"{_plural_phrase(len(skill_gaps), 'skill gap')} detected", "description": "Generate learning plans or rebuild teams for better coverage.", "action": "Generate Learning Plans"})

        recent_activity = []
        for project in projects[:5]:
            recent_activity.append({"type": "project", "title": f"Project created: {project.get('name')}", "created_at": _serialize_date(project.get("created_at")), "project_name": project.get("name")})
        notifications = _load_notifications(cur, manager_id, limit=10)
        recent_activity.extend(
            {"type": item["type"], "title": item["title"], "created_at": item["created_at"]}
            for item in notifications[:5]
        )

        return {
            "kpis": {
                "active_projects": len(active_projects),
                "projects_at_risk": projects_at_risk,
                "open_alerts": len(alerts),
                "overdue_tasks": len(overdue_tasks),
                "unassigned_tasks": len(unassigned_tasks),
                "average_team_utilization": avg_util,
                "team_workload": len(overloaded),
            },
            "ai_insights": ai_insights,
            "project_health": project_health[:12],
            "active_projects": project_health,
            "completed_projects": completed_projects,
            "alerts": [
                {
                    "alert_id": alert.get("alert_id"),
                    "type": alert.get("alert_type") or "alert",
                    "severity": alert.get("severity") or "medium",
                    "project_name": alert.get("project_name") or "",
                    "task_name": alert.get("task_name") or "",
                    "description": alert.get("message") or "",
                    "created_at": _serialize_date(alert.get("alert_date")),
                    "project_id": alert.get("project_id"),
                    "task_id": alert.get("task_id"),
                }
                for alert in alerts
            ],
            "team_capacity": team_capacity,
            "skill_gaps": skill_gaps,
            "skill_intelligence": {
                "most_needed": skill_gaps[:12],
                "most_available": most_available_skills,
            },
            "upcoming_deadlines": _build_upcoming_deadlines(tasks, assignments, employee_names, limit=8),
            "recent_activity": sorted(recent_activity, key=lambda item: item.get("created_at") or "", reverse=True)[:10],
        }
    finally:
        cur.close()
        release_connection(conn)


@router.get("/employee")
def employee_dashboard(user=Depends(get_current_user)):
    conn = get_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    cur = conn.cursor()
    try:
        employee = fetch_current_employee(cur, user)
        employee_id = str(employee.get("employee_id") or employee.get("id") or "")
        tasks = _load_employee_tasks(cur, employee_id)
        projects = _load_employee_projects(cur, employee_id)
        project_ids = [int(project["project_id"]) for project in projects]
        project_tasks = _load_tasks_for_projects(cur, project_ids)
        project_by_id = {int(project["project_id"]): project for project in projects}
        alerts = _load_employee_alerts(cur, employee_id)
        notifications = _load_notifications(cur, employee_id, limit=20)
        skill_profile = _load_skill_profile(cur, employee_id)
        today = _today()
        week_end = today + timedelta(days=7)
        month_start = today.replace(day=1)

        active_tasks = [task for task in tasks if not _is_completed(task.get("status"))]
        due_this_week = [
            task for task in active_tasks
            if (deadline := _as_date(task.get("deadline"))) and today <= deadline <= week_end
        ]
        overdue = [
            task for task in active_tasks
            if (deadline := _as_date(task.get("deadline"))) and deadline < today
        ]
        completed_month = [
            task for task in tasks
            if _is_completed(task.get("status"))
            and ((completed := _as_date(task.get("completed_at"))) or (completed := _as_date(task.get("deadline"))))
            and completed >= month_start
        ]
        focus_candidates = sorted(
            overdue
            + due_this_week
            + [task for task in active_tasks if _status_key(task.get("status")) in {"in progress", "blocked"}],
            key=lambda task: (_as_date(task.get("deadline")) or date.max, task.get("name") or ""),
        )
        seen_focus = set()
        todays_focus = []
        for task in focus_candidates:
            task_id = task.get("task_id")
            if task_id in seen_focus:
                continue
            seen_focus.add(task_id)
            todays_focus.append(
                {
                    "task_id": task_id,
                    "task_name": task.get("name") or "Untitled task",
                    "project_name": task.get("project_name") or "",
                    "deadline": _serialize_date(task.get("deadline")),
                    "status": task.get("status") or "Not Started",
                    "priority": _priority_from_task(task),
                    "reason": "Overdue" if task in overdue else ("Due this week" if task in due_this_week else "In progress or blocked"),
                }
            )
            if len(todays_focus) >= 8:
                break

        my_tasks = []
        for task in tasks:
            my_tasks.append(
                {
                    "task_id": task.get("task_id"),
                    "task_name": task.get("name") or "Untitled task",
                    "project_id": task.get("project_id"),
                    "project_name": task.get("project_name") or "",
                    "deadline": _serialize_date(task.get("deadline")),
                    "required_skills": task.get("skills") or [],
                    "status": task.get("status") or "Not Started",
                    "priority": _priority_from_task(task),
                }
            )

        my_projects = []
        task_ids_for_employee = {int(task["task_id"]) for task in tasks if task.get("task_id") is not None}
        for project in projects:
            pid = int(project["project_id"])
            all_tasks = [task for task in project_tasks if int(task["project_id"]) == pid]
            my_project_tasks = [task for task in tasks if int(task["project_id"]) == pid]
            health = _project_health(project, all_tasks, [alert for alert in alerts if alert.get("project_id") == pid])
            my_projects.append(
                {
                    "project_id": pid,
                    "name": project.get("name") or "Untitled project",
                    "progress": _project_progress(all_tasks),
                    "assigned_tasks": len(my_project_tasks),
                    "completed_tasks": sum(1 for task in my_project_tasks if _is_completed(task.get("status"))),
                    "health": health,
                }
            )

        saved_skills = set()
        for group in ("hard_skills", "soft_skills", "tools", "languages"):
            saved_skills.update(str(skill).strip().lower() for skill in skill_profile.get(group, []) if skill)
        missing_counter = Counter()
        for task in active_tasks:
            for skill in task.get("skills") or []:
                clean = str(skill).strip()
                if clean and clean.lower() not in saved_skills:
                    missing_counter[clean] += 1
        learning_notifications = [item for item in notifications if item.get("type") == "learning_path_sent"]
        generated_recommendations = [
            {
                "skill": skill,
                "task_count": count,
                "recommendation": "Review the learning path for this skill gap.",
                "progress": 0,
                "sent": False,
            }
            for skill, count in missing_counter.most_common(8)
        ]
        learning = generated_recommendations
        if learning_notifications:
            latest_title = str(learning_notifications[0].get("title") or "")
            title_prefix = "Learning path sent for:"
            focus_skill = (
                latest_title[len(title_prefix):].strip()
                if latest_title.lower().startswith(title_prefix.lower())
                else "Learning path"
            )
            matching_count = next(
                (
                    count
                    for skill, count in missing_counter.items()
                    if skill.lower() == focus_skill.lower()
                ),
                0,
            )
            learning = [
                {
                    "skill": focus_skill,
                    "task_count": matching_count,
                    "recommendation": "This learning path was sent to your email.",
                    "progress": 0,
                    "sent": True,
                },
                *[
                    item
                    for item in generated_recommendations
                    if item["skill"].lower() != focus_skill.lower()
                ],
            ]

        return {
            "kpis": {
                "active_tasks": len(active_tasks),
                "due_this_week": len(due_this_week),
                "overdue_tasks": len(overdue),
                "completed_this_month": len(completed_month),
                "learning_paths": len(learning_notifications),
                "notifications": sum(1 for item in notifications if not item.get("is_read")),
            },
            "todays_focus": todays_focus,
            "my_tasks": my_tasks,
            "my_projects": my_projects,
            "learning": learning,
            "notifications": notifications,
            "skill_profile": skill_profile,
        }
    finally:
        cur.close()
        release_connection(conn)
