from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query

from app.auth_guard import get_current_user
from app.db import get_connection, release_connection
from app.permissions import (
    ensure_project_management_access,
    fetch_current_employee,
    get_employee_link_column,
    get_role_name_select_expression,
    get_table_columns,
)
from app.project_work_style.storage import load_work_style_reports
from app.recommendation_service import rank_candidates


router = APIRouter(prefix="/employees", tags=["employees"])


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
    for employee_id, skill_name in cur.fetchall():
        if skill_name:
            result.setdefault(str(employee_id), []).append(str(skill_name))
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


def _project_member_ids(cur, project_id: Optional[int]) -> set[str]:
    if not project_id:
        return set()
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


@router.get("/search")
def search_employees(
    project_id: Optional[int] = Query(None, ge=1),
    search: Optional[str] = None,
    skill: Optional[str] = None,
    department: Optional[str] = None,
    role: Optional[str] = None,
    availability: Optional[str] = None,
    exclude_project_members: bool = False,
    page: int = Query(1, ge=1),
    limit: int = Query(30, ge=1, le=100),
    user=Depends(get_current_user),
):
    conn = get_connection()
    if conn is None:
        return {"employees": [], "total": 0, "page": page, "limit": limit}
    cur = conn.cursor()
    try:
        current_employee = fetch_current_employee(cur, user)
        ensure_project_management_access(cur, current_employee, project_id)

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
        where = [
            "COALESCE(e.employment_status, 'active') = 'active'",
            f"{role_key_expr} NOT IN ('pm', 'projectmanager')",
        ]
        params: List[Any] = []
        if search and search.strip():
            needle = f"%{search.strip()}%"
            where.append(
                f"""(
                  e.full_name ILIKE %s
                  OR e.email ILIKE %s
                  OR COALESCE({role_expr}, '') ILIKE %s
                  OR COALESCE({department_expr}, '') ILIKE %s
                  OR EXISTS (
                    SELECT 1
                    FROM employee_skill es_s
                    JOIN skill s_s ON s_s.skill_id = es_s.skill_id
                    WHERE es_s.employee_id::text = e.employee_id::text
                      AND s_s.skill_name ILIKE %s
                  )
                )"""
            )
            params.extend([needle] * 5)
        if skill and skill.strip():
            where.append(
                """
                EXISTS (
                  SELECT 1
                  FROM employee_skill es_filter
                  JOIN skill s_filter ON s_filter.skill_id = es_filter.skill_id
                  WHERE es_filter.employee_id::text = e.employee_id::text
                    AND s_filter.skill_name ILIKE %s
                )
                """
            )
            params.append(f"%{skill.strip()}%")
        if department and department.strip():
            where.append(f"COALESCE({department_expr}, '') ILIKE %s")
            params.append(f"%{department.strip()}%")
        if role and role.strip():
            where.append(f"COALESCE({role_expr}, '') ILIKE %s")
            params.append(f"%{role.strip()}%")

        project_members = _project_member_ids(cur, project_id)
        if exclude_project_members and project_members:
            where.append("e.employee_id::text <> ALL(%s)")
            params.append(sorted(project_members))

        cur.execute(
            f"""
            SELECT COUNT(*)
            FROM employee e
            {role_join}
            {department_join}
            WHERE {" AND ".join(where)}
            """,
            params,
        )
        total = int(cur.fetchone()[0] or 0)
        offset = (page - 1) * limit
        cur.execute(
            f"""
            SELECT e.employee_id::text, e.full_name, e.email,
                   {role_expr} AS role, {department_expr} AS department
            FROM employee e
            {role_join}
            {department_join}
            WHERE {" AND ".join(where)}
            ORDER BY e.full_name, e.email
            LIMIT %s OFFSET %s
            """,
            params + [limit, offset],
        )
        employees = [
            {
                "employee_id": employee_id,
                "id": employee_id,
                "name": name or email or "Employee",
                "email": email or "",
                "role": role_name or "",
                "department": department_name or "",
            }
            for employee_id, name, email, role_name, department_name in cur.fetchall()
        ]
        employee_ids = [item["employee_id"] for item in employees]
        skills_by_employee = _employee_skills(cur, employee_ids)
        counts = _assignment_counts(cur, employee_ids)
        work_style_by_employee = load_work_style_reports(cur, employee_ids)
        for employee in employees:
            employee["skills"] = skills_by_employee.get(employee["employee_id"], [])
            employee["assigned_tasks"] = counts.get(employee["employee_id"], 0)
            employee["work_style"] = work_style_by_employee.get(
                employee["employee_id"], {}
            )

        ranked = rank_candidates(employees, [skill] if skill else [], project_members)
        if availability:
            key = availability.strip().lower()
            ranked = [
                item for item in ranked
                if key in str(item.get("workload_signal") or "").lower()
            ]
        return {"employees": ranked, "total": total, "page": page, "limit": limit}
    finally:
        cur.close()
        release_connection(conn)
