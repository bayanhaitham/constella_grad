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
    skill_score: float = 0.0
    proficiency_score: float = 0.0
    workload_score: float = 0.0
    work_style_score: float = 0.0
    assignment_reason: str = ""
    skill_match_details: List[Dict[str, Any]] = Field(default_factory=list)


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
    unassigned_task_reasons: Dict[str, str] = Field(default_factory=dict)
    rationale: str


class TeamBuilderState(TypedDict, total=False):
    num_employees: int
    project_analysis: Dict[str, Any]
    employee_skills: List[Dict[str, Any]]
    team: Dict[str, Any]


from app.skill_matching import initialize_db, vector_skill_similarity_lookup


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

BASE_WEIGHT = 0.55
PROFICIENCY_WEIGHT = 0.20
WORKLOAD_WEIGHT = 0.15
WORK_STYLE_WEIGHT = 0.10

MIN_REQUIRED_SKILL_SCORE = 0.25
MIN_FINAL_SCORE = 0.35
OVERLOAD_DAILY_HOURS = 8.0
TECHNICAL_QUALIFICATION_THRESHOLD = 0.25
SKILL_CLOSE_DELTA = 0.2

IMPORTANCE_WEIGHT = {"critical": 1.0, "important": 0.7, "optional": 0.35}
SUPPORT_TOOL_SKILLS = {
    "git",
    "github",
    "excel",
    "swagger",
    "postman",
    "figma",
    "jira",
    "kaggle",
    "trello",
}
REQUIRED_SKILL_ALIASES = {
    "data sourcing": ["data science", "data analysis", "data collection", "dataset search"],
    "dataset sourcing": ["data science", "data analysis", "data collection", "dataset search"],
    "data preprocessing": ["data analysis", "data science", "python", "pandas", "numpy"],
    "model selection": ["machine learning", "deep learning", "model evaluation"],
    "pre trained model selection": ["machine learning", "deep learning", "model evaluation"],
    "pretrained model selection": ["machine learning", "deep learning", "model evaluation"],
    "model training": ["machine learning", "deep learning", "python", "tensorflow", "pytorch"],
    "model evaluation": ["machine learning", "data analysis", "statistical modeling"],
    "model refinement": ["machine learning", "deep learning", "model evaluation"],
    "regularization techniques": ["machine learning", "deep learning", "statistical modeling"],
    "neural network architecture": ["deep learning", "machine learning", "neural networks"],
    "technical writing": ["documentation", "communication", "presentation"],
    "presentation design": ["presentation", "communication", "data visualization"],
}
SUMMARY_CATEGORY_MAP = {
    "core_hard_skills": "hard_skill",
    "hard_skills": "hard_skill",
    "hard_skill": "hard_skill",
    "core_soft_skills": "soft_skill",
    "soft_skills": "soft_skill",
    "soft_skill": "soft_skill",
    "core_tools_and_tech": "tool_tech",
    "tools_and_tech": "tool_tech",
    "tools": "tool_tech",
    "technologies": "tool_tech",
    "tool_tech": "tool_tech",
    "core_languages": "language",
    "languages": "language",
    "language": "language",
}
VALID_SKILL_CATEGORIES = {"hard_skill", "tool_tech", "soft_skill", "language"}
PROGRAMMING_LANGUAGE_NAMES = {
    "c",
    "c++",
    "c#",
    "go",
    "java",
    "javascript",
    "kotlin",
    "php",
    "python",
    "r",
    "ruby",
    "rust",
    "scala",
    "swift",
    "typescript",
}
SPOKEN_LANGUAGE_NAMES = {
    "arabic",
    "english",
    "french",
    "german",
    "spanish",
    "italian",
    "portuguese",
    "turkish",
    "chinese",
    "mandarin",
    "japanese",
    "korean",
}
SOFT_SKILL_NAMES = {
    "communication",
    "collaboration",
    "leadership",
    "mentoring",
    "negotiation",
    "presentation",
    "stakeholder management",
    "teamwork",
    "conflict resolution",
    "problem solving",
}
TOOL_TECH_HINTS = {
    ".net",
    "angular",
    "asp net",
    "asp.net",
    "aws",
    "azure",
    "bootstrap",
    "cisco",
    "css",
    "django",
    "docker",
    "entity framework",
    "express",
    "fastapi",
    "figma",
    "flask",
    "git",
    "github",
    "html",
    "java",
    "javascript",
    "keras",
    "kubernetes",
    "laravel",
    "mongodb",
    "mysql",
    "numpy",
    "node.js",
    "node js",
    "nosql",
    "postgresql",
    "power bi",
    "pytorch",
    "react",
    "react native",
    "redis",
    "sql",
    "sql server",
    "tableau",
    "tensorflow",
    "terraform",
    "typescript",
    "vue",
}
STYLE_LABEL_SCORES = {"low": 25.0, "moderate": 55.0, "high": 85.0}
TASK_STYLE_DIMENSIONS = (
    "collaboration",
    "meeting_comfort",
    "async_preference",
    "structure_preference",
    "ownership",
    "deep_focus",
    "ambiguity_tolerance",
    "feedback_receptiveness",
    "conflict_handling",
    "autonomy_preference",
    "pace_preference",
)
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


def _display_skill_name(value: Any) -> str:
    return str(value or "").strip()


def _normalize_category(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    mapped = SUMMARY_CATEGORY_MAP.get(text, text)
    return mapped if mapped in VALID_SKILL_CATEGORIES else None


def _infer_skill_category(name: Any, fallback: Any = None) -> str:
    explicit = _normalize_category(fallback)
    if explicit:
        return explicit

    clean = _clean_skill_name(name)
    if not clean:
        return "hard_skill"
    if clean in SPOKEN_LANGUAGE_NAMES:
        return "language"
    if clean in SOFT_SKILL_NAMES:
        return "soft_skill"
    if clean in PROGRAMMING_LANGUAGE_NAMES or clean in TOOL_TECH_HINTS:
        return "tool_tech"
    if any(hint in clean for hint in TOOL_TECH_HINTS if len(hint) > 2):
        return "tool_tech"
    return "hard_skill"


def _tokenize(value: str) -> set[str]:
    return {token for token in _clean_skill_name(value).split() if token}


def _is_disallowed_false_positive(left: str, right: str) -> bool:
    left_text = _clean_skill_name(left)
    right_text = _clean_skill_name(right)
    pair = {left_text, right_text}
    if pair in ({"java", "javascript"}, {"sql", "nosql"}):
        return True
    if (left_text == "c" and right_text in {"c++", "c#"}) or (
        right_text == "c" and left_text in {"c++", "c#"}
    ):
        return True
    return False


def _partial_similarity_cap(left: str, right: str) -> float | None:
    pair = {_clean_skill_name(left), _clean_skill_name(right)}
    if pair in ({"react", "react native"}, {"docker", "kubernetes"}):
        return 0.65
    return None


def _contains_skill_phrase(container: str, phrase: str) -> bool:
    container_text = f" {_clean_skill_name(container)} "
    phrase_text = f" {_clean_skill_name(phrase)} "
    return bool(phrase_text.strip()) and phrase_text in container_text


def _categories_can_match(required_category: str, employee_category: str) -> bool:
    if required_category == employee_category:
        return True
    if "language" in {required_category, employee_category}:
        return False
    if "soft_skill" in {required_category, employee_category}:
        return False
    return True


def _skill_similarity(left: str, right: str) -> float:
    left_text = _clean_skill_name(left)
    right_text = _clean_skill_name(right)
    if not left_text or not right_text:
        return 0.0
    if _is_disallowed_false_positive(left_text, right_text):
        return 0.0
    if left_text == right_text:
        return 1.0
    cap = _partial_similarity_cap(left_text, right_text)
    if _contains_skill_phrase(right_text, left_text) or _contains_skill_phrase(left_text, right_text):
        return min(0.78, cap) if cap is not None else 0.78
    left_tokens = _tokenize(left_text)
    right_tokens = _tokenize(right_text)
    if not left_tokens or not right_tokens:
        return 0.0
    overlap = len(left_tokens & right_tokens)
    union = len(left_tokens | right_tokens)
    score = overlap / union if union else 0.0
    return min(score, cap) if cap is not None else score


def _normalize_employee_skill(value: Any) -> Dict[str, Any] | None:
    if isinstance(value, str):
        name = _clean_skill_name(value)
        return (
            {
                "name": name,
                "display_name": _display_skill_name(value),
                "category": _infer_skill_category(name),
                "years_experience": 0.0,
                "level": "Unknown",
            }
            if name
            else None
        )
    if isinstance(value, BaseModel):
        value = value.model_dump()
    if not isinstance(value, dict):
        return None
    name = _clean_skill_name(value.get("name") or value.get("skill_name"))
    if not name:
        return None
    category = _infer_skill_category(name, value.get("category") or value.get("skill_category"))
    return {
        "name": name,
        "display_name": _display_skill_name(value.get("name") or value.get("skill_name")),
        "category": category,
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


def _get_task_text(task: Any) -> str:
    return " ".join(
        [
            str(getattr(task, "name", "") or ""),
            str(getattr(task, "description", "") or ""),
        ]
    )


def _get_raw_value(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _infer_skill_importance(task: Any, skill_name: str, index: int, explicit: Any = None) -> str:
    explicit_value = str(explicit or "").strip().lower()
    if explicit_value in {"critical", "optional"}:
        return explicit_value

    clean_name = _clean_skill_name(skill_name)
    if clean_name in SUPPORT_TOOL_SKILLS:
        return "optional"
    if explicit_value == "important":
        return "important"
    return "important"


def _required_skills_for_task(task: Any) -> List[Dict[str, str]]:
    required = []
    for index, raw_skill in enumerate(getattr(task, "skills", None) or []):
        if isinstance(raw_skill, str):
            name = _clean_skill_name(raw_skill)
            display_name = _display_skill_name(raw_skill)
            level = "Junior"
            category = _infer_skill_category(name)
        else:
            name = _clean_skill_name(_get_raw_value(raw_skill, "name", ""))
            display_name = _display_skill_name(_get_raw_value(raw_skill, "name", ""))
            level = str(_get_raw_value(raw_skill, "required_level", "Junior") or "Junior")
            category = _infer_skill_category(
                name,
                _get_raw_value(raw_skill, "category")
                or _get_raw_value(raw_skill, "skill_category"),
            )
        if name:
            importance = _infer_skill_importance(
                task,
                name,
                index,
                None if isinstance(raw_skill, str) else _get_raw_value(raw_skill, "importance"),
            )
            required.append(
                {
                    "name": name,
                    "display_name": display_name or name,
                    "category": category,
                    "required_level": level,
                    "importance": importance,
                }
            )
    return required


def _task_text_with_skills(task: Any, required_skills: List[Dict[str, str]]) -> str:
    return " ".join(
        [
            _get_task_text(task),
            " ".join(skill["name"] for skill in required_skills),
        ]
    ).lower()


def _task_collaboration_demand(task: Any, required_skills: List[Dict[str, str]]) -> float:
    text = _task_text_with_skills(task, required_skills)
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


def _task_work_style_profile(task: Any, required_skills: List[Dict[str, str]]) -> Dict[str, str]:
    raw_profile = _get_raw_value(task, "task_work_style", {}) or {}
    profile: Dict[str, str] = {}
    if isinstance(raw_profile, dict):
        for key, value in raw_profile.items():
            normalized_key = str(key or "").strip()
            normalized_value = str(value or "").strip().title()
            if normalized_key in TASK_STYLE_DIMENSIONS and normalized_value in {"Low", "Moderate", "High"}:
                profile[normalized_key] = normalized_value

    text = _task_text_with_skills(task, required_skills)
    estimated_hours = _estimated_hours(task)
    has_dependencies = bool(getattr(task, "depends_on", None))

    def raise_dimension(key: str, value: str) -> None:
        rank = {"Low": 0, "Moderate": 1, "High": 2}
        current = profile.get(key, "Low")
        if rank[value] > rank[current]:
            profile[key] = value

    if any(
        term in text
        for term in ("api integration", "client", "stakeholder", "review", "handoff", "presentation", "meeting")
    ):
        raise_dimension("collaboration", "High")
        raise_dimension("meeting_comfort", "High")
        raise_dimension("feedback_receptiveness", "High")
        raise_dimension("conflict_handling", "Moderate")
    if has_dependencies:
        raise_dimension("collaboration", "High")
        raise_dimension("structure_preference", "High")
    if any(
        term in text
        for term in (
            "architecture",
            "backend logic",
            "machine learning",
            "ml",
            "database design",
            "debugging",
            "implementation",
            "algorithm",
        )
    ) or estimated_hours >= 8:
        raise_dimension("deep_focus", "High")
        raise_dimension("ownership", "Moderate")
    if any(term in text for term in ("unclear", "research", "design", "exploration", "prototype")):
        raise_dimension("ambiguity_tolerance", "High")
    if any(term in text for term in ("urgent", "deadline", "hotfix", "short duration")) or _working_duration_days(task) <= 1:
        raise_dimension("pace_preference", "High")
    if any(term in text for term in ("implement", "build", "develop", "refactor", "debug")):
        raise_dimension("autonomy_preference", "High")
        raise_dimension("deep_focus", "High")
    if not profile:
        profile = {"structure_preference": "Moderate", "ownership": "Moderate"}
    return profile


def _employee_dimension_score(scores: Dict[str, Any], dimension: str) -> float | None:
    value = scores.get(dimension)
    if value is None:
        return None
    try:
        return max(0.0, min(100.0, float(value)))
    except Exception:
        return None


def _work_style_fit(work_style: Dict[str, Any], task: Any, required_skills: List[Dict[str, str]]) -> float:
    scores = work_style.get("scores") if isinstance(work_style, dict) else {}
    if not isinstance(scores, dict) or not scores:
        return 0.5

    task_profile = _task_work_style_profile(task, required_skills)
    dimension_scores = []
    for dimension, label in task_profile.items():
        employee_score = _employee_dimension_score(scores, dimension)
        if employee_score is None:
            continue
        target = STYLE_LABEL_SCORES.get(str(label).lower(), 55.0)
        dimension_scores.append(1.0 - (abs(employee_score - target) / 100.0))

    if not dimension_scores:
        return 0.5
    return max(0.0, min(1.0, sum(dimension_scores) / len(dimension_scores)))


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


def _projected_daily_hours_for_task(employee: Dict[str, Any], task_meta: Dict[str, Any]) -> float:
    task_start = int(task_meta["start"])
    task_end = int(task_meta["end"])
    task_daily_hours = float(task_meta["daily_hours"])
    baseline_hours = float(employee.get("required_daily_hours") or 0.0)
    peak_hours = baseline_hours + task_daily_hours
    for day in range(task_start, task_end):
        day_hours = baseline_hours + task_daily_hours
        for scheduled in employee.get("schedule") or []:
            busy_start = int(scheduled[0])
            busy_end = int(scheduled[1])
            busy_hours = float(scheduled[2]) if len(scheduled) > 2 else 0.0
            if busy_start <= day < busy_end:
                day_hours += busy_hours
        peak_hours = max(peak_hours, day_hours)
    return peak_hours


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
        vector_lookup = vector_skill_similarity_lookup(
            task_skills,
            employee_skills,
            embedding_function=embedding_function,
        )
        if vector_lookup:
            return vector_lookup
    except Exception as exc:
        print(f"Vector skill lookup failed, using direct embeddings: {exc}")

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            task_future = executor.submit(embedding_function, task_skills)
            employee_future = executor.submit(embedding_function, employee_skills)
            task_embeddings = np.array(task_future.result(), dtype=float)
            employee_embeddings = np.array(employee_future.result(), dtype=float)

        task_norms = np.linalg.norm(task_embeddings, axis=1, keepdims=True)
        employee_norms = np.linalg.norm(employee_embeddings, axis=1, keepdims=True)
        task_norms[task_norms == 0] = 1.0
        employee_norms[employee_norms == 0] = 1.0
        task_embeddings = task_embeddings / task_norms
        employee_embeddings = employee_embeddings / employee_norms
        matrix = np.clip(np.dot(task_embeddings, employee_embeddings.T), -1.0, 1.0)
        return {
            (task_skill, employee_skill): float(matrix[row_index, col_index])
            for row_index, task_skill in enumerate(task_skills)
            for col_index, employee_skill in enumerate(employee_skills)
        }
    except Exception as exc:
        print(f"Embedding precompute failed, using deterministic fallback: {exc}")
        return _fallback_similarity_lookup(task_skills, employee_skills)


def _raw_pair_similarity(
    required_skill: Dict[str, Any],
    employee_skill: Dict[str, Any],
    similarity_lookup: Dict[tuple[str, str], float],
) -> float:
    required_name = required_skill["name"]
    employee_name = employee_skill["name"]
    if not _categories_can_match(
        required_skill.get("category", "hard_skill"),
        employee_skill.get("category", "hard_skill"),
    ):
        return 0.0
    if _is_disallowed_false_positive(required_name, employee_name):
        return 0.0
    if _clean_skill_name(required_name) == _clean_skill_name(employee_name):
        return 1.0

    similarity = similarity_lookup.get((required_name, employee_name))
    if similarity is None:
        similarity = _skill_similarity(required_name, employee_name)
    for alias in REQUIRED_SKILL_ALIASES.get(_clean_skill_name(required_name), []):
        alias_similarity = similarity_lookup.get((alias, employee_name))
        if alias_similarity is None:
            alias_similarity = _skill_similarity(alias, employee_name)
        similarity = max(similarity, alias_similarity)

    cap = _partial_similarity_cap(required_name, employee_name)
    if cap is not None:
        similarity = min(similarity, cap)
    return max(0.0, min(1.0, float(similarity)))


def _bucket_skill_similarity(similarity: float, exact_match: bool = False) -> tuple[float, str]:
    if exact_match:
        return 1.0, "exact"
    if similarity >= 0.90:
        return 1.0, "equivalent"
    if similarity >= 0.72:
        return 0.80, "strong_semantic"
    if similarity >= 0.50:
        return 0.50, "related"
    if similarity >= 0.35:
        return 0.25, "weak_semantic"
    return 0.0, "missing"


def _level_score(employee_skill: Dict[str, Any], required_level: str) -> float:
    if _meets_required_level(employee_skill, required_level):
        return 1.0
    required_rank = LEVEL_RANK.get(_normalize_level(required_level), 1)
    employee_rank = _level_rank(employee_skill.get("level"))
    gap = max(1, required_rank - employee_rank)
    return max(0.1, 0.45 - (gap * 0.12))


def _skill_match_detail(
    required: Dict[str, Any],
    employee_skill: Dict[str, Any] | None,
    similarity: float,
    match_type: str,
    score: float,
) -> Dict[str, Any]:
    return {
        "required_skill": required.get("display_name") or required["name"],
        "matched_employee_skill": (
            employee_skill.get("display_name") or employee_skill.get("name")
            if employee_skill
            else None
        ),
        "similarity": round(max(0.0, min(1.0, similarity)), 3),
        "match_type": match_type,
        "score": round(max(0.0, min(1.0, score)), 3),
        "importance": required.get("importance") or "important",
    }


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
        skill_columns = _get_table_columns(cur, "skill")
        skill_category_col = next(
            (column for column in ("category", "skill_category", "type") if column in skill_columns),
            None,
        )
        skill_category_select = f"s.{skill_category_col}" if skill_category_col else "NULL"
        cur.execute(
            f"""
            SELECT e.employee_id, e.full_name, e.email, {role_expression} AS role_name,
                   s.skill_name, es.years_experience, es.skill_level,
                   {skill_category_select} AS skill_category
            FROM employee e
            {role_join}
            LEFT JOIN employee_skill es ON e.employee_id::text = es.{employee_skill_employee_col}::text
            LEFT JOIN skill s ON es.skill_id = s.skill_id
            ORDER BY e.full_name, e.email
            """
        )
        rows = cur.fetchall()

        employees: Dict[str, Dict[str, Any]] = {}
        for (
            emp_id,
            name,
            email,
            role_name,
            skill_name,
            years_experience,
            skill_level,
            skill_category,
        ) in rows:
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
                        "category": skill_category,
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
        for summary_category, category_skills in employee.summary.items():
            inferred_category = _normalize_category(summary_category)
            for raw_skill in category_skills or []:
                skill = _normalize_employee_skill(raw_skill)
                if not skill:
                    continue
                if inferred_category and not (
                    isinstance(raw_skill, dict)
                    and _normalize_category(raw_skill.get("category") or raw_skill.get("skill_category"))
                ):
                    skill["category"] = inferred_category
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
) -> Dict[str, Any]:
    if not required_skills:
        return {
            "skill_score": 1.0,
            "coverage_score": 1.0,
            "proficiency_score": 0.7,
            "matched": [],
            "missing": [],
            "missing_critical": [],
            "far_below_level": [],
            "has_senior_match": False,
            "skill_match_details": [],
            "qualified": True,
        }

    weighted_score_total = 0.0
    total_weight = 0.0
    proficiency_scores = []
    matched = []
    missing = []
    missing_critical = []
    far_below_level = []
    has_senior_match = False
    skill_match_details = []

    for required in required_skills:
        importance = str(required.get("importance") or "important").lower()
        weight = IMPORTANCE_WEIGHT.get(importance, 1.0)
        total_weight += weight
        best_skill = None
        best_similarity = 0.0
        best_score = 0.0
        best_match_type = "missing"
        for employee_skill in employee["skill_details"]:
            similarity = _raw_pair_similarity(required, employee_skill, similarity_lookup)
            exact_match = _clean_skill_name(required["name"]) == _clean_skill_name(
                employee_skill["name"]
            )
            score, match_type = _bucket_skill_similarity(similarity, exact_match)
            if (score, similarity) > (best_score, best_similarity):
                best_similarity = similarity
                best_score = score
                best_match_type = match_type
                best_skill = employee_skill

        weighted_score_total += weight * best_score
        skill_match_details.append(
            _skill_match_detail(
                required,
                best_skill if best_skill else None,
                best_similarity,
                best_match_type,
                best_score,
            )
        )
        if not best_skill or best_score <= 0.0:
            missing.append(required["name"])
            if importance == "critical":
                missing_critical.append(required["name"])
            proficiency_scores.append(0.0)
            continue

        matched.append(required["name"])
        required_rank = LEVEL_RANK.get(_normalize_level(required["required_level"]), 1)
        employee_rank = _level_rank(best_skill.get("level"))
        level_gap = max(0, required_rank - employee_rank)
        if level_gap > 1:
            far_below_level.append(required["name"])

        proficiency_scores.append(_level_score(best_skill, required["required_level"]))
        if _level_rank(best_skill.get("level")) >= LEVEL_RANK["senior"] or _to_float(
            best_skill.get("years_experience"), 0.0
        ) >= 5:
            has_senior_match = True

    qualification_skills = [
        skill for skill in required_skills if str(skill.get("importance") or "important").lower() != "optional"
    ] or required_skills
    qualification_names = {skill["name"] for skill in qualification_skills}
    skill_score = weighted_score_total / total_weight if total_weight else 1.0
    qualification_score_total = 0.0
    qualification_weight_total = 0.0
    for detail in skill_match_details:
        required_name = _clean_skill_name(detail.get("required_skill"))
        if required_name not in qualification_names:
            continue
        weight = IMPORTANCE_WEIGHT.get(str(detail.get("importance") or "important").lower(), 1.0)
        qualification_score_total += weight * float(detail.get("score") or 0.0)
        qualification_weight_total += weight
    coverage_score = (
        qualification_score_total / qualification_weight_total
        if qualification_weight_total
        else skill_score
    )
    qualified = (
        coverage_score >= TECHNICAL_QUALIFICATION_THRESHOLD
        and not missing_critical
    )

    return {
        "skill_score": skill_score,
        "coverage_score": coverage_score,
        "proficiency_score": sum(proficiency_scores) / len(proficiency_scores),
        "matched": sorted(set(matched)),
        "missing": sorted(set(missing)),
        "missing_critical": sorted(set(missing_critical)),
        "far_below_level": sorted(set(far_below_level)),
        "has_senior_match": has_senior_match,
        "skill_match_details": skill_match_details,
        "qualified": qualified,
    }


def _assignment_reason(
    task_meta: Dict[str, Any],
    matched: List[str],
    missing: List[str],
    skill_score: float,
    proficiency_score: float,
    workload_score: float,
    work_style_score: float,
) -> str:
    total_required = len(task_meta["required_skills"])
    parts = [
        f"Matched {len(matched)}/{total_required} required skills"
        if total_required
        else "No explicit required skills; assigned by availability and balance"
    ]
    if proficiency_score >= 0.85:
        parts.append("meets the required proficiency level")
    elif proficiency_score >= 0.55:
        parts.append("has acceptable proficiency for the task")
    else:
        parts.append("has limited proficiency coverage")
    if workload_score >= 0.8:
        parts.append("available workload")
    elif workload_score >= 0.5:
        parts.append("moderate workload")
    if work_style_score >= 0.7:
        parts.append("good task work-style fit")
    if missing:
        parts.append(f"missing: {', '.join(missing)}")
    parts.append(f"skill score {skill_score:.2f}")
    return ", ".join(parts) + "."


def _score_employee_for_task(
    employee_id: str,
    employee: Dict[str, Any],
    task_meta: Dict[str, Any],
    similarity_lookup: Dict[tuple[str, str], float],
) -> Dict[str, Any] | None:
    if str(employee.get("busy_status") or "").lower() == "overloaded":
        return None

    projected_daily_hours = _projected_daily_hours_for_task(employee, task_meta)
    workload_score = _workload_score(projected_daily_hours, employee.get("busy_status", "Available"))
    if workload_score <= 0:
        return None

    match_result = _best_skill_matches(
        task_meta["required_skills"],
        employee,
        similarity_lookup,
    )
    skill_score = float(match_result["skill_score"])
    proficiency_score = float(match_result["proficiency_score"])
    matched = match_result["matched"]
    missing = match_result["missing"]
    if task_meta["required_skills"] and (
        skill_score < MIN_REQUIRED_SKILL_SCORE or not match_result["qualified"]
    ):
        return None

    work_style_score = _work_style_fit(employee.get("work_style") or {}, task_meta["task"], task_meta["required_skills"])
    final_score = (
        (BASE_WEIGHT * skill_score)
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
    visible_match_score = min(skill_score, coverage_score)
    assignment_reason = _assignment_reason(
        task_meta,
        matched,
        missing,
        skill_score,
        proficiency_score,
        workload_score,
        work_style_score,
    )
    return {
        "employee_id": employee_id,
        "final_score": final_score,
        "skill_score": skill_score,
        "base_score": skill_score,
        "proficiency_score": proficiency_score,
        "workload_score": workload_score,
        "work_style_score": work_style_score,
        "projected_daily_hours": projected_daily_hours,
        "matched": matched,
        "missing": missing,
        "visible_match_score": visible_match_score,
        "assignment_reason": assignment_reason,
        "qualified": match_result["qualified"],
        "skill_match_details": match_result.get("skill_match_details", []),
        "has_senior_match": match_result["has_senior_match"] or _is_senior_or_expert(employee),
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
        skill_score=round(max(0.0, min(1.0, candidate["skill_score"])), 3),
        proficiency_score=round(max(0.0, min(1.0, candidate["proficiency_score"])), 3),
        workload_score=round(max(0.0, min(1.0, candidate["workload_score"])), 3),
        work_style_score=round(max(0.0, min(1.0, candidate["work_style_score"])), 3),
        assignment_reason=candidate.get("assignment_reason") or "",
        skill_match_details=candidate.get("skill_match_details") or [],
    )
    employee["assignments"].append(assignment)
    employee["schedule"].append((task_meta["start"], task_meta["end"], task_meta["daily_hours"]))
    employee["projected_daily_hours"] = max(
        float(employee.get("projected_daily_hours") or 0.0),
        float(candidate["projected_daily_hours"]),
    )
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
    # Work style can influence ordering inside this band, but cannot jump over
    # a candidate whose technical skill score is materially stronger.
    skill_band = int(float(candidate.get("skill_score", 0.0)) / SKILL_CLOSE_DELTA)
    return (
        -skill_band,
        0 if prefer_specialist and candidate["has_senior_match"] else 1,
        0 if prefer_non_senior and not candidate["has_senior_match"] else 1,
        -candidate["final_score"],
        -candidate["skill_score"],
        -candidate["proficiency_score"],
        -candidate["workload_score"],
        0 if has_open_slots and is_new_member else 1,
        candidate["assignment_count"],
        candidate["projected_daily_hours"],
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
        score = _score_employee_for_task(employee_id, employee, task_meta, similarity_lookup)
        if score:
            candidates.append(score)
    return candidates


def _unassigned_reason(task_meta: Dict[str, Any]) -> str:
    required = task_meta.get("required_skills") or []
    if not required:
        return "No available employee could take this task without exceeding workload or schedule limits."
    critical = [skill["name"] for skill in required if skill.get("importance") == "critical"]
    if critical:
        return (
            "No technically qualified available employee matched the critical skills: "
            + ", ".join(critical)
            + "."
        )
    return (
        "No technically qualified available employee matched at least 60% of required skills: "
        + ", ".join(skill["name"] for skill in required)
        + "."
    )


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

    unique_task_skills = sorted(
        {
            candidate
            for task in task_metadata
            for skill in task["skill_names"]
            for candidate in [skill, *REQUIRED_SKILL_ALIASES.get(skill, [])]
        }
    )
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
    unassigned_task_reasons: Dict[str, str] = {}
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
            unassigned_task_reasons[task_meta["name"]] = _unassigned_reason(task_meta)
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
            unassigned_task_reasons[task_meta["name"]] = _unassigned_reason(task_meta)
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
            unassigned_task_reasons=unassigned_task_reasons,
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
