"""Generate MBTI-style project work profile types from deterministic scores."""

from __future__ import annotations

from .models import ScoreMap, WorkStyleTypeProfile


def _axis_name(code: str) -> str:
    return {
        "C": "Collaborative",
        "I": "Independent",
        "S": "Structured",
        "F": "Flexible",
        "L": "Live",
        "A": "Async",
        "E": "Execution",
        "D": "Deep-focus",
    }[code]


def generate_type_code(scores: ScoreMap) -> str:
    collaboration_mode = "C" if scores["collaboration"] >= 55 else "I"
    planning_mode = "S" if scores["structure_preference"] >= 55 else "F"
    communication_mode = (
        "L" if scores["meeting_comfort"] >= scores["async_preference"] else "A"
    )
    execution_mode = "E" if scores["pace_preference"] >= scores["deep_focus"] else "D"
    return collaboration_mode + planning_mode + communication_mode + execution_mode


def generate_type_profile(scores: ScoreMap) -> WorkStyleTypeProfile:
    code = generate_type_code(scores)
    collab, planning, communication, execution = code
    name = (
        f"{_axis_name(collab)} {_axis_name(planning)} "
        f"{_axis_name(communication)} {_axis_name(execution)}"
    )

    ideal_traits = []
    risks = []
    management = []
    employee_patterns = []

    if collab == "C":
        ideal_traits.append("Comfortable with cross-functional coordination")
        risks.append("May slow down if contributors avoid alignment or shared decisions")
        management.append("Create visible ownership and regular alignment points")
        employee_patterns.append("Collaborative delivery owner")
    else:
        ideal_traits.append("Able to make progress independently after goals are clear")
        risks.append("May lose momentum if every decision requires group consensus")
        management.append("Define outcomes clearly and avoid unnecessary coordination overhead")
        employee_patterns.append("Independent specialist contributor")

    if planning == "S":
        ideal_traits.append("Works well with clear milestones, owners, and acceptance criteria")
        risks.append("May become stressed if scope or priorities change without structure")
        management.append("Set milestones, decision owners, and explicit acceptance criteria")
        employee_patterns.append("Structured project executor")
    else:
        ideal_traits.append("Adapts well when requirements evolve during delivery")
        risks.append("May drift if flexible planning is not paired with visible priorities")
        management.append("Use lightweight planning with frequent priority checks")
        employee_patterns.append("Adaptive problem solver")

    if communication == "L":
        ideal_traits.append("Can communicate risks and progress in live discussions")
        risks.append("May create friction for people who strongly prefer asynchronous work")
        management.append("Use live check-ins for decisions, blockers, and stakeholder alignment")
        employee_patterns.append("Live coordination contributor")
    else:
        ideal_traits.append("Writes clear updates and decisions that others can act on")
        risks.append("May stall if written decisions are vague or not reviewed quickly")
        management.append("Use strong written documentation and explicit response expectations")
        employee_patterns.append("Async-first planner")

    if execution == "E":
        ideal_traits.append("Maintains momentum and makes timely decisions under deadline pressure")
        risks.append("May create stress for people who prefer slow, open-ended work")
        management.append("Track blockers early and keep delivery cadence visible")
        employee_patterns.append("Fast-paced implementation contributor")
    else:
        ideal_traits.append("Protects quality through sustained focus on complex work")
        risks.append("May suffer if meetings and interruptions fragment focus time")
        management.append("Protect focus blocks and batch interruptions where possible")
        employee_patterns.append("Deep-focus builder")

    summary = (
        f"This project is best suited to contributors who can operate in a "
        f"{name.lower()} environment while matching the project's communication, "
        "planning, and delivery demands."
    )

    return WorkStyleTypeProfile(
        code=code,
        name=name,
        summary=summary,
        ideal_contributor_traits=ideal_traits,
        risk_factors=risks,
        recommended_management_style=management,
        best_fit_employee_patterns=employee_patterns,
    )
