from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from psycopg2.extras import RealDictCursor

from app.db import get_connection, release_connection


READONLY_DENY_RE = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|merge|grant|revoke|call|execute|copy|vacuum)\b",
    re.IGNORECASE,
)


PM_SCHEMA = """
Use PostgreSQL read-only SELECT queries.

Useful tables:
- project(project_id, name/project_name, start_date, end_date, deadline, budget, status)
- task(task_id, project_id, name/task_name, status, priority, deadline, estimated_hours, start_days_from_kickoff, duration_days, progress_percent)
- employee(employee_id, full_name, email, role_id, total_hours_per_week)
- employee_task(task_id, employee_id)
- skill(skill_id, skill_name)
- task_skill(task_id, skill_id)
- employee_skill(employee_id, skill_id, proficiency_level)
- alert(alert_id, project_id, task_id, employee_id, alert_type, status, is_resolved, created_at)

Virtual query helpers available inside mcp_query:
- employee_skill_master(employee_id, employee_name, email, role, skill_name, years_experience, skill_level)
- task_skill_master(task_id, task_name, project_id, project_name, required_skill)
- assignment_match_master(project_id, task_id, task_name, employee_id, employee_name, skills_match, missing_skills, semantic_match_score)
- vw_task_master(task_id, task_name, status, priority, deadline, estimated_hours, start_day, duration_days, project_id, project_name, required_skills, assigned_employees)

Use employee_skill_master for employee capability questions like "who knows Python".
Use task_skill_master or vw_task_master only for task/project requirement questions like "which tasks require Python".

There is also a virtual query helper named vw_task_master available inside mcp_query.
Columns: task_id, task_name, status, priority, deadline, estimated_hours, start_day,
duration_days, project_id, project_name, required_skills, assigned_employees.
""".strip()


def _serialize(value: Any) -> Any:
    if isinstance(value, Decimal):
        number = float(value)
        return int(number) if number.is_integer() else number
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    if isinstance(value, dict):
        return {key: _serialize(item) for key, item in value.items()}
    return value


def _validate_readonly_sql(query: str) -> str:
    sql = str(query or "").strip().rstrip(";")
    if not sql:
        raise ValueError("Query cannot be empty.")
    if not re.match(r"^\s*(select|with)\b", sql, flags=re.IGNORECASE):
        raise ValueError("Only read-only SELECT queries are allowed.")
    sql_without_literals = re.sub(r"'(?:''|[^'])*'", "''", sql)
    sql_without_literals = re.sub(r'"(?:""|[^"])*"', '""', sql_without_literals)
    sql_without_literals = re.sub(r"--.*?$", "", sql_without_literals, flags=re.MULTILINE)
    sql_without_literals = re.sub(r"/\*.*?\*/", "", sql_without_literals, flags=re.DOTALL)
    if READONLY_DENY_RE.search(sql_without_literals):
        raise ValueError("Only read-only SQL is allowed.")
    if ";" in sql:
        raise ValueError("Multiple SQL statements are not allowed.")
    return sql


def _table_markdown(rows: list[dict[str, Any]], limit: int = 20) -> str:
    if not rows:
        return "No data."
    visible = rows[: max(1, limit)]
    columns = list(visible[0].keys())

    def clean(value: Any) -> str:
        text = "" if value is None else str(value)
        return text.replace("|", "\\|").replace("\n", " ")

    header = "| " + " | ".join(columns) + " |"
    sep = "| " + " | ".join(["---"] * len(columns)) + " |"
    body = ["| " + " | ".join(clean(row.get(col)) for col in columns) + " |" for row in visible]
    if len(rows) > len(visible):
        body.append(f"| ... | {' | '.join([''] * (len(columns) - 1))} |")
    return "\n".join([header, sep, *body])


def _table_columns(cur, table_name: str) -> set[str]:
    cur.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        """,
        (table_name,),
    )
    return {str(row["column_name"]) for row in cur.fetchall()}


def _column_expr(alias: str, columns: set[str], column: str, fallback: str = "NULL") -> str:
    return f"{alias}.{column}" if column in columns else fallback


def _first_column_expr(alias: str, columns: set[str], candidates: list[str], fallback: str = "NULL") -> str:
    for column in candidates:
        if column in columns:
            return f"{alias}.{column}"
    return fallback


def _employee_link_column(columns: set[str]) -> str | None:
    for column in ("employee_id", "emp_id", "member_id", "owner_employee_id"):
        if column in columns:
            return column
    return None


def _compatibility_ctes(cur) -> str:
    employee_columns = _table_columns(cur, "employee")
    project_columns = _table_columns(cur, "project")
    task_columns = _table_columns(cur, "task")
    employee_task_columns = _table_columns(cur, "employee_task")
    employee_skill_columns = _table_columns(cur, "employee_skill")
    task_skill_columns = _table_columns(cur, "task_skill")
    skill_columns = _table_columns(cur, "skill")
    assignment_match_columns = _table_columns(cur, "team_assignment_match")

    employee_name_expr = _first_column_expr("e", employee_columns, ["full_name", "name", "employee_name"], "''")
    project_name_expr = _first_column_expr("p", project_columns, ["name", "project_name", "title"], "''")
    task_name_expr = _first_column_expr("t", task_columns, ["name", "task_name", "title"], "''")
    employee_task_employee_col = _employee_link_column(employee_task_columns)
    employee_skill_employee_col = _employee_link_column(employee_skill_columns)
    employee_task_sql = (
        f"""
        SELECT
            {_column_expr("et", employee_task_columns, "task_id")} AS task_id,
            et.{employee_task_employee_col} AS employee_id,
            et.{employee_task_employee_col} AS emp_id,
            et.{employee_task_employee_col} AS member_id
        FROM public.employee_task et
        """
        if "task_id" in employee_task_columns and employee_task_employee_col
        else """
        SELECT
            NULL::integer AS task_id,
            NULL::text AS employee_id,
            NULL::text AS emp_id,
            NULL::text AS member_id
        WHERE FALSE
        """
    )
    employee_skill_sql = (
        f"""
        SELECT
            es.{employee_skill_employee_col} AS employee_id,
            es.{employee_skill_employee_col} AS emp_id,
            es.{employee_skill_employee_col} AS member_id,
            {_column_expr("es", employee_skill_columns, "skill_id")} AS skill_id,
            {_first_column_expr("es", employee_skill_columns, ["years_experience", "years"], "0")} AS years_experience,
            {_first_column_expr("es", employee_skill_columns, ["skill_level", "level", "proficiency_level"], "''")} AS skill_level,
            {_first_column_expr("es", employee_skill_columns, ["skill_level", "level", "proficiency_level"], "''")} AS proficiency_level
        FROM public.employee_skill es
        """
        if employee_skill_employee_col and "skill_id" in employee_skill_columns
        else """
        SELECT
            NULL::text AS employee_id,
            NULL::text AS emp_id,
            NULL::text AS member_id,
            NULL::integer AS skill_id,
            0::numeric AS years_experience,
            NULL::text AS skill_level,
            NULL::text AS proficiency_level
        WHERE FALSE
        """
    )
    employee_skill_years_expr = _first_column_expr("es", employee_skill_columns, ["years_experience", "years"], "0")
    employee_skill_level_expr = _first_column_expr("es", employee_skill_columns, ["skill_level", "level", "proficiency_level"], "''")
    assigned_employees_expr = (
        f"""
        COALESCE((
            SELECT string_agg(DISTINCT e.full_name, ', ' ORDER BY e.full_name)
            FROM employee_task et
            JOIN employee e ON e.employee_id::text = et.{employee_task_employee_col}::text
            WHERE et.task_id = t.task_id
        ), '')
        """
        if "task_id" in employee_task_columns and employee_task_employee_col
        else "''"
    )
    employee_skill_master_sql = (
        f"""
        SELECT
            e.employee_id,
            e.full_name AS employee_name,
            e.email,
            e.role,
            s.skill_name,
            {employee_skill_years_expr} AS years_experience,
            {employee_skill_level_expr} AS skill_level
        FROM public.employee_skill es
        JOIN employee e ON e.employee_id::text = es.{employee_skill_employee_col}::text
        JOIN public.skill s ON s.skill_id = es.skill_id
        """
        if (
            employee_skill_employee_col
            and "skill_id" in employee_skill_columns
            and {"skill_id", "skill_name"}.issubset(skill_columns)
        )
        else """
        SELECT
            NULL::text AS employee_id,
            NULL::text AS employee_name,
            NULL::text AS email,
            NULL::text AS role,
            NULL::text AS skill_name,
            0::numeric AS years_experience,
            NULL::text AS skill_level
        WHERE FALSE
        """
    )
    task_skill_master_sql = (
        """
        SELECT
            t.task_id,
            t.name AS task_name,
            p.project_id,
            p.name AS project_name,
            s.skill_name AS required_skill
        FROM public.task_skill ts
        JOIN task t ON t.task_id = ts.task_id
        LEFT JOIN project p ON p.project_id = t.project_id
        JOIN public.skill s ON s.skill_id = ts.skill_id
        """
        if (
            {"task_id", "skill_id"}.issubset(task_skill_columns)
            and {"skill_id", "skill_name"}.issubset(skill_columns)
        )
        else """
        SELECT
            NULL::integer AS task_id,
            NULL::text AS task_name,
            NULL::integer AS project_id,
            NULL::text AS project_name,
            NULL::text AS required_skill
        WHERE FALSE
        """
    )
    assignment_match_sql = (
        f"""
        SELECT
            tam.project_id,
            tam.task_id,
            t.name AS task_name,
            tam.employee_id,
            e.full_name AS employee_name,
            {_column_expr("tam", assignment_match_columns, "skills_match")} AS skills_match,
            {_column_expr("tam", assignment_match_columns, "missing_skills")} AS missing_skills,
            {_column_expr("tam", assignment_match_columns, "semantic_match_score", "0")} AS semantic_match_score
        FROM public.team_assignment_match tam
        LEFT JOIN task t ON t.task_id = tam.task_id
        LEFT JOIN employee e ON e.employee_id::text = tam.employee_id::text
        """
        if {"project_id", "task_id", "employee_id"}.issubset(assignment_match_columns)
        else """
        SELECT
            NULL::integer AS project_id,
            NULL::integer AS task_id,
            NULL::text AS task_name,
            NULL::text AS employee_id,
            NULL::text AS employee_name,
            NULL::text AS skills_match,
            NULL::text AS missing_skills,
            0::double precision AS semantic_match_score
        WHERE FALSE
        """
    )

    return f"""
WITH employee AS (
    SELECT
        {_column_expr("e", employee_columns, "employee_id")} AS employee_id,
        {_column_expr("e", employee_columns, "employee_id")} AS id,
        {employee_name_expr} AS full_name,
        {employee_name_expr} AS name,
        {employee_name_expr} AS employee_name,
        {_column_expr("e", employee_columns, "email")} AS email,
        {_column_expr("e", employee_columns, "role_id")} AS role_id,
        COALESCE(
            NULLIF({_first_column_expr("e", employee_columns, ["role", "role_id"], "''")}::text, ''),
            ''
        ) AS role,
        {_column_expr("e", employee_columns, "total_hours_per_week", "0")} AS total_hours_per_week
    FROM public.employee e
),
project AS (
    SELECT
        {_column_expr("p", project_columns, "project_id")} AS project_id,
        {project_name_expr} AS name,
        {project_name_expr} AS project_name,
        {_column_expr("p", project_columns, "description")} AS description,
        {_column_expr("p", project_columns, "start_date")} AS start_date,
        {_column_expr("p", project_columns, "end_date")} AS end_date,
        {_column_expr("p", project_columns, "deadline")} AS deadline,
        {_first_column_expr("p", project_columns, ["budget", "planned_budget"], "NULL")} AS budget,
        {_column_expr("p", project_columns, "status")} AS status,
        {_column_expr("p", project_columns, "manager_id")} AS manager_id,
        {_column_expr("p", project_columns, "completed_at")} AS completed_at,
        {_column_expr("p", project_columns, "closed_at")} AS closed_at
    FROM public.project p
),
task AS (
    SELECT
        {_column_expr("t", task_columns, "task_id")} AS task_id,
        {_column_expr("t", task_columns, "project_id")} AS project_id,
        {task_name_expr} AS name,
        {task_name_expr} AS task_name,
        {_column_expr("t", task_columns, "description")} AS description,
        {_column_expr("t", task_columns, "status")} AS status,
        {_column_expr("t", task_columns, "priority")} AS priority,
        {_column_expr("t", task_columns, "deadline")} AS deadline,
        {_column_expr("t", task_columns, "estimated_hours")} AS estimated_hours,
        {_column_expr("t", task_columns, "start_days_from_kickoff", "0")} AS start_days_from_kickoff,
        {_column_expr("t", task_columns, "duration_days", "1")} AS duration_days,
        {_column_expr("t", task_columns, "progress_percent", "0")} AS progress_percent,
        {_column_expr("t", task_columns, "owner_employee_id")} AS owner_employee_id,
        {_column_expr("t", task_columns, "category")} AS category,
        {_column_expr("t", task_columns, "tag")} AS tag
    FROM public.task t
),
employee_task AS (
    {employee_task_sql}
),
employee_skill AS (
    {employee_skill_sql}
),
employee_skill_master AS (
    {employee_skill_master_sql}
),
task_skill_master AS (
    {task_skill_master_sql}
),
assignment_match_master AS (
    {assignment_match_sql}
),
vw_task_master AS (
    SELECT
        t.task_id,
        COALESCE(t.name, '') AS task_name,
        t.status,
        t.priority,
        t.deadline,
        t.estimated_hours,
        COALESCE(t.start_days_from_kickoff, 0) AS start_day,
        COALESCE(t.duration_days, 1) AS duration_days,
        p.project_id,
        COALESCE(p.name, '') AS project_name,
        COALESCE((
            SELECT string_agg(DISTINCT s.skill_name, ', ' ORDER BY s.skill_name)
            FROM task_skill_master ts
            JOIN public.skill s ON s.skill_name = ts.required_skill
            WHERE ts.task_id = t.task_id
        ), '') AS required_skills,
        {assigned_employees_expr} AS assigned_employees
    FROM task t
    LEFT JOIN project p ON p.project_id = t.project_id
)
""".strip()


def _with_virtual_views(cur, sql: str) -> str:
    if not re.match(r"^\s*with\b", sql, flags=re.IGNORECASE):
        return f"{_compatibility_ctes(cur)}\n{sql}"
    return sql


def _execute_select(sql: str, max_rows: int = 100) -> list[dict[str, Any]]:
    safe_sql = _validate_readonly_sql(sql)
    max_rows = max(1, min(int(max_rows or 100), 500))

    conn = get_connection()
    if not conn:
        raise RuntimeError("Database connection not available.")
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            wrapped = f"SELECT * FROM ({_with_virtual_views(cur, safe_sql)}) AS pm_query LIMIT {max_rows}"
            cur.execute(wrapped)
            return [_serialize(dict(row)) for row in cur.fetchall()]
    finally:
        release_connection(conn)


def _fallback_sql_for_question(question: str) -> str:
    lower = question.lower()
    if "employee" in lower or "employees" in lower:
        return """
        SELECT employee_id, full_name AS employee_name, email, total_hours_per_week
        FROM employee
        ORDER BY full_name NULLS LAST, employee_id
        """
    if "project" in lower and "active" in lower:
        return """
        SELECT project_id, name AS project_name, start_date, end_date, deadline, status
        FROM project
        ORDER BY deadline NULLS LAST, project_id
        """
    return """
    SELECT task_id, task_name, status, priority, deadline, project_id, project_name, required_skills, assigned_employees
    FROM vw_task_master
    ORDER BY deadline NULLS LAST, task_id
    """


class ConstellaToolService:
    def extract(self, text: str) -> dict[str, Any]:
        words = sorted({word.strip(".,;:()[]{}").lower() for word in text.split() if len(word) > 2})
        return {"text": text, "skills": words[:30]}

    def search(self, query: str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
        filters = filters or {}
        safe_query = query.replace("'", "''")
        rows = _execute_select(
            """
            SELECT skill_id, skill_name
            FROM skill
            WHERE skill_name ILIKE %s
            ORDER BY skill_name
            """.replace("%s", f"'%%{safe_query}%%'"),
            max_rows=50,
        )
        return {"query": query, "filters": filters, "results": rows}

    def get_gap(self, project_id: int) -> dict[str, Any]:
        return {"project_id": project_id, "missing_skills": []}

    def get_relationship_graph(self, skill_id: int) -> dict[str, Any]:
        rows = _execute_select(
            f"""
            SELECT s.skill_id, s.skill_name
            FROM skill s
            WHERE s.skill_id = {int(skill_id)}
            """,
            max_rows=1,
        )
        return {"skill_id": skill_id, "skill": rows[0] if rows else None, "parents": [], "children": []}

    def ask_pm(
        self,
        question: str,
        max_rows: int = 20,
        context: str | None = None,
        last_mentioned_employee_name: str | None = None,
    ) -> dict[str, Any]:
        sql = _fallback_sql_for_question(question)
        rows = _execute_select(sql, max_rows=max_rows)
        return {
            "question": question,
            "sql": sql,
            "sql_source": "fallback",
            "row_count": len(rows),
            "columns": list(rows[0].keys()) if rows else [],
            "summary": f"Found {len(rows)} row(s) for your question." if rows else "No results found for your question.",
            "table_markdown": _table_markdown(rows, limit=min(max_rows, 10)),
            "rows": rows,
        }

    def get_schema(self) -> dict[str, Any]:
        return {
            "schema": PM_SCHEMA,
            "allowed_tables": [
                "project",
                "task",
                "employee",
                "employee_task",
                "skill",
                "task_skill",
                "employee_skill",
                "alert",
                "vw_task_master",
            ],
            "notes": "Use read-only SQL for mcp_query. Use create_task for task creation.",
        }

    def mcp_query(self, query: str, max_rows: int = 100) -> dict[str, Any]:
        sql = _validate_readonly_sql(query)
        rows = _execute_select(sql, max_rows=max_rows)
        return {
            "query": sql,
            "row_count": len(rows),
            "columns": list(rows[0].keys()) if rows else [],
            "rows": rows,
            "table_markdown": _table_markdown(rows, limit=min(max_rows, 20)),
        }

    def create_task(
        self,
        project_id: int,
        name: str,
        description: str | None = None,
        status: str = "todo",
        estimated_hours: int | None = None,
        priority: str | None = None,
        deadline: str | None = None,
    ) -> dict[str, Any]:
        conn = get_connection()
        if not conn:
            raise RuntimeError("Database connection not available.")
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    """
                    INSERT INTO task (project_id, name, description, status, estimated_hours, priority, deadline)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING task_id, project_id, name, description, status, estimated_hours, priority, deadline
                    """,
                    (project_id, name, description, status, estimated_hours, priority, deadline),
                )
                row = _serialize(dict(cur.fetchone()))
            conn.commit()
            return {"summary": "Task created successfully.", "task": row}
        except Exception:
            conn.rollback()
            raise
        finally:
            release_connection(conn)
