from __future__ import annotations
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Protocol, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.graph import END, START, StateGraph

try:
    from dotenv import load_dotenv
except Exception:
    load_dotenv = None

try:
    from langchain_groq import ChatGroq
except Exception:
    ChatGroq = None


HELP_TEXT = """Commands:
  help
  tools
  exit
Examples:
  create task for project 12: Build API integration
  show me all blocked tasks from last month
  what did we decide about incident workflow?
  what is the status of project 5 tasks?
"""

logger = logging.getLogger(__name__)


class GraphState(TypedDict):
    messages: list[BaseMessage]
    summary: str
    query_buffer: str
    context_docs: list[str]
    last_employee_name: str
    next_action: str
    selected_tool: str | None
    tool_args: dict[str, Any]
    final_response: str
    debug_query: str
    pagination_topic: str
    pagination_offset: int
    pagination_limit: int


class ToolLike(Protocol):
    name: str

    async def ainvoke(self, args: dict[str, Any]) -> Any:
        ...


class RuntimeContext:
    def __init__(
        self,
        session: Any | None,
        tools: dict[str, ToolLike],
        llm: Any | None,
    ) -> None:
        self.session = session
        self.tools = tools
        self.llm = llm
        self.schema_cache: str | None = None


def maybe_load_env() -> None:
    if load_dotenv is None:
        return
    for candidate in [Path(".env"), Path("1_introdction") / ".env"]:
        if candidate.exists():
            load_dotenv(candidate)


def _last_user_text(messages: list[BaseMessage]) -> str:
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            content = message.content
            if isinstance(content, str):
                return content
            return str(content)
    return ""


def _is_complex_query(text: str) -> bool:
    text_lower = text.lower()
    patterns = [
        r"\bshow me all\b",
        r"\bblocked tasks?\b",
        r"\blast month\b",
        r"\blast week\b",
        r"\bstatus\b",
        r"\boverdue\b",
        r"\bdependency\b",
        r"\balert\b",
    ]
    return any(re.search(pattern, text_lower) for pattern in patterns)


def _requires_live_data(text: str) -> bool:
    return bool(
        re.search(
            r"\b(status|current|today|blocked|overdue|deadline|progress|row count|how many tasks?)\b",
            text.lower(),
        )
    )


def _prefer_query_agent(text: str) -> bool:
    lower = text.lower()
    # Route operational PM analytics to mcp_query instead of pm.ask fallback.
    if re.search(r"\b(tasks?|blocked|overdue|running|active)\b", lower):
        return True
    if re.search(r"\bprojects?\b", lower) and re.search(r"\b(status|running|active)\b", lower):
        return True
    if re.search(r"\btasks?\b.*\bproject\b", lower):
        return True
    if re.search(r"\bemployees?\b", lower):
        return True
    if re.search(r"\b(skill|skills|need|needs|require|requires|who|what|which)\b", lower):
        return True
    return False


def _is_pagination_followup(text: str) -> bool:
    lower = text.lower().strip()
    patterns = [
        r"\bshow\b.*\bmore\b",
        r"\bnext\b\s*\d*\b",
        r"\b10\s+more\b",
        r"\bshow\s+the\s+\d+\s+more\b",
        r"\bshow\s+last\s+\d+\b",
    ]
    return any(re.search(pattern, lower) for pattern in patterns)


def _parse_create_task(text: str) -> dict[str, Any] | None:
    if not re.search(r"\bcreate\s+task\b", text, flags=re.IGNORECASE):
        return None

    project_match = re.search(r"\bproject\s+(\d+)\b", text, flags=re.IGNORECASE)
    if not project_match:
        return {"error": "Please include a project id, e.g. 'create task for project 7: Task name'"}

    name_match = re.search(r"create\s+task(?:\s+for\s+project\s+\d+)?\s*[:\-]\s*(.+)$", text, flags=re.IGNORECASE)
    task_name = name_match.group(1).strip() if name_match else "New Task"

    return {
        "project_id": int(project_match.group(1)),
        "name": task_name,
        "status": "todo",
    }


async def _read_schema_resource(runtime: RuntimeContext) -> str:
    if runtime.schema_cache:
        return runtime.schema_cache

    schema_value: str | None = None
    try:
        resources = await runtime.session.list_resources()
        for resource in resources.resources:
            uri = str(resource.uri)
            if uri == "pm://schema":
                read_result = await runtime.session.read_resource(resource.uri)
                contents = read_result.contents or []
                if contents:
                    content = contents[0]
                    if hasattr(content, "text"):
                        schema_value = str(getattr(content, "text"))
                    elif hasattr(content, "blob"):
                        schema_value = str(getattr(content, "blob"))
                break
    except Exception:
        schema_value = None

    if not schema_value and "get_pm_schema" in runtime.tools:
        try:
            schema_payload = await runtime.tools["get_pm_schema"].ainvoke({})
            schema_value = json.dumps(schema_payload, ensure_ascii=False, indent=2)
        except Exception:
            schema_value = None

    runtime.schema_cache = schema_value or "{}"
    return runtime.schema_cache


async def _generate_query_spec(
    runtime: RuntimeContext,
    user_text: str,
    summary: str,
    schema: str,
    state: GraphState,
) -> dict[str, Any]:
    text_lower = user_text.lower()
    page_size = int(state.get("pagination_limit") or 10)
    prev_topic = str(state.get("pagination_topic") or "")
    prev_offset = int(state.get("pagination_offset") or 0)
    tasks_for_project_id: int | None = None
    tasks_for_named_project: str | None = None

    if re.search(r"\b(project|projects)\b", text_lower) and re.search(
        r"\b(active|running|current|working\s+on|work(?:ing)?\s+on\s+now|in\s+progress)\b",
        text_lower,
    ) and not re.search(r"\bmissing\s+skills?\b|\bskills?\s+(?:are\s+)?missing\b", text_lower):
        sql = (
            "SELECT project_id, name AS project_name, status, start_date, end_date, deadline "
            "FROM project "
            "WHERE LOWER(COALESCE(status, '')) NOT IN ('closed', 'completed', 'done', 'archived') "
            "ORDER BY deadline NULLS LAST, project_id"
        )
        return {"sql": sql, "reason": "Active projects mapped to non-closed project statuses"}

    if re.search(r"\b(blocked|overdue)\b", text_lower) and re.search(r"\btasks?\b", text_lower):
        sql = (
            "SELECT t.task_id, t.name AS task_name, t.status, t.deadline, p.name AS project_name "
            "FROM task t "
            "LEFT JOIN project p ON p.project_id = t.project_id "
            "WHERE LOWER(COALESCE(t.status, '')) = 'blocked' "
            "OR (t.deadline IS NOT NULL AND t.deadline < current_date "
            "AND LOWER(COALESCE(t.status, '')) NOT IN ('completed', 'done', 'closed')) "
            "ORDER BY t.deadline NULLS LAST, t.task_id"
        )
        return {"sql": sql, "reason": "Blocked or overdue task check using real task status/deadline"}

    project_workload_match = re.search(
        r"\bemployees?\s+(?:in|on|for)\s+(.+?)\s+project\b.*\bworkload\b|\bworkload\b.*\bemployees?\s+(?:in|on|for)\s+(.+?)\s+project\b",
        user_text,
        flags=re.IGNORECASE,
    )
    if project_workload_match:
        raw_project_name = (project_workload_match.group(1) or project_workload_match.group(2) or "").strip()
        project_name = re.sub(r"[^\w\s\-]", " ", raw_project_name).strip()
        escaped_project_name = project_name.replace("'", "''").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        sql = (
            "SELECT e.employee_id, e.employee_name, p.name AS project_name, "
            "COUNT(DISTINCT t.task_id) AS assigned_tasks, "
            "COALESCE(SUM(COALESCE(t.estimated_hours, 0)), 0) AS estimated_hours "
            "FROM employee e "
            "JOIN employee_task et ON e.employee_id::text = et.employee_id::text "
            "JOIN task t ON t.task_id = et.task_id "
            "JOIN project p ON p.project_id = t.project_id "
            f"WHERE p.name ILIKE '%%{escaped_project_name}%%' "
            "GROUP BY e.employee_id, e.employee_name, p.name "
            "ORDER BY estimated_hours DESC, assigned_tasks DESC, e.employee_name ASC"
        )
        return {"sql": sql, "reason": "Project employee workload aggregation"}

    if re.search(r"\bworkload\b", text_lower) and re.search(r"\bemployees?\b|\beach\s+employee\b", text_lower):
        active_status_filter = "LOWER(COALESCE(p.status, '')) NOT IN ('closed', 'completed', 'done', 'archived')"
        sql = (
            "SELECT e.employee_id, e.employee_name, e.email, "
            f"COUNT(DISTINCT CASE WHEN {active_status_filter} THEN t.task_id END) AS active_tasks, "
            f"COALESCE(SUM(CASE WHEN {active_status_filter} THEN COALESCE(t.estimated_hours, 0) ELSE 0 END), 0) AS estimated_hours, "
            f"COALESCE(string_agg(DISTINCT CASE WHEN {active_status_filter} THEN p.name END, ', '), '') AS active_projects "
            "FROM employee e "
            "LEFT JOIN employee_task et ON e.employee_id::text = et.employee_id::text "
            "LEFT JOIN task t ON t.task_id = et.task_id "
            "LEFT JOIN project p ON p.project_id = t.project_id "
            "GROUP BY e.employee_id, e.employee_name, e.email "
            "ORDER BY estimated_hours DESC, active_tasks DESC, e.employee_name ASC "
            "LIMIT 100"
        )
        return {"sql": sql, "reason": "Employee active workload aggregation"}

    if re.search(r"\bmissing\s+skills?\b|\bskills?\s+(?:are\s+)?missing\b", text_lower):
        active_project_filter = "LOWER(COALESCE(p.status, '')) NOT IN ('closed', 'completed', 'done', 'archived')"
        sql = (
            "SELECT am.project_name, am.task_name, am.employee_name, am.missing_skills, am.semantic_match_score "
            "FROM assignment_match_master am "
            "JOIN project p ON p.project_id = am.project_id "
            f"WHERE {active_project_filter} "
            "AND COALESCE(NULLIF(TRIM(am.missing_skills::text), ''), '') NOT IN ('', '[]', 'null') "
            "ORDER BY am.project_name ASC, am.task_name ASC, am.employee_name ASC "
            "LIMIT 50"
        )
        return {"sql": sql, "reason": "Missing skills from saved team assignment matches for active projects"}

    # =========================================================================
    # 1. PRIMARY PATH: LLM Query Generation (Moved to the top!)
    # =========================================================================
    recent_messages = state.get("messages", [])[-4:]
    history_lines: list[str] = []
    for message in recent_messages:
        content = message.content if isinstance(message.content, str) else str(message.content)
        if isinstance(message, HumanMessage):
            history_lines.append(f"User: {content}")
        elif isinstance(message, AIMessage):
            history_lines.append(f"Bot: {content}")
    history_text = "\n".join(history_lines) if history_lines else "none"

    if runtime.llm is not None:
        prompt = (
            "You are a query agent. Generate strict JSON with keys sql and reason. "
            "Return one read-only SQL query only. Use the schema context.\n"
            f"Conversation summary: {summary or 'none'}\n"
            f"Recent chat history:\n{history_text}\n"
            f"Schema resource: {schema}\n"
            "INTENT RULE: First identify the entity and intent before choosing a data source. "
            "Employee skills and task required skills are different concepts and must never be confused. "
            "If the user asks who knows, has, can work with, has experience with, or is capable in a skill, "
            "the entity is Employee and the intent is employee capability search. Query employee_skill_master. "
            "Do not search tasks for employee capability questions. "
            "If the user asks which tasks require/need/use a skill, the entity is Task and the intent is task requirement search. "
            "Query task_skill_master or vw_task_master. "
            "If the user asks what skills are needed for a project, query task_skill_master or vw_task_master by project. "
            "If the user asks why an employee was assigned to a task, query assignment_match_master and include semantic_match_score, "
            "skills_match, missing_skills, employee, task, and project context where possible. "
            "For employee skill searches, rank by relevance, skill_level, years_experience, and employee name. "
            "Use semantic reasoning where possible: Python may relate to Pandas or NumPy; REST API may relate to Web API; "
            "Backend Development may relate to FastAPI or ASP.NET Core. Avoid false equivalences: Java is not JavaScript, "
            ".NET is not Neural Network, SQL is not NoSQL, HTML is not React, Python is not PyTorch.\n"
            "VIRTUAL VIEW RULE: employee_skill_master has employee_id, employee_name, email, role, skill_name, years_experience, skill_level. "
            "task_skill_master has task_id, task_name, project_id, project_name, required_skill. "
            "assignment_match_master has project_id, task_id, task_name, employee_id, employee_name, skills_match, missing_skills, semantic_match_score. "
            "CRITICAL SCHEMA RULE: You have access to a master view called vw_task_master. "
            "This view perfectly pre-joins projects, tasks, skills, and employees.\n"
            "The columns in vw_task_master are: task_id, task_name, status, priority, deadline, "
            "estimated_hours, start_day, duration_days, project_id, project_name, required_skills, "
            "assigned_employees.\n"
            "Note that required_skills and assigned_employees are comma-separated text strings.\n"
            "Whenever the user asks a question about task skills, assigned employees, or project tasks, "
            "you MUST query vw_task_master directly (e.g., SELECT DISTINCT required_skills FROM vw_task_master "
            "WHERE task_name ILIKE '%%Dataset Search%%'). DO NOT attempt to manually JOIN the base tables "
            "(task, skill, employee, task_skill, employee_task).\n"
            "HOWEVER, if the user asks for general employee information (e.g., 'who is X', 'list all employees') "
            "WITHOUT mentioning tasks or projects, you MUST query the base employee table directly (e.g., SELECT * FROM employee WHERE name ILIKE '%%X%%'). "
            "Only use vw_task_master when the question explicitly involves the relationship between tasks, projects, skills, or assignments.\n"
            "Always use SELECT DISTINCT to avoid returning duplicate rows.\n"
            "CRITICAL SQL RULE: When using LIKE or ILIKE, you MUST use double percent signs (%%) for wildcards instead of a single percent sign (%). "
            "This is because the backend python database driver uses % for string interpolation. For example, use '%%Dataset Search%%' instead of '%Dataset Search%'.\n"
            "If you select the assigned_employees column, wrap it like this to handle empty values: COALESCE(NULLIF(TRIM(assigned_employees), ''), 'Unassigned') AS assigned_employees\n"
            f"User question: {user_text}\n"
            "JSON only."
        )
        try:
            response = await runtime.llm.ainvoke(prompt)
            content = str(response.content).strip()
            
            # Better markdown stripping just in case the LLM adds text
            content = re.sub(r"^```(?:json)?\n?", "", content)
            content = re.sub(r"\n?```$", "", content).strip()
            
            logger.debug("LLM raw query content: %s", content)
            
            payload = json.loads(content)
            sql = str(payload.get("sql", "")).strip()
            reason = str(payload.get("reason", "")).strip() or "LLM-generated"
            if sql:
                return {"sql": sql, "reason": reason}
        except Exception as e:
            logger.debug("LLM query generation failed: %s", e)
            pass
    # =========================================================================
    # 2. FALLBACK PATH: Deterministic Regex Rules (Executes only if LLM fails)
    # =========================================================================
    employee_skill_match = re.search(
        r"\b(?:who|which\s+employees?|find|show|list)\b.*\b(?:knows?|has|have|experience|experienced|can\s+work|capable|developers?)\b\s+(?:with|in|on|of)?\s*(.+)$",
        user_text,
        flags=re.IGNORECASE,
    )
    developer_search_match = re.search(
        r"\b(?:find|show|list)\s+(.+?)\s+developers?\b",
        user_text,
        flags=re.IGNORECASE,
    )
    is_task_requirement_intent = bool(
        re.search(
            r"\b(?:which|show|list|find)\s+tasks?\b|\btasks?\s+(?:that\s+)?(?:require|requires|required|requiring|need|needs|needed|use|using)\b",
            text_lower,
        )
    )
    if (employee_skill_match or developer_search_match) and not is_task_requirement_intent:
        raw_skill_query = developer_search_match.group(1) if developer_search_match else employee_skill_match.group(1)
        skill_query = re.sub(r"[^\w\s\.\+#-]", " ", raw_skill_query).strip()
        if not skill_query:
            skill_query = user_text
        terms = [skill_query]
        semantic_groups = {
            "python": ["python", "pandas", "numpy"],
            "data analysis": ["data analysis", "data cleaning", "pandas", "numpy"],
            "machine learning": ["machine learning", "scikit-learn", "sklearn"],
            "backend": ["backend", "fastapi", "asp.net core", "rest api", "web api"],
            "backend development": ["backend", "fastapi", "asp.net core", "rest api", "web api"],
            "rest api": ["rest api", "web api", "api development", "fastapi"],
            "docker": ["docker", "containerization", "containers"],
            "react": ["react", "frontend development"],
        }
        normalized_skill_query = skill_query.lower()
        for key, values in semantic_groups.items():
            if key in normalized_skill_query:
                terms = values
                break
        predicates = []
        for term in terms:
            escaped = term.replace("'", "''").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            predicates.append(f"skill_name ILIKE '%%{escaped}%%'")
        sql = (
            "SELECT employee_id, employee_name, email, role, skill_name, years_experience, skill_level "
            "FROM employee_skill_master "
            f"WHERE {' OR '.join(predicates)} "
            "ORDER BY "
            "CASE LOWER(COALESCE(skill_level, '')) "
            "WHEN 'expert' THEN 5 WHEN 'senior' THEN 4 WHEN 'mid-level' THEN 3 WHEN 'junior' THEN 2 ELSE 1 END DESC, "
            "years_experience DESC NULLS LAST, employee_name ASC "
            "LIMIT 20"
        )
        return {"sql": sql, "reason": "Employee capability search using employee skills"}

    task_skill_match = re.search(
        r"\b(?:tasks?|work)\b.*\b(?:require|requires|required|requiring|need|needs|needed|using|use)\b\s+(.+)$",
        user_text,
        flags=re.IGNORECASE,
    )
    if task_skill_match:
        skill_query = re.sub(r"[^\w\s\.\+#-]", " ", task_skill_match.group(1)).strip()
        escaped = skill_query.replace("'", "''").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        sql = (
            "SELECT task_id, task_name, project_id, project_name, required_skill "
            "FROM task_skill_master "
            f"WHERE required_skill ILIKE '%%{escaped}%%' "
            "ORDER BY project_name ASC, task_name ASC "
            "LIMIT 50"
        )
        return {"sql": sql, "reason": "Task requirement search using task required skills"}

    if "employee" in text_lower:
        if re.search(r"\blast\s+\d+\s+employees?\b", text_lower):
            limit_match = re.search(r"\blast\s+(\d+)\s+employees?\b", text_lower)
            limit = int(limit_match.group(1)) if limit_match else page_size
            sql = (
                "SELECT id AS employee_id, name AS employee_name, email, role, total_hours_per_week "
                "FROM employee "
                "ORDER BY name DESC, id DESC "
                f"LIMIT {max(1, min(limit, 100))} OFFSET 0"
            )
            return {
                "sql": sql,
                "reason": "Employees page in descending order",
                "pagination_topic": "employees_desc",
                "pagination_offset": 0,
                "pagination_limit": max(1, min(limit, 100)),
            }

        limit_match = re.search(r"\b(?:next|show)\s+(\d+)\b", text_lower)
        requested_limit = int(limit_match.group(1)) if limit_match else page_size
        limit = max(1, min(requested_limit, 100))
        is_followup = _is_pagination_followup(text_lower)
        use_desc = prev_topic == "employees_desc"
        offset = prev_offset + page_size if is_followup and prev_topic.startswith("employees") else 0
        order = "DESC, id DESC" if use_desc else "ASC, id ASC"
        topic = "employees_desc" if use_desc else "employees_asc"
        sql = (
            "SELECT id AS employee_id, name AS employee_name, email, role, total_hours_per_week "
            "FROM employee "
            f"ORDER BY name {order} "
            f"LIMIT {limit} OFFSET {offset}"
        )
        return {
            "sql": sql,
            "reason": "Employees paginated listing",
            "pagination_topic": topic,
            "pagination_offset": offset,
            "pagination_limit": limit,
        }

    id_patterns = [
        r"\btasks?\s+(?:for|of|in)\s+project\s+(\d+)\b",
        r"\bproject\s+(\d+)\s+tasks?\b",
    ]
    for pattern in id_patterns:
        match = re.search(pattern, text_lower, flags=re.IGNORECASE)
        if match:
            tasks_for_project_id = int(match.group(1))
            break

    name_patterns = [
        r"\btasks?\s+(?:for|of|in)\s+(.+?)\s+project\b",
        r"\bproject\s+(.+?)\s+tasks?\b",
        r"\btasks?\s+for\s+project\s+(.+)$",
    ]
    for pattern in name_patterns:
        match = re.search(pattern, user_text, flags=re.IGNORECASE)
        if not match:
            continue
        candidate = re.sub(r"[^\w\s\-]", "", match.group(1)).strip()
        if not candidate:
            continue
        if candidate.lower() in {"the", "a", "an", "this", "that", "all"}:
            continue
        tasks_for_named_project = candidate[:80]
        break

    if tasks_for_project_id is not None:
        project_id = tasks_for_project_id
        sql = (
            "SELECT t.task_id, t.name AS task_name, t.status, t.priority, t.deadline, t.estimated_hours, "
            "p.project_id, p.name AS project_name "
            "FROM task t "
            "JOIN project p ON p.project_id = t.project_id "
            f"WHERE p.project_id = {project_id} "
            "ORDER BY t.deadline NULLS LAST, t.task_id"
        )
        return {"sql": sql, "reason": "Tasks filtered by project id"}

    if tasks_for_named_project is not None:
        safe_name = tasks_for_named_project
        if safe_name:
            like_esc = safe_name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like_pattern = f"%%{like_esc}%%"
            sql = (
                "SELECT t.task_id, t.name AS task_name, t.status, t.priority, t.deadline, t.estimated_hours, "
                "p.project_id, p.name AS project_name "
                "FROM task t "
                "JOIN project p ON p.project_id = t.project_id "
                f"WHERE p.name ILIKE '{like_pattern}' "
                "ORDER BY t.deadline NULLS LAST, t.task_id"
            )
            return {"sql": sql, "reason": "Tasks filtered by project name"}

    mentions_tasks_and_project = bool(re.search(r"\btasks?\b", text_lower) and re.search(r"\bproject\b", text_lower))
    if (
        not mentions_tasks_and_project
        and (
            re.search(r"\b(list|show)\b.*\ball\b.*\btasks?\b", text_lower)
            or re.fullmatch(r"\s*list\s+tasks\s*", text_lower)
        )
    ):
        sql = (
            "SELECT t.task_id, t.name AS task_name, t.status, t.priority, t.deadline, t.estimated_hours, "
            "p.project_id, p.name AS project_name "
            "FROM task t "
            "LEFT JOIN project p ON p.project_id = t.project_id "
            "ORDER BY t.deadline NULLS LAST, t.task_id"
        )
        return {"sql": sql, "reason": "All tasks listing"}

    if re.search(r"\b(running|active)\b.*\bprojects?\b", text_lower) or re.search(r"\bprojects?\b.*\b(running|active)\b", text_lower):
        sql = (
            "SELECT p.project_id, p.name AS project_name, p.start_date, p.end_date, p.deadline, p.budget "
            "FROM project p "
            "WHERE p.start_date IS NOT NULL "
            "AND p.start_date <= current_date "
            "AND (p.end_date IS NULL OR p.end_date >= current_date) "
            "ORDER BY p.end_date NULLS LAST, p.project_id"
        )
        return {"sql": sql, "reason": "Currently running projects"}

    if "blocked" in text_lower and "last month" in text_lower:
        sql = (
            "SELECT t.task_id, t.name AS task_name, t.status, t.deadline, p.name AS project_name "
            "FROM task t "
            "JOIN project p ON p.project_id = t.project_id "
            "WHERE LOWER(t.status) = 'blocked' "
            "AND t.deadline >= date_trunc('month', current_date - interval '1 month') "
            "AND t.deadline < date_trunc('month', current_date) "
            "ORDER BY t.deadline DESC"
        )
        return {"sql": sql, "reason": "Blocked tasks in prior month"}

    sql = (
        "SELECT t.task_id, t.name AS task_name, t.status, t.deadline, p.name AS project_name "
        "FROM task t "
        "JOIN project p ON p.project_id = t.project_id "
        "ORDER BY t.deadline NULLS LAST, t.task_id "
        "LIMIT 100"
    )
    return {
        "sql": sql,
        "reason": "Fallback query for PM task visibility",
        "pagination_topic": "",
        "pagination_offset": 0,
        "pagination_limit": page_size,
    }


def _format_value(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"none", "null", ""} else text


def _format_percent(value: Any) -> str:
    try:
        number = float(value or 0)
    except Exception:
        return ""
    if number <= 1:
        number *= 100
    return f"{round(number)}%"


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return singular if count == 1 else (plural or f"{singular}s")


def _join_detail(parts: list[str]) -> str:
    clean = [part for part in parts if part]
    return f" ({', '.join(clean)})" if clean else ""


def _row_employee_name(row: dict[str, Any]) -> str:
    return (
        _format_value(row.get("employee_name"))
        or _format_value(row.get("full_name"))
        or _format_value(row.get("name"))
        or _format_value(row.get("email"))
        or _format_value(row.get("employee_id"))
        or "Employee"
    )


def _row_task_name(row: dict[str, Any]) -> str:
    return (
        _format_value(row.get("task_name"))
        or _format_value(row.get("name"))
        or _format_value(row.get("title"))
        or _format_value(row.get("task_id"))
        or "Task"
    )


def _row_project_name(row: dict[str, Any]) -> str:
    return (
        _format_value(row.get("project_name"))
        or _format_value(row.get("name"))
        or _format_value(row.get("title"))
        or _format_value(row.get("project_id"))
        or ""
    )


def _format_employee_skill_rows(rows: list[dict[str, Any]]) -> str:
    count = len(rows)
    if count == 0:
        return "I couldn't find any employees with that skill in the current database."

    lines = [f"Yes. {count} {_plural(count, 'employee')} matched that skill request:"]
    for row in rows[:6]:
        name = _row_employee_name(row)
        skill = _format_value(row.get("skill_name")) or "the requested skill"
        level = _format_value(row.get("skill_level"))
        years = _format_value(row.get("years_experience"))
        details = []
        if level and level.lower() != "unknown":
            details.append(level)
        if years and years not in {"0", "0.0"}:
            details.append(f"{years} years")
        lines.append(f"- {name} has {skill} in their skill profile{_join_detail(details)}.")
    if count > 6:
        lines.append(f"There are {count - 6} more matching employees, but these are the most relevant results shown first.")
    return "\n".join(lines)


def _format_task_skill_rows(rows: list[dict[str, Any]]) -> str:
    count = len(rows)
    if count == 0:
        return "I couldn't find any tasks with that required skill in the current database."

    lines = [f"That skill is currently required in {count} {_plural(count, 'task')}:"]
    for row in rows[:8]:
        task = _row_task_name(row)
        project = _row_project_name(row)
        skill = _format_value(row.get("required_skill")) or _format_value(row.get("skill_name"))
        suffix = f" in {project}" if project else ""
        skill_suffix = f" requires {skill}" if skill else ""
        lines.append(f"- {task}{suffix}{skill_suffix}.")
    if count > 8:
        lines.append(f"There are {count - 8} additional matching tasks.")
    return "\n".join(lines)


def _format_assignment_match_rows(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "I couldn't find saved assignment reasoning for that employee and task."

    first = rows[0]
    employee = _row_employee_name(first)
    task = _row_task_name(first)
    score = _format_percent(first.get("semantic_match_score"))
    intro = f"{employee} was assigned to {task}"
    if score:
        intro += f" with a {score} skill match"
    intro += "."

    lines = [intro]
    matched = _format_value(first.get("skills_match"))
    missing = _format_value(first.get("missing_skills"))
    if matched:
        lines.append(f"- Matched skills: {matched}.")
    if missing:
        lines.append(f"- Missing or weaker skills: {missing}.")
    if len(rows) > 1:
        lines.append("There are additional assignment records for this context, but this is the most relevant one.")
    return "\n".join(lines)


def _format_workload_rows(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "I couldn't find workload information in the current database."

    visible_rows = rows[:10]
    lines = [f"Here is the current workload for {len(rows)} {_plural(len(rows), 'employee')}, based on active project assignments:"]
    for row in visible_rows:
        name = _row_employee_name(row)
        estimated_hours = _format_value(row.get("estimated_hours")) or "0"
        task_count = _format_value(row.get("active_tasks")) or _format_value(row.get("assigned_tasks")) or "0"
        projects = _format_value(row.get("active_projects")) or _format_value(row.get("project_name"))
        project_text = f" on {projects}" if projects else ""
        lines.append(f"- {name}: {estimated_hours} estimated hours across {task_count} {_plural(int(float(task_count or 0)), 'task')}{project_text}.")
    if len(rows) > len(visible_rows):
        lines.append(f"There are {len(rows) - len(visible_rows)} more employees beyond this summary.")
    return "\n".join(lines)


def _format_missing_skill_rows(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "I couldn't find saved missing-skill gaps for the current active projects."

    def clean_missing_skills(value: Any) -> str:
        if isinstance(value, list):
            return ", ".join(str(item).strip() for item in value if str(item).strip())
        text = _format_value(value)
        if not text:
            return ""
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return ", ".join(str(item).strip() for item in parsed if str(item).strip())
        except Exception:
            pass
        return text.strip("[]").replace('"', "").replace("'", "").strip()

    lines = [f"I found missing-skill gaps in {len(rows)} active project assignment {_plural(len(rows), 'record')}:"] 
    for row in rows[:8]:
        project = _row_project_name(row)
        task = _row_task_name(row)
        employee = _row_employee_name(row)
        missing = clean_missing_skills(row.get("missing_skills")) or "unspecified skills"
        score = _format_percent(row.get("semantic_match_score"))
        details = [item for item in [project, task, employee] if item]
        score_text = f" Current match: {score}." if score else ""
        lines.append(f"- {missing}{_join_detail(details)}.{score_text}")
    if len(rows) > 8:
        lines.append(f"There are {len(rows) - 8} additional missing-skill records.")
    return "\n".join(lines)


def _format_employee_rows(rows: list[dict[str, Any]]) -> str:
    count = len(rows)
    if count == 0:
        return "I couldn't find matching employees in the current database."
    lines = [f"There {_plural(count, 'is', 'are')} {count} {_plural(count, 'matching employee')}. The most relevant ones are:"]
    for row in rows[:8]:
        name = _row_employee_name(row)
        role = _format_value(row.get("role"))
        email = _format_value(row.get("email"))
        workload = _format_value(row.get("total_hours_per_week"))
        details = []
        if role:
            details.append(role)
        if workload:
            details.append(f"{workload} hours/week")
        if email:
            details.append(email)
        lines.append(f"- {name}{_join_detail(details)}.")
    if count > 8:
        lines.append(f"There are {count - 8} more employees beyond this shortlist.")
    return "\n".join(lines)


def _format_task_rows(rows: list[dict[str, Any]]) -> str:
    count = len(rows)
    if count == 0:
        return "I couldn't find matching tasks in the current database."
    lines = [f"There {_plural(count, 'is', 'are')} {count} relevant {_plural(count, 'task')}:"]
    for row in rows[:8]:
        task = _row_task_name(row)
        project = _row_project_name(row)
        status = _format_value(row.get("status"))
        deadline = _format_value(row.get("deadline"))
        details = []
        if project:
            details.append(project)
        if status:
            details.append(status)
        if deadline:
            details.append(f"deadline {deadline}")
        lines.append(f"- {task}{_join_detail(details)}.")
    if count > 8:
        lines.append(f"There are {count - 8} more tasks, so I only highlighted the first group.")
    return "\n".join(lines)


def _format_project_rows(rows: list[dict[str, Any]]) -> str:
    count = len(rows)
    if count == 0:
        return "I couldn't find matching projects in the current database."
    lines = [f"There {_plural(count, 'is', 'are')} {count} relevant {_plural(count, 'project')}:"]
    for row in rows[:8]:
        project = _row_project_name(row)
        status = _format_value(row.get("status"))
        start_date = _format_value(row.get("start_date"))
        end_date = _format_value(row.get("end_date"))
        deadline = _format_value(row.get("deadline"))
        details = []
        if status:
            details.append(status)
        if start_date or end_date:
            details.append(f"{start_date or 'unscheduled'} to {end_date or 'open'}")
        if deadline:
            details.append(f"deadline {deadline}")
        lines.append(f"- {project or 'Project'}{_join_detail(details)}.")
    if count > 8:
        lines.append(f"There are {count - 8} additional projects not shown here.")
    return "\n".join(lines)


def _format_alert_rows(rows: list[dict[str, Any]]) -> str:
    count = len(rows)
    if count == 0:
        return "I couldn't find matching alerts in the current database."
    lines = [f"There {_plural(count, 'is', 'are')} {count} relevant {_plural(count, 'alert')}:"]
    for row in rows[:8]:
        alert_type = _format_value(row.get("alert_type")) or _format_value(row.get("type")) or "Alert"
        status = _format_value(row.get("status"))
        project = _row_project_name(row)
        task = _row_task_name(row) if row.get("task_name") or row.get("task_id") else ""
        details = [item for item in [project, task, status] if item]
        lines.append(f"- {alert_type}{_join_detail(details)}.")
    if count > 8:
        lines.append(f"There are {count - 8} more alerts beyond this summary.")
    return "\n".join(lines)


def _format_generic_rows(rows: list[dict[str, Any]]) -> str:
    count = len(rows)
    if count == 0:
        return "I couldn't find matching information in the current database."
    lines = [f"There {_plural(count, 'is', 'are')} {count} relevant {_plural(count, 'item')}. The most useful details are:"]
    for row in rows[:5]:
        fields = []
        for key, value in row.items():
            text = _format_value(value)
            if text:
                label = str(key).replace("_", " ")
                fields.append(f"{label}: {text}")
            if len(fields) >= 4:
                break
        if fields:
            lines.append(f"- {'; '.join(fields)}.")
    if count > 5:
        lines.append(f"There are {count - 5} additional records, so I summarized the top results.")
    return "\n".join(lines)


def _format_rows_as_stella(rows: list[dict[str, Any]], query: str = "") -> str:
    lower_query = query.lower()
    if not rows:
        if re.search(r"\b(blocked|overdue)\b", lower_query):
            return "I couldn't find any blocked or overdue tasks in the current database."
        if re.search(r"\b(who|employee|employees|knows?|has|have|experience|developer|developers)\b", lower_query):
            return "I couldn't find any employees matching that skill or capability in the current database."
        if re.search(r"\bmissing\s+skills?\b|\bskills?\s+(?:are\s+)?missing\b", lower_query):
            return "I couldn't find saved missing-skill gaps for the current active projects."
        if re.search(r"\b(tasks?|require|requires|required|requiring|need|needs|needed)\b", lower_query):
            return "I couldn't find any tasks with that requirement in the current database."
        return "I couldn't find matching information in the current database."
    columns = set(rows[0].keys())

    if {"employee_name", "skill_name"}.issubset(columns):
        return _format_employee_skill_rows(rows)
    if "required_skill" in columns:
        return _format_task_skill_rows(rows)
    if "missing_skills" in columns and ("project_name" in columns or "task_name" in columns):
        return _format_missing_skill_rows(rows)
    if {"semantic_match_score", "skills_match", "missing_skills"}.intersection(columns):
        return _format_assignment_match_rows(rows)
    if "estimated_hours" in columns and ("active_tasks" in columns or "assigned_tasks" in columns):
        return _format_workload_rows(rows)
    if "alert_type" in columns or "is_resolved" in columns:
        return _format_alert_rows(rows)
    if "task_name" in columns or ("task_id" in columns and "status" in columns):
        return _format_task_rows(rows)
    if "project_name" in columns and ("project_id" in columns or "project" in lower_query):
        return _format_project_rows(rows)
    if "employee_name" in columns or "employee_id" in columns:
        return _format_employee_rows(rows)
    return _format_generic_rows(rows)


def _format_tool_result(tool_name: str, payload: Any, user_text: str = "") -> str:
    if isinstance(payload, dict):
        if payload.get("scope_limited"):
            return str(
                payload.get("summary")
                or "For employee accounts, Tella can only answer questions about your own assigned tasks, project context, and alerts."
            )

        if tool_name == "search_past_decisions":
            results = payload.get("results") or []
            if not results:
                return "I couldn't find matching past decisions in the current memory store."
            lines = ["The most relevant past decisions are:"]
            for item in results[:5]:
                lines.append(f"- {item.get('text', '')}")
            return "\n".join(lines)

        if tool_name in {"mcp_query", "pm.ask"}:
            if payload.get("validation_error"):
                return (
                    "I could not safely validate that database query against the current Constella records. "
                    "Please ask the question a little more specifically, for example by naming the employee, project, task, or skill."
                )
            rows = payload.get("rows") or []
            if isinstance(rows, list):
                return _format_rows_as_stella([row for row in rows if isinstance(row, dict)], payload.get("query") or user_text)
            return "I couldn't find matching information in the current database."

        if tool_name == "create_task":
            task = payload.get("task") or {}
            task_name = _format_value(task.get("name")) or _format_value(task.get("task_name")) or "the new task"
            task_id = _format_value(task.get("task_id"))
            suffix = f" Its task ID is {task_id}." if task_id else ""
            return f"I created {task_name}.{suffix}"

        if "summary" in payload:
            return str(payload["summary"])
        rows = payload.get("rows") if isinstance(payload.get("rows"), list) else []
        if rows:
            return _format_rows_as_stella([row for row in rows if isinstance(row, dict)], user_text)
        return "I handled the request, but there was no additional detail to summarize."

    if isinstance(payload, list):
        rows = [row for row in payload if isinstance(row, dict)]
        if rows:
            return _format_rows_as_stella(rows, user_text)
        return "I handled the request, but there was no additional detail to summarize."

    return str(payload)


def _build_supervisor_node(runtime: RuntimeContext):
    async def supervisor_node(state: GraphState) -> dict[str, Any]:
        user_text = _last_user_text(state["messages"])
        text_lower = user_text.lower().strip()
        last_employee_name = (state.get("last_employee_name") or "").strip()
        pagination_topic = str(state.get("pagination_topic") or "")

        # =====================================================================
        # 1. Handle Conversational Pleasantries & Small Talk
        # =====================================================================
        if re.search(r"^(thanks|thank you|thx|thank u|shokran|appreciate it)", text_lower):
            reply = "You're very welcome! Let me know if you need help with anything else."
            return {
                "next_action": "respond",
                "selected_tool": None,
                "tool_args": {},
                "final_response": reply,
                "messages": state["messages"] + [AIMessage(content=reply)],
            }
            
        if re.search(r"^(bye|goodbye|see ya|cya|quit|exit)", text_lower):
            reply = "Goodbye! Have a great day!"
            return {
                "next_action": "respond",
                "selected_tool": None,
                "tool_args": {},
                "final_response": reply,
                "messages": state["messages"] + [AIMessage(content=reply)],
            }
            
        if re.search(r"^(hi|hello|hey|greetings)", text_lower):
            reply = "Hello! How can I help you manage your tasks and projects today?"
            return {
                "next_action": "respond",
                "selected_tool": None,
                "tool_args": {},
                "final_response": reply,
                "messages": state["messages"] + [AIMessage(content=reply)],
            }

        # Catch short agreements like "yes", "yes i do", "sure"
        if re.fullmatch(r"(yes|yeah|yep|sure|i do|yes i do|please)", text_lower):
            reply = "Great! What do you need help with?"
            return {
                "next_action": "respond",
                "selected_tool": None,
                "tool_args": {},
                "final_response": reply,
                "messages": state["messages"] + [AIMessage(content=reply)],
            }

        # Catch short disagreements like "no", "nope", "nothing"
        if re.fullmatch(r"(no|nope|not right now|nothing|no thanks)", text_lower):
            reply = "Alright! I'll be here if you need anything."
            return {
                "next_action": "respond",
                "selected_tool": None,
                "tool_args": {},
                "final_response": reply,
                "messages": state["messages"] + [AIMessage(content=reply)],
            }
            
        # Catch acknowledgments like "ok", "okay", "got it"
        if re.fullmatch(r"(ok|okay|got it|understood|makes sense)", text_lower):
            reply = "Sounds good! Let me know if you need anything else."
            return {
                "next_action": "respond",
                "selected_tool": None,
                "tool_args": {},
                "final_response": reply,
                "messages": state["messages"] + [AIMessage(content=reply)],
            }

        # =====================================================================
        # 2. Tool Routing
        # =====================================================================
        create_args = _parse_create_task(user_text)
        if create_args is not None:
            if "error" in create_args:
                reply = str(create_args["error"])
                return {
                    "next_action": "respond",
                    "selected_tool": None,
                    "tool_args": {},
                    "final_response": reply,
                    "messages": state["messages"] + [AIMessage(content=reply)],
                }
            return {
                "next_action": "tool_executor",
                "selected_tool": "create_task",
                "tool_args": create_args,
                "final_response": "",
            }

        if (
            _prefer_query_agent(user_text)
            or _requires_live_data(user_text)
            or _is_complex_query(user_text)
            or (pagination_topic and _is_pagination_followup(user_text))
        ):
            return {
                "next_action": "query_agent",
                "selected_tool": None,
                "tool_args": {},
                "final_response": "",
            }

        if re.search(r"\b(past decision|previous decision|what did we decide|historical decision)\b", user_text, re.IGNORECASE):
            return {
                "next_action": "tool_executor",
                "selected_tool": "search_past_decisions",
                "tool_args": {"query": user_text, "k": 5},
                "final_response": "",
            }

        # Default to live PM question tool. This keeps factual answers grounded in DB.
        pm_question = user_text
        if last_employee_name and re.search(
            r"^\s*(show it|show details|tell me more|more details|show me)\s*$",
            user_text,
            flags=re.IGNORECASE,
        ):
            pm_question = f"who is {last_employee_name}"
            
        return {
            "next_action": "tool_executor",
            "selected_tool": "pm.ask",
            "tool_args": {
                "question": pm_question,
                "max_rows": 20,
                "context": state.get("summary", ""),
                "last_mentioned_employee_name": last_employee_name or None,
            },
            "final_response": "",
        }

    return supervisor_node


def _build_query_agent_node(runtime: RuntimeContext):
    async def query_agent_node(state: GraphState) -> dict[str, Any]:
        user_text = _last_user_text(state["messages"])
        schema_text = await _read_schema_resource(runtime)
        spec = await _generate_query_spec(runtime, user_text, state.get("summary", ""), schema_text, state)
        query_json = json.dumps(spec, ensure_ascii=False)
        return {
            "query_buffer": query_json,
            "selected_tool": "mcp_query",
            "tool_args": {"query": spec["sql"], "max_rows": 100, "user_text": user_text},
            "next_action": "tool_executor",
            "pagination_topic": str(spec.get("pagination_topic", state.get("pagination_topic", ""))),
            "pagination_offset": int(spec.get("pagination_offset", state.get("pagination_offset", 0))),
            "pagination_limit": int(spec.get("pagination_limit", state.get("pagination_limit", 10))),
        }

    return query_agent_node


def _build_tool_executor_node(runtime: RuntimeContext):
    async def tool_executor_node(state: GraphState) -> dict[str, Any]:
        tool_name = state.get("selected_tool")
        tool_args = dict(state.get("tool_args") or {})
        if not tool_name:
            reply = "No tool selected."
            return {
                "final_response": reply,
                "messages": state["messages"] + [AIMessage(content=reply)],
            }

        tool = runtime.tools.get(tool_name)
        if tool is None:
            reply = f"Tool '{tool_name}' is not available from MCP server."
            return {
                "final_response": reply,
                "messages": state["messages"] + [AIMessage(content=reply)],
            }

        payload = await tool.ainvoke(tool_args)
        user_text = _last_user_text(state["messages"])
        response = _format_tool_result(tool_name, payload, user_text)
        debug_query = ""
        if tool_name == "mcp_query":
            debug_query = str(tool_args.get("query") or "")
        elif tool_name == "pm.ask" and isinstance(payload, dict):
            debug_query = str(payload.get("sql") or "")

        context_docs = list(state.get("context_docs") or [])
        last_employee_name = state.get("last_employee_name", "")
        if tool_name == "search_past_decisions" and isinstance(payload, dict):
            for row in payload.get("results") or []:
                text = str(row.get("text") or "").strip()
                if text:
                    context_docs.append(text)
            context_docs = context_docs[-20:]
        elif isinstance(payload, dict):
            rows = payload.get("rows") or []
            if isinstance(rows, list):
                names = []
                for row in rows:
                    if isinstance(row, dict):
                        name = row.get("employee_name")
                        if isinstance(name, str) and name.strip():
                            names.append(name.strip())
                unique_names = sorted(set(names))
                if len(unique_names) == 1:
                    last_employee_name = unique_names[0]

        return {
            "final_response": response,
            "debug_query": debug_query,
            "context_docs": context_docs,
            "last_employee_name": last_employee_name,
            "messages": state["messages"] + [AIMessage(content=response)],
        }

    return tool_executor_node


def _build_summarizer_node(runtime: RuntimeContext):
    async def summarizer_node(state: GraphState) -> dict[str, Any]:
        messages = list(state["messages"])
        if len(messages) <= 10:
            return {}

        history = messages[:-4]
        history_text = "\n".join(
            f"{msg.__class__.__name__}: {msg.content}" for msg in history if isinstance(msg.content, str)
        )
        prior_summary = state.get("summary", "")

        if runtime.llm is not None:
            prompt = (
                "Summarize this chat history for future turns in <= 120 words. "
                "Keep key facts, decisions, entities, and unresolved asks.\n"
                f"Existing summary: {prior_summary or 'none'}\n"
                f"History:\n{history_text}"
            )
            try:
                response = await runtime.llm.ainvoke(prompt)
                summary = str(response.content).strip()
            except Exception:
                summary = (prior_summary + " " + history_text)[:1000]
        else:
            summary = (prior_summary + " " + history_text)[:1000]

        return {
            "summary": summary.strip(),
            "messages": messages[-4:],
        }

    return summarizer_node


def _route_after_supervisor(state: GraphState) -> str:
    action = state.get("next_action", "tool_executor")
    if action in {"query_agent", "tool_executor", "respond"}:
        return action
    return "tool_executor"


def _init_llm() -> Any | None:
    if ChatGroq is None:
        return None
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        return None
    model = os.getenv("PM_CHAT_MODEL", "llama-3.3-70b-versatile")
    return ChatGroq(model=model, api_key=api_key, temperature=0)


def build_chat_graph(runtime: RuntimeContext):
    graph = StateGraph(GraphState)

    graph.add_node("supervisor", _build_supervisor_node(runtime))
    graph.add_node("query_agent", _build_query_agent_node(runtime))
    graph.add_node("tool_executor", _build_tool_executor_node(runtime))
    graph.add_node("summarizer", _build_summarizer_node(runtime))

    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        _route_after_supervisor,
        {
            "query_agent": "query_agent",
            "tool_executor": "tool_executor",
            "respond": "summarizer",
        },
    )
    graph.add_edge("query_agent", "tool_executor")
    graph.add_edge("tool_executor", "summarizer")
    graph.add_edge("summarizer", END)

    return graph.compile()

def initial_graph_state() -> GraphState:
    return {
        "messages": [],
        "summary": "",
        "query_buffer": "",
        "context_docs": [],
        "last_employee_name": "",
        "next_action": "",
        "selected_tool": None,
        "tool_args": {},
        "final_response": "",
        "debug_query": "",
        "pagination_topic": "",
        "pagination_offset": 0,
        "pagination_limit": 10,
    }


async def run_chat_message(
    runtime: RuntimeContext,
    state: GraphState,
    message: str,
) -> GraphState:
    chat_graph = build_chat_graph(runtime)
    next_state: GraphState = {
        **state,
        "messages": list(state.get("messages") or []) + [HumanMessage(content=message)],
    }
    return await chat_graph.ainvoke(next_state)


async def run_chat_response(
    runtime: RuntimeContext,
    state: GraphState,
    message: str,
) -> str:
    next_state = await run_chat_message(runtime, state, message)
    state.clear()
    state.update(next_state)
    return str(next_state.get("final_response") or "").strip()
