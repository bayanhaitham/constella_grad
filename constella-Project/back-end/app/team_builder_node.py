"""Load-balanced Team Builder node for LangGraph workflows."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from statistics import median

import numpy as np

from .common_imports import (
    Any,
    BaseModel,
    Dict,
    Field,
    List,
    RootModel,
    TypedDict,
    json,
)
from .db import get_connection, release_connection
from .project_analyzer_node import ProjectAnalysisOutput
from app.permissions import get_role_name_select_expression, is_project_manager_role
from app.project_work_style.storage import load_work_style_reports
from app.task_utils import calculate_employee_workload
from app.task_utils import get_table_columns as _get_table_columns


class EmployeeSkill(BaseModel):
    """Employee context used by the assignment engine."""

    employee_id: str | None = None
    name: str | None = None
    email: str | None = None
    role: str | None = None
    filename: str
    summary: Dict[str, List[Any]]
    required_daily_hours: float = 0.0
    busy_status: str | None = None
    work_style: Dict[str, Any] = Field(default_factory=dict)


class AllEmployeeSkills(RootModel[List[EmployeeSkill]]):
    pass


class EmployeeAssignment(BaseModel):
    task_name: str
    start_day: int
    end_day: int
    skills_match: List[str]
    missing_skills: List[str]
    semantic_match_score: float = 0.0


class TeamMember(BaseModel):
    employee_id: str | None = None
    employee_email: str | None = None
    employee_filename: str
    required_daily_hours: float = 0.0
    busy_status: str = "Available"
    work_style_type: str | None = None
    work_style_name: str | None = None
    work_style_scores: Dict[str, Any] = Field(default_factory=dict)
    assignments: List[EmployeeAssignment]


class TeamBuilderOutput(BaseModel):
    team: List[TeamMember]
    unassigned_tasks: List[str]
    rationale: str


class TeamBuilderState(TypedDict, total=False):
    num_employees: int
    project_analysis: Dict[str, Any]
    employee_skills: List[Dict[str, Any]]
    team: Dict[str, Any]


from app.skill_matching import initialize_db


_EMBEDDING_FUNCTION = None
_EMBEDDING_INITIALIZED = False

LEVEL_RANK = {
    "unknown": 0,
    "junior": 1,
    "beginner": 1,
    "mid": 2,
    "mid-level": 2,
    "intermediate": 2,
    "senior": 3,
    "advanced": 3,
    "expert": 4,
}
LEVEL_MIN_YEARS = {"junior": 0.0, "mid-level": 2.0, "senior": 5.0, "expert": 8.0}

BASE_WEIGHT = 0.40
PROFICIENCY_WEIGHT = 0.30
WORKLOAD_WEIGHT = 0.20
WORK_STYLE_WEIGHT = 0.10

SKILL_SIMILARITY_THRESHOLD = 0.5
MIN_REQUIRED_SKILL_SCORE = 0.2
MIN_FINAL_SCORE = 0.35
OVERLOAD_DAILY_HOURS = 7.5


def get_embedding_function():
    """Lazy-load and cache the embedding model once per process."""
    global _EMBEDDING_FUNCTION, _EMBEDDING_INITIALIZED
    if _EMBEDDING_INITIALIZED:
        return _EMBEDDING_FUNCTION
    _EMBEDDING_INITIALIZED = True
    try:
        _, _EMBEDDING_FUNCTION = initialize_db(model_name="all-mpnet-base-v2")
        print("Initialized embedding function.")
    except Exception as exc:
        _EMBEDDING_FUNCTION = None
        print(f"Embedding unavailable, using deterministic skill matching fallback: {exc}")
    return _EMBEDDING_FUNCTION


def _get_employee_skill_employee_column(employee_skill_columns: set[str]) -> str:
    for column in ("employee_id", "emp_id", "id"):
        if column in employee_skill_columns:
            return column
    raise RuntimeError("Employee skill table has no supported employee id column.")


def _normalize_level(value: Any) -> str:
    text = str(value or "Unknown").strip().lower().replace("_", "-")
    if text in {"mid", "middle", "intermediate"}:
        return "mid-level"
    if text in {"advanced"}:
        return "senior"
    return text or "unknown"


def _level_rank(value: Any) -> int:
    return LEVEL_RANK.get(_normalize_level(value), 0)


def _to_float(value: Any, fallback: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return fallback


def _to_int(value: Any, fallback: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return fallback


def _clean_skill_name(value: Any) -> str:
    return (
        str(value or "")
        .strip()
        .lower()
        .replace("_", " ")
        .replace("-", " ")
        .replace(".", " ")
    )


def _tokenize(value: str) -> set[str]:
    return {token for token in _clean_skill_name(value).split() if token}


def _skill_similarity(left: str, right: str) -> float:
    left_text = _clean_skill_name(left)
    right_text = _clean_skill_name(right)
    if not left_text or not right_text:
        return 0.0
    if left_text == right_text:
        return 1.0
    if left_text in right_text or right_text in left_text:
        return 0.78
    left_tokens = _tokenize(left_text)
    right_tokens = _tokenize(right_text)
    if not left_tokens or not right_tokens:
        return 0.0
    overlap = len(left_tokens & right_tokens)
    union = len(left_tokens | right_tokens)
    return overlap / union if union else 0.0


def _normalize_employee_skill(value: Any) -> Dict[str, Any] | None:
    if isinstance(value, str):
        name = _clean_skill_name(value)
        return {"name": name, "years_experience": 0.0, "level": "Unknown"} if name else None
    if isinstance(value, BaseModel):
        value = value.model_dump()
    if not isinstance(value, dict):
        return None
    name = _clean_skill_name(value.get("name") or value.get("skill_name"))
    if not name:
        return None
    return {
        "name": name,
        "years_experience": max(0.0, _to_float(value.get("years_experience"), 0.0)),
        "level": str(value.get("level") or value.get("skill_level") or "Unknown"),
    }


def _meets_required_level(employee_skill: Dict[str, Any], required_level: str) -> bool:
    required = _normalize_level(required_level or "Junior")
    years = max(0.0, _to_float(employee_skill.get("years_experience"), 0.0))
    return (
        _level_rank(employee_skill.get("level")) >= LEVEL_RANK.get(required, 1)
        or years >= LEVEL_MIN_YEARS.get(required, 0.0)
    )


def _is_senior_or_expert(employee: Dict[str, Any]) -> bool:
    return any(
        _level_rank(skill.get("level")) >= LEVEL_RANK["senior"]
        or _to_float(skill.get("years_experience"), 0.0) >= 5
        for skill in employee.get("skill_details") or []
    )


def _working_duration_days(task: Any) -> int:
    return max(1, _to_int(getattr(task, "duration_days", 1), 1))


def _estimated_hours(task: Any) -> float:
    hours = _to_float(getattr(task, "estimated_hours", 0), 0.0)
    if hours > 0:
        return hours
    return float(_working_duration_days(task) * 8)


def _required_skills_for_task(task: Any) -> List[Dict[str, str]]:
    required = []
    for raw_skill in getattr(task, "skills", None) or []:
        if isinstance(raw_skill, str):
            name = _clean_skill_name(raw_skill)
            level = "Junior"
        else:
            name = _clean_skill_name(getattr(raw_skill, "name", ""))
            level = str(getattr(raw_skill, "required_level", "Junior") or "Junior")
        if name:
            required.append({"name": name, "required_level": level})
    return required


def _task_collaboration_demand(task: Any, required_skills: List[Dict[str, str]]) -> float:
    text = " ".join(
        [
            str(getattr(task, "name", "") or ""),
            str(getattr(task, "description", "") or ""),
            " ".join(skill["name"] for skill in required_skills),
        ]
    ).lower()
    collaborative_terms = (
        "stakeholder",
        "review",
        "integration",
        "coordinate",
        "alignment",
        "api",
        "handoff",
        "presentation",
        "client",
        "meeting",
    )
    score = 0.25
    if len(required_skills) >= 2:
        score += 0.25
    if getattr(task, "depends_on", None):
        score += 0.2
    if any(term in text for term in collaborative_terms):
        score += 0.3
    return min(1.0, score)


def _work_style_fit(work_style: Dict[str, Any], task: Any, required_skills: List[Dict[str, str]]) -> float:
    type_code = str(work_style.get("project_work_style_type") or "").upper()
    scores = work_style.get("scores") if isinstance(work_style, dict) else {}
    collaboration_demand = _task_collaboration_demand(task, required_skills)
    fit = 0.5

    if collaboration_demand >= 0.55:
        if "C" in type_code:
            fit += 0.22
        if "L" in type_code:
            fit += 0.18
        try:
            fit += min(0.1, float(scores.get("collaboration", 0)) / 1000)
        except Exception:
            pass
    else:
        if "I" in type_code:
            fit += 0.12
        if "D" in type_code:
            fit += 0.08

    return max(0.0, min(1.0, fit))


def _workload_score(projected_daily_hours: float, status: str) -> float:
    if str(status or "").lower() == "overloaded" or projected_daily_hours > OVERLOAD_DAILY_HOURS:
        return 0.0
    if projected_daily_hours < 4:
        return 1.0
    if projected_daily_hours < 6:
        return 0.82
    if projected_daily_hours <= OVERLOAD_DAILY_HOURS:
        return 0.55
    return 0.0


def _task_daily_hours(task: Any) -> float:
    return _estimated_hours(task) / _working_duration_days(task)


def compute_task_starts(tasks: List[Any]) -> Dict[str, int]:
    task_map: Dict[str, Any] = {task.name: task for task in tasks if getattr(task, "name", None)}
    cache: Dict[str, int] = {}
    visiting = set()

    def baseline(task: Any) -> int:
        return max(0, _to_int(getattr(task, "start_days_from_kickoff", 0), 0))

    def calculate(task: Any) -> int:
        task_name = task.name
        if task_name in cache:
            return cache[task_name]
        if task_name in visiting:
            return baseline(task)
        visiting.add(task_name)
        start = baseline(task)
        for dependency_name in getattr(task, "depends_on", None) or []:
            dependency = task_map.get(dependency_name)
            if dependency:
                start = max(start, calculate(dependency) + _working_duration_days(dependency))
        visiting.remove(task_name)
        cache[task_name] = start
        return start

    for task in tasks:
        if getattr(task, "name", None):
            calculate(task)
    return cache


def _is_employee_available_for_schedule(
    schedule: List[tuple[int, int]], task_start: int, task_duration: int
) -> bool:
    task_end = task_start + task_duration
    for busy_start, busy_end in schedule:
        if task_start < busy_end and task_end > busy_start:
            return False
    return True


def _fallback_similarity_lookup(task_skills: List[str], employee_skills: List[str]) -> Dict[tuple[str, str], float]:
    return {
        (task_skill, employee_skill): _skill_similarity(task_skill, employee_skill)
        for task_skill in task_skills
        for employee_skill in employee_skills
    }


def _build_similarity_lookup(
    task_skills: List[str],
    employee_skills: List[str],
    embedding_function=None,
) -> Dict[tuple[str, str], float]:
    if not task_skills or not employee_skills:
        return {}
    if embedding_function is None:
        return _fallback_similarity_lookup(task_skills, employee_skills)

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            task_future = executor.submit(embedding_function, task_skills)
            employee_future = executor.submit(embedding_function, employee_skills)
            task_embeddings = np.array(task_future.result(), dtype=float)
            employee_embeddings = np.array(employee_future.result(), dtype=float)

        task_norms = np.linalg.norm(task_embeddings, axis=1, keepdims=True)
        employee_norms = np.linalg.norm(employee_embeddings, axis=1, keepdims=True)
        task_embeddings = np.divide(task_embeddings, task_norms, where=task_norms != 0)
        employee_embeddings = np.divide(
            employee_embeddings, employee_norms, where=employee_norms != 0
        )
        matrix = np.clip(np.dot(task_embeddings, employee_embeddings.T), -1.0, 1.0)
        return {
            (task_skill, employee_skill): float(matrix[row_index, col_index])
            for row_index, task_skill in enumerate(task_skills)
            for col_index, employee_skill in enumerate(employee_skills)
        }
    except Exception as exc:
        print(f"Embedding precompute failed, using deterministic fallback: {exc}")
        return _fallback_similarity_lookup(task_skills, employee_skills)


def load_employee_skills_from_db() -> List[EmployeeSkill]:
    """Load employees, context-aware skills, workload, and work-style profiles."""
    conn = get_connection()
    if conn is None:
        raise RuntimeError("Database connection not available.")

    cur = conn.cursor()
    try:
        employee_columns = _get_table_columns(cur, "employee")
        role_columns = _get_table_columns(cur, "role")
        role_join = ""
        if "role_id" in employee_columns and "role_id" in role_columns:
            role_join = "LEFT JOIN role r ON r.role_id = e.role_id"
        role_expression = get_role_name_select_expression(cur)
        employee_skill_employee_col = _get_employee_skill_employee_column(
            _get_table_columns(cur, "employee_skill")
        )
        cur.execute(
            f"""
            SELECT e.employee_id, e.full_name, e.email, {role_expression} AS role_name,
                   s.skill_name, es.years_experience, es.skill_level
            FROM employee e
            {role_join}
            LEFT JOIN employee_skill es ON e.employee_id::text = es.{employee_skill_employee_col}::text
            LEFT JOIN skill s ON es.skill_id = s.skill_id
            ORDER BY e.full_name, e.email
            """
        )
        rows = cur.fetchall()

        employees: Dict[str, Dict[str, Any]] = {}
        for emp_id, name, email, role_name, skill_name, years_experience, skill_level in rows:
            if is_project_manager_role(role_name):
                continue
            key = str(emp_id)
            display_name = (name or email or "Employee").strip() or "Employee"
            entry = employees.setdefault(
                key,
                {
                    "employee_id": key,
                    "name": display_name,
                    "email": email,
                    "role": role_name or "",
                    "filename": display_name,
                    "summary": {"skills": []},
                    "required_daily_hours": 0.0,
                    "busy_status": "Available",
                    "work_style": {},
                },
            )
            if skill_name:
                entry["summary"]["skills"].append(
                    {
                        "name": skill_name,
                        "years_experience": float(years_experience or 0),
                        "level": skill_level or "Unknown",
                    }
                )

        work_style_by_employee = load_work_style_reports(cur, list(employees))
        for employee_id, entry in employees.items():
            entry["work_style"] = work_style_by_employee.get(employee_id, {})
            workload = calculate_employee_workload(cur, employee_id)
            entry["required_daily_hours"] = float(workload["required_daily_hours"])
            entry["busy_status"] = workload["busy_status"]

        return [EmployeeSkill(**payload) for payload in employees.values()]
    finally:
        cur.close()
        release_connection(conn)


def _prepare_employees(employee_skills_data: List[EmployeeSkill]) -> Dict[str, Dict[str, Any]]:
    employees: Dict[str, Dict[str, Any]] = {}
    for index, employee in enumerate(employee_skills_data):
        if is_project_manager_role(employee.role):
            continue
        employee_id = employee.employee_id or f"emp-{index}"
        display_name = (employee.name or employee.filename or "Employee").strip() or "Employee"
        skills_by_name: Dict[str, Dict[str, Any]] = {}
        for category in employee.summary.values():
            for raw_skill in category or []:
                skill = _normalize_employee_skill(raw_skill)
                if not skill:
                    continue
                existing = skills_by_name.get(skill["name"])
                if existing is None or (
                    skill["years_experience"],
                    _level_rank(skill["level"]),
                ) > (
                    existing["years_experience"],
                    _level_rank(existing["level"]),
                ):
                    skills_by_name[skill["name"]] = skill

        required_daily_hours = max(0.0, float(employee.required_daily_hours or 0))
        calculated_status = (
            "Overloaded"
            if required_daily_hours > OVERLOAD_DAILY_HOURS
            else ("Busy" if required_daily_hours >= 4 else "Available")
        )
        status = "Overloaded" if required_daily_hours > OVERLOAD_DAILY_HOURS else (
            employee.busy_status or calculated_status
        )
        employees[employee_id] = {
            "display_name": display_name,
            "email": employee.email,
            "role": employee.role or "",
            "skill_details": list(skills_by_name.values()),
            "skills": list(skills_by_name),
            "schedule": [],
            "assignments": [],
            "required_daily_hours": required_daily_hours,
            "projected_daily_hours": required_daily_hours,
            "busy_status": status,
            "work_style": employee.work_style or {},
        }
    return employees


def _prepare_task_metadata(tasks: List[Any], starts: Dict[str, int]) -> List[Dict[str, Any]]:
    metadata = []
    for task in tasks:
        required_skills = _required_skills_for_task(task)
        max_required_rank = max(
            [LEVEL_RANK.get(_normalize_level(skill["required_level"]), 1) for skill in required_skills]
            or [1]
        )
        estimated_hours = _estimated_hours(task)
        duration = _working_duration_days(task)
        difficulty = (
            estimated_hours
            + (len(required_skills) * 2.0)
            + (max_required_rank * 3.0)
            + (2.0 if getattr(task, "depends_on", None) else 0.0)
        )
        metadata.append(
            {
                "task": task,
                "name": task.name,
                "required_skills": required_skills,
                "skill_names": [skill["name"] for skill in required_skills],
                "start": starts.get(task.name, _to_int(getattr(task, "start_days_from_kickoff", 0), 0)),
                "duration": duration,
                "end": starts.get(task.name, 0) + duration,
                "estimated_hours": estimated_hours,
                "daily_hours": estimated_hours / duration,
                "max_required_rank": max_required_rank,
                "difficulty": difficulty,
            }
        )
    return metadata


def _best_skill_matches(
    required_skills: List[Dict[str, str]],
    employee: Dict[str, Any],
    similarity_lookup: Dict[tuple[str, str], float],
) -> tuple[float, float, List[str], List[str], bool]:
    if not required_skills:
        return 1.0, 0.7, [], [], False

    best_similarities = []
    proficiency_scores = []
    matched = []
    missing = []
    has_senior_match = False

    for required in required_skills:
        best_skill = None
        best_similarity = 0.0
        for employee_skill in employee["skill_details"]:
            similarity = similarity_lookup.get(
                (required["name"], employee_skill["name"]),
                _skill_similarity(required["name"], employee_skill["name"]),
            )
            if similarity > best_similarity:
                best_similarity = similarity
                best_skill = employee_skill

        best_similarities.append(max(0.0, min(1.0, best_similarity)))
        if not best_skill or best_similarity < SKILL_SIMILARITY_THRESHOLD:
            missing.append(required["name"])
            proficiency_scores.append(0.0)
            continue

        matched.append(required["name"])
        if _meets_required_level(best_skill, required["required_level"]):
            proficiency_scores.append(1.0)
            if _level_rank(best_skill.get("level")) >= LEVEL_RANK["senior"] or _to_float(
                best_skill.get("years_experience"), 0.0
            ) >= 5:
                has_senior_match = True
        else:
            required_rank = LEVEL_RANK.get(_normalize_level(required["required_level"]), 1)
            employee_rank = _level_rank(best_skill.get("level"))
            gap = max(1, required_rank - employee_rank)
            proficiency_scores.append(max(0.1, 0.45 - (gap * 0.12)))

    return (
        sum(best_similarities) / len(best_similarities),
        sum(proficiency_scores) / len(proficiency_scores),
        sorted(set(matched)),
        sorted(set(missing)),
        has_senior_match,
    )


def _score_employee_for_task(
    employee_id: str,
    employee: Dict[str, Any],
    task_meta: Dict[str, Any],
    similarity_lookup: Dict[tuple[str, str], float],
) -> Dict[str, Any] | None:
    if str(employee.get("busy_status") or "").lower() == "overloaded":
        return None

    projected_daily_hours = float(employee["projected_daily_hours"]) + float(task_meta["daily_hours"])
    workload_score = _workload_score(projected_daily_hours, employee.get("busy_status", "Available"))
    if workload_score <= 0:
        return None

    base_score, proficiency_score, matched, missing, has_senior_match = _best_skill_matches(
        task_meta["required_skills"],
        employee,
        similarity_lookup,
    )
    if task_meta["required_skills"] and base_score < MIN_REQUIRED_SKILL_SCORE:
        return None

    work_style_score = _work_style_fit(employee.get("work_style") or {}, task_meta["task"], task_meta["required_skills"])
    final_score = (
        (BASE_WEIGHT * base_score)
        + (PROFICIENCY_WEIGHT * proficiency_score)
        + (WORKLOAD_WEIGHT * workload_score)
        + (WORK_STYLE_WEIGHT * work_style_score)
    )
    if task_meta["required_skills"] and final_score < MIN_FINAL_SCORE:
        return None

    coverage_score = (
        len(matched) / len(task_meta["required_skills"])
        if task_meta["required_skills"]
        else 1.0
    )
    visible_match_score = min(base_score, coverage_score)
    return {
        "employee_id": employee_id,
        "final_score": final_score,
        "base_score": base_score,
        "proficiency_score": proficiency_score,
        "workload_score": workload_score,
        "work_style_score": work_style_score,
        "projected_daily_hours": projected_daily_hours,
        "matched": matched,
        "missing": missing,
        "visible_match_score": visible_match_score,
        "has_senior_match": has_senior_match or _is_senior_or_expert(employee),
        "assignment_count": len(employee["assignments"]),
    }


def _assign_task(
    employee: Dict[str, Any],
    task_meta: Dict[str, Any],
    candidate: Dict[str, Any],
) -> EmployeeAssignment:
    assignment = EmployeeAssignment(
        task_name=task_meta["name"],
        start_day=task_meta["start"],
        end_day=task_meta["end"],
        skills_match=candidate["matched"],
        missing_skills=candidate["missing"],
        semantic_match_score=max(0.0, min(1.0, candidate["visible_match_score"])),
    )
    employee["assignments"].append(assignment)
    employee["schedule"].append((task_meta["start"], task_meta["end"]))
    employee["projected_daily_hours"] = candidate["projected_daily_hours"]
    return assignment


def _candidate_sort_key(
    candidate: Dict[str, Any],
    current_team_members: set[str],
    num_employees: int,
    prefer_specialist: bool,
    prefer_non_senior: bool,
) -> tuple:
    has_open_slots = len(current_team_members) < num_employees
    is_new_member = candidate["employee_id"] not in current_team_members
    return (
        0 if prefer_specialist and candidate["has_senior_match"] else 1,
        0 if prefer_non_senior and not candidate["has_senior_match"] else 1,
        0 if has_open_slots and is_new_member else 1,
        candidate["assignment_count"],
        candidate["projected_daily_hours"],
        -candidate["final_score"],
        candidate["employee_id"],
    )


def _eligible_candidates(
    employees: Dict[str, Dict[str, Any]],
    task_meta: Dict[str, Any],
    similarity_lookup: Dict[tuple[str, str], float],
    current_team_members: set[str],
    num_employees: int,
) -> List[Dict[str, Any]]:
    candidates = []
    for employee_id, employee in employees.items():
        if (
            employee_id not in current_team_members
            and len(current_team_members) >= num_employees
        ):
            continue
        if not _is_employee_available_for_schedule(
            employee["schedule"], task_meta["start"], task_meta["duration"]
        ):
            continue
        score = _score_employee_for_task(employee_id, employee, task_meta, similarity_lookup)
        if score:
            candidates.append(score)
    return candidates


def team_builder_node(state: TeamBuilderState) -> Dict[str, Any]:
    """Build a team using specialist matching followed by load balancing."""
    print("--- NODE: TEAM BUILDER ---")

    num_employees = max(1, _to_int(state.get("num_employees", 3), 3))
    embedding_function = get_embedding_function()

    try:
        project_payload = state.get("project_analysis")
        if not project_payload:
            raise ValueError("No project_analysis provided in state.")
        project_analysis = (
            project_payload
            if isinstance(project_payload, ProjectAnalysisOutput)
            else ProjectAnalysisOutput(**project_payload)
        )
        project_tasks = list(project_analysis.tasks or [])
        if not project_tasks:
            raise ValueError("Project analysis has no tasks.")
        print("Loaded and validated project analysis")
    except (json.JSONDecodeError, Exception) as exc:
        print(f"Error loading or validating project analysis: {exc}")
        return {
            "team": {
                "team": [],
                "unassigned_tasks": [],
                "rationale": f"Failed to load project analysis: {exc}",
            }
        }

    try:
        if state.get("employee_skills"):
            employee_skills_data = AllEmployeeSkills.model_validate(state["employee_skills"]).root
        else:
            employee_skills_data = load_employee_skills_from_db()
        print("Loaded and validated employee skills")
    except Exception as exc:
        print(f"Error loading or validating employee skills: {exc}")
        return {
            "team": {
                "team": [],
                "unassigned_tasks": [task.name for task in project_tasks],
                "rationale": f"Failed to load employee skills: {exc}",
            }
        }

    employees = _prepare_employees(employee_skills_data)
    if not employees:
        return {
            "team": {
                "team": [],
                "unassigned_tasks": [task.name for task in project_tasks],
                "rationale": "No eligible non-manager employees are available for assignment.",
            }
        }

    task_start_map = compute_task_starts(project_tasks)
    task_metadata = _prepare_task_metadata(project_tasks, task_start_map)

    unique_task_skills = sorted({skill for task in task_metadata for skill in task["skill_names"]})
    unique_employee_skills = sorted({skill for employee in employees.values() for skill in employee["skills"]})
    similarity_lookup = _build_similarity_lookup(
        unique_task_skills,
        unique_employee_skills,
        embedding_function=embedding_function,
    )

    median_hours = median([task["estimated_hours"] for task in task_metadata])
    sorted_by_difficulty = sorted(
        task_metadata,
        key=lambda item: (-item["difficulty"], -item["estimated_hours"], item["name"]),
    )
    specialist_count = max(
        1,
        min(
            len(sorted_by_difficulty),
            len([item for item in sorted_by_difficulty if item["estimated_hours"] >= median_hours]),
            num_employees,
        ),
    )
    specialist_tasks = {
        item["name"]
        for item in sorted_by_difficulty
        if item["max_required_rank"] >= LEVEL_RANK["senior"] or item["estimated_hours"] >= median_hours
    }
    specialist_tasks.update(item["name"] for item in sorted_by_difficulty[:specialist_count])

    assignments_by_employee: Dict[str, List[EmployeeAssignment]] = {
        employee_id: [] for employee_id in employees
    }
    unassigned_tasks: List[str] = []
    assigned_task_names: set[str] = set()
    current_team_members: set[str] = set()

    # Pass 1: assign hardest/specialist work first.
    for task_meta in sorted_by_difficulty:
        if task_meta["name"] not in specialist_tasks:
            continue
        candidates = _eligible_candidates(
            employees,
            task_meta,
            similarity_lookup,
            current_team_members,
            num_employees,
        )
        if not candidates:
            unassigned_tasks.append(task_meta["name"])
            continue
        candidates.sort(
            key=lambda candidate: _candidate_sort_key(
                candidate,
                current_team_members,
                num_employees,
                prefer_specialist=True,
                prefer_non_senior=False,
            )
        )
        chosen = candidates[0]
        assignment = _assign_task(employees[chosen["employee_id"]], task_meta, chosen)
        assignments_by_employee[chosen["employee_id"]].append(assignment)
        current_team_members.add(chosen["employee_id"])
        assigned_task_names.add(task_meta["name"])

    # Pass 2: balance remaining easier work onto available junior/mid employees first.
    remaining_tasks = sorted(
        [task for task in task_metadata if task["name"] not in assigned_task_names and task["name"] not in unassigned_tasks],
        key=lambda item: (item["difficulty"], item["estimated_hours"], item["name"]),
    )
    for task_meta in remaining_tasks:
        candidates = _eligible_candidates(
            employees,
            task_meta,
            similarity_lookup,
            current_team_members,
            num_employees,
        )
        if not candidates:
            unassigned_tasks.append(task_meta["name"])
            continue

        non_senior_available = [
            candidate
            for candidate in candidates
            if not candidate["has_senior_match"]
            and str(employees[candidate["employee_id"]].get("busy_status", "")).lower() == "available"
        ]
        candidate_pool = non_senior_available or candidates
        candidate_pool.sort(
            key=lambda candidate: _candidate_sort_key(
                candidate,
                current_team_members,
                num_employees,
                prefer_specialist=False,
                prefer_non_senior=bool(non_senior_available),
            )
        )
        chosen = candidate_pool[0]
        assignment = _assign_task(employees[chosen["employee_id"]], task_meta, chosen)
        assignments_by_employee[chosen["employee_id"]].append(assignment)
        current_team_members.add(chosen["employee_id"])
        assigned_task_names.add(task_meta["name"])

    for employee_id, employee_assignments in assignments_by_employee.items():
        assignments_by_employee[employee_id] = sorted(
            employee_assignments, key=lambda item: (item.start_day, item.task_name)
        )
    unassigned_tasks = sorted(
        set(unassigned_tasks),
        key=lambda name: (task_start_map.get(name, 0), name),
    )

    team_members = [
        TeamMember(
            employee_id=employee_id,
            employee_email=employee.get("email"),
            employee_filename=employee["display_name"],
            required_daily_hours=round(float(employee.get("projected_daily_hours") or 0), 2),
            busy_status=employee.get("busy_status") or "Available",
            work_style_type=(employee.get("work_style") or {}).get("project_work_style_type"),
            work_style_name=(employee.get("work_style") or {}).get("project_work_style_name"),
            work_style_scores=(employee.get("work_style") or {}).get("scores", {}),
            assignments=assignments_by_employee[employee_id],
        )
        for employee_id, employee in employees.items()
        if assignments_by_employee[employee_id]
    ]

    try:
        rationale = (
            f"Requested a team of {num_employees}. Formed a team of {len(team_members)} "
            "using two-pass load-balanced matching: specialist tasks first, then "
            "available junior/mid contributors for remaining work. "
            f"{len(unassigned_tasks)} tasks could not be assigned."
        )
        team_composition = TeamBuilderOutput(
            team=team_members,
            unassigned_tasks=unassigned_tasks,
            rationale=rationale,
        )
    except Exception as exc:
        return {
            "team": {
                "team": [],
                "unassigned_tasks": [task.name for task in project_tasks],
                "rationale": f"Validation failed for team output: {exc}",
            }
        }

    return {"team": team_composition.model_dump()}
