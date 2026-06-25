"""Project analyzer node built with LangGraph-compatible patterns."""

# -----------------------------
# 1. CONFIG & SETUP
# -----------------------------
from .common_imports import (
    Any,
    AIMessage,
    BaseMessage,
    BaseModel,
    Field,
    HumanMessage,
    List,
    os,
    Tuple,
    json,
    load_env,
    make_llm,
    validator,
)



from pypdf import PdfReader
from math import ceil
from typing import Dict, Literal
# Load environment variables (API keys, etc.)
load_env()

# Initialize ChatGroq lazily to avoid import-time failures
_llm = None


class ProjectAnalyzerRateLimitError(RuntimeError):
    """Raised when the upstream LLM provider refuses project analysis for rate limits."""


def _get_llm():
    global _llm
    if _llm is None:
        _llm = make_llm()
    return _llm


def is_rate_limit_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(
        marker in text
        for marker in ("rate_limit", "rate limit", "rate_limit_exceeded", "429")
    )




def extract_text_from_pdf(pdf_path: str) -> str:
    """Extracts text from a PDF file."""
    try:
        reader = PdfReader(pdf_path)
        text = ""
        for page in reader.pages:
            text += page.extract_text() or ""
        return text
    except Exception as e:
        print(f"Error reading PDF: {e}")
        return ""


class ProjectInput(BaseModel):
    """Structured representation of the project query passed in by the user."""

    skills: List[str] = Field(default_factory=list, description="Initial skills the user believes are needed")
    description: str = Field("", description="Freeform project description")
    project_deadline_days: int = Field(
        0, description="Requested project deadline in days (0 means no strict deadline)"
    )

    @validator("skills", pre=True, always=True)
    def _coerce_skills(cls, value):
        if not value:
            return []
        if isinstance(value, list):
            return [str(s).strip() for s in value if str(s).strip()]
        if isinstance(value, str):
            return [s.strip() for s in value.split(",") if s.strip()]
        return []

    @validator("project_deadline_days", pre=True, always=True)
    def _coerce_deadline_days(cls, value):
        try:
            parsed = int(value)
            return max(0, parsed)
        except Exception:
            return 0


class RequiredSkill(BaseModel):
    """A skill and the proficiency level a task requires."""

    name: str
    required_level: Literal["Junior", "Mid-Level", "Senior", "Expert"]
    importance: Literal["critical", "important", "optional"] = "important"


class ProjectTask(BaseModel):
    """Single decomposed task with dependencies and required skills."""

    name: str
    description: str = ""
    depends_on: List[str] = Field(default_factory=list, description="Task names this task depends on")
    skills: List[RequiredSkill] = Field(
        default_factory=list, description="Skills/tools and proficiency levels required for this task"
    )

    @validator("skills", pre=True, always=True)
    def _coerce_required_skills(cls, value):
        # Accept stored analyses created before required levels were introduced.
        return [
            {"name": skill, "required_level": "Junior"} if isinstance(skill, str) else skill
            for skill in (value or [])
        ]
    start_days_from_kickoff: int = Field(
        0, description="Estimated start offset in days from project kickoff"
    )
    duration_days: int = Field(
        1, description="Estimated duration in days for the task once started"
    )
    estimated_hours: float = Field(
        4.0, ge=0.5, description="Focused employee effort required for the task"
    )
    task_work_style: Dict[str, Literal["Low", "Moderate", "High"]] = Field(
        default_factory=dict,
        description="Task-level work-style demand by assessment dimension.",
    )


from .skills_graph import create_skills_graph, get_skill_relatives
class ProjectAnalysisOutput(BaseModel):
    """LLM output schema for the project analyzer."""

    provided_skills: List[str] = Field(default_factory=list)
    tasks: List[ProjectTask] = Field(default_factory=list)
    all_skills: List[str] = Field(
        default_factory=list,
        description="A comprehensive list of all skills including expanded skills from the graph."
    )
    rationale: str = Field("", description="Short explanation of why these skills are needed")


def extract_json_string(content: Any) -> str:
    """Extract JSON string from plain text or markdown fences."""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = ""
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text += block.get("text", "")
            elif isinstance(block, str):
                text += block
    else:
        text = str(content)

    text = text.strip()
    if text.startswith("```"):
        text = text.split("```", 1)[1]
        if "```" in text:
            text = text.split("```", 1)[0]
    if text.lower().startswith("json"):
        text = text[4:]
    return text.strip()


def parse_project_from_state(state: List[BaseMessage]) -> Tuple[List[str], str, int]:
    """Pull provided skills, description, and deadline from the first HumanMessage."""

    for msg in state:
        if not isinstance(msg, HumanMessage):
            continue

        # Try JSON payload first
        try:
            payload = json.loads(extract_json_string(msg.content))
            parsed = ProjectInput(**payload)
            return parsed.skills, parsed.description, parsed.project_deadline_days
        except Exception:
            pass

        # Try heuristic: lines starting with "Skills:" and "Description:".
        text = str(msg.content)
        skills = []
        description = text
        deadline_days = 0
        for line in text.splitlines():
            if line.lower().startswith("skills:"):
                skills_str = line.split(":", 1)[1]
                skills = [s.strip() for s in skills_str.split(",") if s.strip()]
            if line.lower().startswith("description:"):
                description = line.split(":", 1)[1].strip()
            if line.lower().startswith(("deadline_days:", "project_deadline_days:", "project_duration_days:")):
                try:
                    deadline_days = max(0, int(line.split(":", 1)[1].strip()))
                except Exception:
                    deadline_days = 0

        if skills or description:
            return skills, description, deadline_days

    return [], "", 0


def fit_tasks_to_deadline(tasks: List[ProjectTask], deadline_days: int) -> List[ProjectTask]:
    """
    Compress and resequence tasks to finish within deadline when possible.
    Keeps task order and dependencies intact while reducing durations proportionally.
    """
    if deadline_days <= 0 or not tasks:
        return tasks

    ordered = list(tasks)
    minimum_durations = [
        max(1, ceil(float(t.estimated_hours) / 8.0)) for t in ordered
    ]
    original_total = sum(
        max(minimum_durations[index], int(t.duration_days))
        for index, t in enumerate(ordered)
    )
    if original_total <= deadline_days:
        day = 0
        for index, t in enumerate(ordered):
            t.start_days_from_kickoff = day
            minimum_duration = minimum_durations[index]
            t.duration_days = max(minimum_duration, int(t.duration_days))
            day += t.duration_days
        return ordered

    scale = deadline_days / float(original_total)
    scaled_durations = [
        max(
            minimum_durations[index],
            int(round(max(1, t.duration_days) * scale)),
        )
        for index, t in enumerate(ordered)
    ]

    while sum(scaled_durations) > deadline_days:
        changed = False
        for i in range(len(scaled_durations) - 1, -1, -1):
            if scaled_durations[i] > minimum_durations[i]:
                scaled_durations[i] -= 1
                changed = True
                if sum(scaled_durations) <= deadline_days:
                    break
        if not changed:
            break

    day = 0
    for idx, t in enumerate(ordered):
        t.start_days_from_kickoff = day
        t.duration_days = scaled_durations[idx]
        day += t.duration_days
    return ordered


def project_analyzer_node(state: List[BaseMessage]) -> List[BaseMessage]:
    """LangGraph node that returns an AIMessage with a skills analysis JSON."""

    provided_skills, description, project_deadline_days = parse_project_from_state(state)

    prompt = f"""
You are a project skill analyst.

Given a project description and an initial list of skills, produce a task breakdown with dependencies and per-task skills. Return JSON only.

Project description:
{description or "(none provided)"}

Initial skills (may be empty): {', '.join(provided_skills) if provided_skills else '(none)'}
Requested deadline (days): {project_deadline_days if project_deadline_days > 0 else 'not specified'}

Rules:
- Output valid JSON matching this schema exactly:
{{
  "provided_skills": ["string", ...],
  "tasks": [
    {{
      "name": "string",
      "description": "string",
      "depends_on": ["string", ...],
      "skills": [{{"name": "string", "required_level": "Junior|Mid-Level|Senior|Expert", "importance": "critical|important|optional"}}, ...],
      "start_days_from_kickoff": 0,
      "duration_days": 0,
      "estimated_hours": 0,
      "task_work_style": {{
        "collaboration": "Low|Moderate|High",
        "meeting_comfort": "Low|Moderate|High",
        "async_preference": "Low|Moderate|High",
        "structure_preference": "Low|Moderate|High",
        "ownership": "Low|Moderate|High",
        "deep_focus": "Low|Moderate|High",
        "ambiguity_tolerance": "Low|Moderate|High",
        "autonomy_preference": "Low|Moderate|High",
        "pace_preference": "Low|Moderate|High"
      }}
    }}
  ],
  "all_skills": [],
  "rationale": "string"
}}
- Break the project into 6–12 concrete tasks with clear sequencing; `depends_on` should reference other task names (use [] for the first tasks).
- Each task's `skills` must contain only skill/tool objects specific to that task.
- Set each skill's `importance`: critical for blocking/core skills, important for normal required skills, optional for supporting tools.
- Estimate task complexity from its description and scope: easy tasks require Junior,
  medium tasks require Mid-Level, complex tasks require Senior, and highly specialized,
  high-risk, or architecture/leadership tasks require Expert. Set `required_level` for
  every skill independently; do not assign one blanket level to all task skills.
- Add `task_work_style` only for dimensions relevant to the task. Use High for strong demands, Moderate for normal demands, Low for low demand.
- Provide rough timing: `start_days_from_kickoff` as an integer working-day offset (0 for day one), `duration_days` as elapsed working days, and `estimated_hours` as actual focused effort.
- Estimate effort realistically rather than multiplying duration by 8. Small research/search tasks are usually 2–6 hours, routine implementation tasks 6–16 hours, and only genuinely complex tasks should exceed 16 hours.
- Ensure `duration_days` provides enough capacity for `estimated_hours` at no more than 8 focused hours per working day.
- If a deadline is provided (>0), schedule tasks so the final task ends on or before that day.
- Keep skills concise (skill or tool names only, no sentences).
- `rationale` should be 1-2 sentences explaining why these skills are needed.
"""

    try:
        response = _get_llm().invoke(prompt)
    except Exception as exc:
        if is_rate_limit_error(exc):
            raise ProjectAnalyzerRateLimitError(
                "The AI project analyzer is temporarily rate-limited. Please wait a few minutes and try again."
            ) from exc
        raise

    raw = response.content
    json_text = extract_json_string(raw)


    try:
        parsed = json.loads(json_text)
        validated = ProjectAnalysisOutput(**parsed)
        if project_deadline_days > 0:
            validated.tasks = fit_tasks_to_deadline(validated.tasks, project_deadline_days)

        # --- Skill Expansion ---
        skills_graph = create_skills_graph()
        all_skills = set(validated.provided_skills)
        for task in validated.tasks:
            for skill in task.skills:
                all_skills.add(skill.name.lower())

        expanded_skills = set(all_skills)
        for skill in all_skills:
            parents, children = get_skill_relatives(skills_graph, skill)
            if parents:
                for p in parents:
                    expanded_skills.add(p)
            if children:
                for c in children:
                    expanded_skills.add(c)
        
        validated.all_skills = sorted(list(expanded_skills))
        # --- End Skill Expansion ---


        json_text = validated.model_dump_json(indent=2)
    except Exception as e:
        error_payload = {
            "provided_skills": provided_skills,
            "tasks": [],
            "all_skills": [],
            "rationale": f"Validation failed: {e}",
            "raw_response": raw,
        }

        json_text = json.dumps(error_payload, indent=2)


    return [AIMessage(content=json_text)]
