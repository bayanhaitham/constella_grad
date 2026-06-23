from __future__ import annotations

from typing import Any, Dict, Iterable, List, Set


def _clean_set(values: Iterable[Any]) -> Set[str]:
    return {
        str(value).strip().lower()
        for value in values or []
        if str(value or "").strip()
    }


def workload_signal(
    assigned_tasks: int,
    workload_hours: float | None = None,
    projected_workload_hours: float | None = None,
) -> Dict[str, Any]:
    target_hours = (
        projected_workload_hours
        if projected_workload_hours is not None
        else workload_hours
    )
    if target_hours is not None:
        hours = max(0.0, float(target_hours))
        if hours < 6:
            return {"label": "Healthy projected workload", "availability_score": 100}
        if hours <= 8:
            return {"label": "At-capacity projected workload", "availability_score": 70}
        if hours <= 8.5:
            return {"label": "Near workload limit", "availability_score": 35}
        return {"label": "Would be overloaded", "availability_score": 0}

    count = max(0, int(assigned_tasks or 0))
    if count <= 3:
        return {"label": "Available", "availability_score": 100}
    if count <= 7:
        return {"label": "Moderate workload", "availability_score": 72}
    if count <= 11:
        return {"label": "High assigned-task volume", "availability_score": 38}
    return {"label": "May need reassignment", "availability_score": 15}


def work_style_signal(candidate: Dict[str, Any]) -> Dict[str, Any]:
    work_style = candidate.get("work_style") or {}
    scores = work_style.get("scores") if isinstance(work_style, dict) else {}
    if not isinstance(scores, dict) or not scores:
        return {"label": "No work-style profile", "score": 50}

    dimensions = (
        "ownership",
        "collaboration",
        "feedback_receptiveness",
        "ambiguity_tolerance",
        "pace_preference",
    )
    values = []
    for dimension in dimensions:
        try:
            values.append(max(0.0, min(100.0, float(scores.get(dimension, 0)))))
        except (TypeError, ValueError):
            continue
    if not values:
        return {"label": "No work-style profile", "score": 50}

    score = round(sum(values) / len(values))
    type_code = work_style.get("project_work_style_type") or "profiled"
    return {"label": f"Work-style {type_code}", "score": score}


def score_candidate(
    candidate: Dict[str, Any],
    required_skills: List[str],
    project_member_ids: Set[str],
    task_text: str = "",
) -> Dict[str, Any]:
    required = _clean_set(required_skills)
    employee_skills = _clean_set(candidate.get("skills") or [])
    matched = sorted(required & employee_skills)
    missing = sorted(required - employee_skills)

    skill_match_score = None
    if required:
      skill_match_score = round((len(matched) / len(required)) * 100)

    assigned_tasks = int(candidate.get("assigned_tasks") or 0)
    workload = workload_signal(
        assigned_tasks,
        candidate.get("workload_hours"),
        candidate.get("projected_workload_hours"),
    )
    work_style = work_style_signal(candidate)
    employee_id = str(candidate.get("employee_id") or "")
    is_project_member = employee_id in project_member_ids
    project_membership_score = 100 if is_project_member else 0

    role_department_text = " ".join(
        str(candidate.get(key) or "").lower()
        for key in ("role", "department")
    )
    relevance_score = 0
    if task_text:
        task_words = _clean_set(task_text.replace("/", " ").replace("-", " ").split())
        if task_words and any(word in role_department_text for word in task_words):
            relevance_score = 70

    effective_skill_score = skill_match_score if skill_match_score is not None else 50
    recommendation_score = round(
        (0.55 * effective_skill_score)
        + (0.25 * workload["availability_score"])
        + (0.10 * work_style["score"])
        + (0.05 * project_membership_score)
        + (0.05 * relevance_score)
    )

    reasons = []
    if skill_match_score is not None:
        reasons.append(
            f"Matches {len(matched)} of {len(required)} required skills"
        )
    else:
        reasons.append("No required skills configured")
    if is_project_member:
        reasons.append("Already belongs to the project team")
    reasons.append(f"Has {workload['label'].lower()}")
    if candidate.get("projected_workload_hours") is not None:
        reasons.append(
            f"Would have {float(candidate['projected_workload_hours']):g} scheduled hours/day"
        )
    if relevance_score:
        reasons.append("Role or department appears relevant")
    if candidate.get("work_style"):
        reasons.append(f"Has {work_style['label'].lower()}")

    return {
        **candidate,
        "is_project_member": is_project_member,
        "matched_skills": matched,
        "missing_skills": missing,
        "skill_match_score": skill_match_score,
        "workload_signal": workload["label"],
        "work_style_signal": work_style["label"],
        "work_style_score": work_style["score"],
        "assigned_tasks": assigned_tasks,
        "recommendation_score": recommendation_score,
        "recommendation_reason": reasons,
    }


def rank_candidates(
    candidates: List[Dict[str, Any]],
    required_skills: List[str],
    project_member_ids: Set[str],
    task_text: str = "",
) -> List[Dict[str, Any]]:
    scored = [
        score_candidate(candidate, required_skills, project_member_ids, task_text)
        for candidate in candidates
    ]
    return sorted(
        scored,
        key=lambda item: (
            -int(item.get("recommendation_score") or 0),
            str(item.get("name") or "").lower(),
        ),
    )
