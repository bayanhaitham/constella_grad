from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Set

from fastapi import HTTPException

from app.task_utils import (
    get_employee_link_column,
    get_project_name_column,
    get_table_columns,
)


TASK_DONE_STATUSES = {"completed", "complete", "done", "closed"}
PROJECT_FINISHED_STATUSES = {"completed", "complete", "done", "closed"}


def _status_key(value: Any) -> str:
    return str(value or "").strip().replace("_", " ").lower()


def _serialize(value: Any) -> Any:
    if value is None:
        return None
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


def _is_done(value: Any) -> bool:
    return _status_key(value) in TASK_DONE_STATUSES


def ensure_project_completion_columns(cur) -> Set[str]:
    cur.execute("ALTER TABLE project ADD COLUMN IF NOT EXISTS status VARCHAR(50) DEFAULT 'active'")
    cur.execute("ALTER TABLE project ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ NULL")
    cur.execute("ALTER TABLE project ADD COLUMN IF NOT EXISTS closed_at TIMESTAMPTZ NULL")
    cur.execute("ALTER TABLE project ADD COLUMN IF NOT EXISTS close_summary TEXT NULL")
    return get_table_columns(cur, "project")


def _project_info(cur, project_id: int) -> Dict[str, Any]:
    project_columns = ensure_project_completion_columns(cur)
    name_col = get_project_name_column(project_columns)
    if "project_id" not in project_columns or not name_col:
        raise HTTPException(status_code=500, detail={"code": "SERVER_ERROR"})
    select_cols = [
        "project_id",
        f"{name_col} AS name",
        "manager_id" if "manager_id" in project_columns else "NULL AS manager_id",
        "status",
        "start_date" if "start_date" in project_columns else "NULL AS start_date",
        "completed_at",
        "closed_at",
        "close_summary",
    ]
    cur.execute(
        f"SELECT {', '.join(select_cols)} FROM project WHERE project_id = %s LIMIT 1",
        (project_id,),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND"})
    return dict(zip([desc[0] for desc in cur.description], row))


def _project_tasks(cur, project_id: int) -> List[Dict[str, Any]]:
    task_columns = get_table_columns(cur, "task")
    if "task_id" not in task_columns or "project_id" not in task_columns:
        return []
    select_cols = [
        "task_id",
        "status" if "status" in task_columns else "NULL AS status",
        "deadline" if "deadline" in task_columns else "NULL AS deadline",
        "completed_at" if "completed_at" in task_columns else "NULL AS completed_at",
    ]
    cur.execute(
        f"""
        SELECT {', '.join(select_cols)}
        FROM task
        WHERE project_id = %s
        ORDER BY task_id
        """,
        (project_id,),
    )
    cols = [desc[0] for desc in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _team_member_ids(cur, project_id: int) -> List[str]:
    task_columns = get_table_columns(cur, "task")
    if "task_id" not in task_columns or "project_id" not in task_columns:
        return []
    cur.execute("SELECT task_id FROM task WHERE project_id = %s", (project_id,))
    task_ids = [row[0] for row in cur.fetchall() if row[0] is not None]
    seen: Set[str] = set()

    def add(value: Any) -> None:
        text = str(value or "").strip()
        if text:
            seen.add(text)

    employee_task_columns = get_table_columns(cur, "employee_task")
    employee_col = get_employee_link_column(employee_task_columns)
    if task_ids and "task_id" in employee_task_columns and employee_col:
        cur.execute(
            f"SELECT DISTINCT {employee_col} FROM employee_task WHERE task_id = ANY(%s)",
            (task_ids,),
        )
        for (employee_id,) in cur.fetchall():
            add(employee_id)

    if "owner_employee_id" in task_columns and task_ids:
        cur.execute(
            "SELECT DISTINCT owner_employee_id FROM task WHERE task_id = ANY(%s)",
            (task_ids,),
        )
        for (employee_id,) in cur.fetchall():
            add(employee_id)

    return sorted(seen)


def _insert_notification(cur, employee_id: Any, notif_type: str, title: str) -> None:
    employee_text = str(employee_id or "").strip()
    if not employee_text:
        return
    notification_columns = get_table_columns(cur, "notifications")
    if not {"employee_id", "type", "title"}.issubset(notification_columns):
        return
    cur.execute(
        "INSERT INTO notifications (employee_id, type, title) VALUES (%s, %s, %s)",
        (employee_text, notif_type, title),
    )


def _project_stats(cur, project: Dict[str, Any], tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
    completed_at = _as_datetime(project.get("completed_at")) or datetime.now(timezone.utc)
    start_at = _as_datetime(project.get("start_date"))
    late_count = 0
    for task in tasks:
        deadline = _as_datetime(task.get("deadline"))
        task_completed_at = _as_datetime(task.get("completed_at")) or completed_at
        if deadline and task_completed_at and task_completed_at.date() > deadline.date():
            late_count += 1
    team_members = _team_member_ids(cur, int(project["project_id"]))
    return {
        "project_id": int(project["project_id"]),
        "name": project.get("name") or f"Project {project['project_id']}",
        "status": project.get("status") or "active",
        "completed_at": _serialize(project.get("completed_at")),
        "closed_at": _serialize(project.get("closed_at")),
        "close_summary": project.get("close_summary") or "",
        "total_tasks": len(tasks),
        "total_team_members": len(team_members),
        "team_size": len(team_members),
        "days_from_start_to_completion": (
            max(0, (completed_at.date() - start_at.date()).days)
            if start_at and completed_at
            else None
        ),
        "late_tasks": late_count,
        "on_time_tasks": max(0, len(tasks) - late_count),
    }


def update_project_completion_state(cur, project_id: int) -> Dict[str, Any]:
    project = _project_info(cur, project_id)
    tasks = _project_tasks(cur, project_id)
    if not tasks:
        return {"changed": False, "status": project.get("status") or "active", "total_tasks": 0}

    all_done = all(_is_done(task.get("status")) for task in tasks)
    current_status = _status_key(project.get("status"))

    if all_done and current_status not in PROJECT_FINISHED_STATUSES:
        cur.execute(
            """
            UPDATE project
            SET status = 'completed',
                completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP)
            WHERE project_id = %s
            RETURNING completed_at
            """,
            (project_id,),
        )
        completed_at = cur.fetchone()[0]
        project["status"] = "completed"
        project["completed_at"] = completed_at
        name = project.get("name") or f"Project {project_id}"
        manager_id = str(project.get("manager_id") or "").strip()
        _insert_notification(
            cur,
            manager_id,
            "project_completed",
            f"All tasks in {name} are complete! You can now close this project.",
        )
        for employee_id in _team_member_ids(cur, project_id):
            _insert_notification(
                cur,
                employee_id,
                "project_completed",
                f"Project {name} has been completed. Great work!",
            )
        return {"changed": True, "status": "completed", "stats": _project_stats(cur, project, tasks)}

    if not all_done and current_status in {"completed", "complete", "done"}:
        cur.execute(
            """
            UPDATE project
            SET status = 'active',
                completed_at = NULL
            WHERE project_id = %s
            """,
            (project_id,),
        )
        return {"changed": True, "status": "active", "total_tasks": len(tasks)}

    return {"changed": False, "status": project.get("status") or "active", "total_tasks": len(tasks)}


def close_project(cur, project_id: int, summary: Optional[str] = None) -> Dict[str, Any]:
    project = _project_info(cur, project_id)
    tasks = _project_tasks(cur, project_id)
    if not tasks:
        raise HTTPException(status_code=400, detail="Cannot close a project with no tasks.")
    if not all(_is_done(task.get("status")) for task in tasks):
        raise HTTPException(status_code=400, detail="All tasks must be done before closing this project.")

    cur.execute(
        """
        UPDATE project
        SET status = 'closed',
            completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP),
            closed_at = COALESCE(closed_at, CURRENT_TIMESTAMP),
            close_summary = COALESCE(%s, close_summary)
        WHERE project_id = %s
        """,
        (summary, project_id),
    )
    project = _project_info(cur, project_id)
    return _project_stats(cur, project, tasks)


def reopen_project(cur, project_id: int) -> Dict[str, Any]:
    _project_info(cur, project_id)
    cur.execute(
        """
        UPDATE project
        SET status = 'active',
            completed_at = NULL,
            closed_at = NULL
        WHERE project_id = %s
        """,
        (project_id,),
    )
    project = _project_info(cur, project_id)
    tasks = _project_tasks(cur, project_id)
    return _project_stats(cur, project, tasks)

