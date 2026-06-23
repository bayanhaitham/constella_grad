"""CV skill extractor pipeline built with LangGraph."""

from __future__ import annotations

from io import BytesIO
from typing import Any, Dict, List, Literal, TypedDict, cast
import os
import re

from .common_imports import (
    BaseModel,
    ChatPromptTemplate,
    Document,
    END,
    Field,
    List as TList,
    PdfReader,
    StateGraph,
    TypedDict as TTypedDict,
    json as cjson,
    load_env,
    make_llm,
)


load_env()
llm = make_llm(temperature=0)

SkillCategory = Literal["hard_skill", "soft_skill", "tool_tech", "language"]
SkillLevel = Literal["Junior", "Mid-Level", "Senior", "Expert", "Unknown"]

CATEGORY_LIMITS: Dict[str, int] = {
    "hard_skill": 10,
    "soft_skill": 6,
    "tool_tech": 45,
    "language": 6,
}

GENERIC_FILLER_SKILLS = {
    "data analysis",
    "problem solving",
    "leadership",
    "communication",
    "project management",
    "management",
}

PROGRAMMING_LANGUAGES = {
    "python",
    "java",
    "javascript",
    "typescript",
    "c",
    "c++",
    "c#",
    "go",
    "golang",
    "ruby",
    "php",
    "swift",
    "kotlin",
    "scala",
    "r",
    "sql",
    "matlab",
    "dart",
    "rust",
}

CANONICAL_TOOL_NAMES = {
    "aws": "AWS",
    "ci/cd": "CI/CD",
    "c": "C",
    "c#": "C#",
    "c++": "C++",
    "docker-compose": "Docker Compose",
    "docker": "Docker",
    "express": "Express.js",
    "express.js": "Express.js",
    "fastapi": "FastAPI",
    "figma": "Figma",
    "fuse": "FUSE",
    "gin": "Gin",
    "git": "Git",
    "github": "GitHub",
    "github actions": "GitHub Actions",
    "go": "Go",
    "golang": "Go",
    "gorm": "Gorm",
    "grpc": "gRPC",
    "http": "HTTP",
    "javascript": "JavaScript",
    "jest": "Jest.js",
    "jest.js": "Jest.js",
    "kubernetes": "Kubernetes",
    "linux": "Linux",
    "lkms": "LKMs",
    "mongodb": "MongoDB",
    "mongo": "MongoDB",
    "multi-threading": "Multi-Threading",
    "nest.js": "Nest.js",
    "node.js": "Node.js",
    "node": "Node.js",
    "nosql": "NoSQL",
    "openapi": "OpenAPI",
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "python": "Python",
    "react": "React",
    "rdbms": "RDBMS",
    "redis": "Redis",
    "rest": "REST",
    "sequelize": "Sequelize.js",
    "sequelize.js": "Sequelize.js",
    "shell scripting": "Shell Scripting",
    "shell": "Shell",
    "swagger": "Swagger",
    "terraform": "Terraform",
    "tdd": "TDD",
    "typescript": "TypeScript",
    "matlab": "MATLAB",
    "yaml": "YAML",
    "socket programming": "Socket Programming",
}

HUMAN_LANGUAGES = {
    "arabic",
    "english",
    "french",
    "german",
    "spanish",
    "italian",
    "portuguese",
    "turkish",
    "hindi",
    "urdu",
    "chinese",
    "mandarin",
    "japanese",
    "korean",
    "russian",
}

COMMON_TOOLS_AND_TECH = {
    "react",
    "next.js",
    "node.js",
    "express",
    "django",
    "flask",
    "fastapi",
    "postgresql",
    "postgres",
    "mysql",
    "mongodb",
    "docker",
    "kubernetes",
    "aws",
    "azure",
    "figma",
    "photoshop",
    "illustrator",
    "excel",
    "power bi",
    "tableau",
    "git",
    "github",
    "tensorflow",
    "pytorch",
    "gin",
    "gorm",
    "grpc",
    "github actions",
    "jest",
    "jest.js",
    "mongo",
    "nest.js",
    "nosql",
    "openapi",
    "rdbms",
    "redis",
    "rest",
    "sequelize",
    "sequelize.js",
    "swagger",
    "tdd",
    "yaml",
    "http",
    "fuse",
    "lkms",
    "multi-threading",
}

HEURISTIC_HARD_SKILLS = {
    "Backend Development": ("backend", "rest-api", "rest api", "node.js", "express.js", "nest.js"),
    "Microservices": ("microservices", "grpc", "http", "production services"),
    "API Development": ("rest-api", "rest api", "apis", "grpc", "openapi", "swagger"),
    "Database Management": ("rdbms", "nosql", "database", "databases", "postgresql", "mongodb", "redis"),
    "DevOps": ("ci/cd", "deployment", "deploying", "github actions", "terraform"),
    "Containerization": ("containerization", "docker", "docker-compose", "kubernetes", "container"),
    "Test Driven Development": ("test driven development", "tdd", "unit tests", "integration tests"),
    "Software Engineering": ("software engineer", "software engineering", "reusable codebases", "software solutions"),
    "Performance Optimization": ("performance optimization", "benchmarking", "optimized"),
    "Systems Programming": ("filesystem", "kernel", "loadable kernel modules", "linux namespaces", "cgroups"),
    "Concurrent Programming": ("multi-threading", "multi threaded", "concurrent"),
}

HEURISTIC_SOFT_SKILLS = {
    "Collaboration": ("collaborative", "worked with the team", "peers", "colleagues"),
    "Proactivity": ("proactive", "sought out feedback", "actively worked"),
    "Continuous Learning": ("continuously learning", "improving my technical skills", "learn and apply"),
    "Documentation": ("documentation", "documented", "technical procedures"),
    "Communication": ("presented", "client", "clients", "customer", "comprehension"),
}

CANONICAL_HARD_SKILL_NAMES = {
    "api development": "API Development",
    "backend development": "Backend Development",
    "concurrent programming": "Concurrent Programming",
    "containerization": "Containerization",
    "database management": "Database Management",
    "devops": "DevOps",
    "microservices": "Microservices",
    "performance optimization": "Performance Optimization",
    "software engineering": "Software Engineering",
    "systems programming": "Systems Programming",
    "test driven development": "Test Driven Development",
}


class ExtractedSkill(BaseModel):
    name: str
    category: SkillCategory
    years_experience: float = 0.0
    skill_level: SkillLevel = "Unknown"
    evidence: str


class SkillsExtraction(BaseModel):
    skills: TList[ExtractedSkill] = Field(
        default_factory=list,
        description="Balanced list of extracted skills across hard_skill, soft_skill, tool_tech, and language.",
    )


class SkillsSummary(BaseModel):
    core_hard_skills: TList[ExtractedSkill] = Field(default_factory=list)
    core_soft_skills: TList[ExtractedSkill] = Field(default_factory=list)
    core_tools_and_tech: TList[ExtractedSkill] = Field(default_factory=list)
    core_languages: TList[ExtractedSkill] = Field(default_factory=list)


class GraphState(TTypedDict):
    cv_text: str
    initial_skills: dict
    refined_skills: dict
    final_summary: dict


def _model_to_dict(result: BaseModel | dict) -> dict:
    return result if isinstance(result, dict) else result.model_dump()


def _normalize_text(value: Any) -> str:
    return " ".join(
        str(value or "")
        .lower()
        .replace("-", " ")
        .replace("_", " ")
        .replace("/", " ")
        .split()
    )


def _contains_normalized_term(text: str, term: str) -> bool:
    clean_text = _normalize_text(text)
    clean_term = _normalize_text(term)
    if not clean_term:
        return False
    if len(clean_term) >= 5 and clean_term in clean_text:
        return True
    return bool(
        re.search(
            rf"(?<![a-z0-9+#]){re.escape(clean_term)}(?![a-z0-9+#])",
            clean_text,
        )
    )


def _contains_exact_normalized_term(text: str, term: str) -> bool:
    clean_text = _normalize_text(text)
    clean_term = _normalize_text(term)
    if not clean_term:
        return False
    return bool(
        re.search(
            rf"(?<![a-z0-9+#]){re.escape(clean_term)}(?![a-z0-9+#])",
            clean_text,
        )
    )


def _canonical_skill_name(name: str, category: str) -> str:
    normalized = _normalize_text(name)
    if category == "tool_tech":
        canonical_tools = {
            _normalize_text(key): value for key, value in CANONICAL_TOOL_NAMES.items()
        }
        return canonical_tools.get(normalized, name.strip())
    if category == "hard_skill":
        return CANONICAL_HARD_SKILL_NAMES.get(normalized, " ".join(part.capitalize() for part in name.strip().split()))
    if normalized in HUMAN_LANGUAGES:
        return normalized.title()
    return " ".join(part.capitalize() for part in name.strip().split())


def _find_evidence_snippet(cv_text: str, term: str) -> str:
    if not term:
        return ""
    for line in cv_text.splitlines():
        if _contains_normalized_term(line, term):
            return line.strip()[:180]
    return term


def _skill_name(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("name") or "").strip()
    return str(getattr(item, "name", "") or item or "").strip()


def _skill_category(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("category") or "").strip()
    return str(getattr(item, "category", "") or "").strip()


def _skill_evidence(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("evidence") or "").strip()
    return str(getattr(item, "evidence", "") or "").strip()


def _skill_level(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("skill_level") or item.get("level") or "Unknown").strip()
    return str(getattr(item, "skill_level", None) or getattr(item, "level", None) or "Unknown").strip()


def _years_experience(item: Any) -> float:
    try:
        if isinstance(item, dict):
            return max(0.0, float(item.get("years_experience") or 0))
        return max(0.0, float(getattr(item, "years_experience", 0) or 0))
    except Exception:
        return 0.0


def _has_duration_evidence(text: str) -> bool:
    normalized = _normalize_text(text)
    duration_terms = (
        "year",
        "years",
        "yr",
        "yrs",
        "month",
        "months",
        "since",
        "present",
        "current",
        "ongoing",
    )
    if any(term in normalized.split() for term in duration_terms):
        return True
    return any(str(year) in normalized for year in range(1990, 2031))


def _has_senior_signal(text: str) -> bool:
    normalized = _normalize_text(text)
    senior_terms = {
        "led",
        "lead",
        "leader",
        "mentored",
        "mentor",
        "managed",
        "supervised",
        "architected",
        "owned",
    }
    return bool(senior_terms & set(normalized.split()))


def _generic_soft_skill_supported(skill_name: str, evidence: str) -> bool:
    normalized_skill = _normalize_text(skill_name)
    tokens = set(_normalize_text(evidence).split())
    support_terms = {
        "leadership": {"led", "lead", "leader", "managed", "supervised", "mentored", "mentor"},
        "communication": {"presented", "presentation", "communicated", "client", "clients", "stakeholder", "stakeholders"},
        "problem solving": {"solved", "resolved", "debugged", "troubleshot", "fixed", "optimized"},
        "project management": {"planned", "coordinated", "scheduled", "managed", "delivered", "tracked"},
        "management": {"managed", "supervised", "coordinated", "oversaw"},
    }
    return bool(tokens & support_terms.get(normalized_skill, set()))


def _has_evidence(skill: dict, cv_text: str) -> bool:
    normalized_cv = _normalize_text(cv_text)
    evidence = _normalize_text(skill.get("evidence"))
    name = _normalize_text(skill.get("name"))
    if evidence and evidence in normalized_cv:
        return True
    if name and name in normalized_cv:
        return True
    if evidence:
        evidence_tokens = set(evidence.split())
        cv_tokens = set(normalized_cv.split())
        meaningful = {token for token in evidence_tokens if len(token) >= 4}
        if meaningful and len(meaningful & cv_tokens) / len(meaningful) >= 0.6:
            return True
    return False


def _canonical_category(skill: dict) -> str:
    category = str(skill.get("category") or "").strip()
    normalized_name = _normalize_text(skill.get("name"))
    if normalized_name in HUMAN_LANGUAGES:
        return "language"
    if normalized_name in PROGRAMMING_LANGUAGES:
        return "tool_tech"
    if category in CATEGORY_LIMITS:
        return category
    return "hard_skill"


def _normalize_skill_item(raw: Any, cv_text: str) -> dict | None:
    name = _skill_name(raw)
    if not name:
        return None
    category = _canonical_category({"name": name, "category": _skill_category(raw)})
    name = _canonical_skill_name(name, category)
    evidence = _skill_evidence(raw)
    level = _skill_level(raw)
    if level not in {"Junior", "Mid-Level", "Senior", "Expert", "Unknown"}:
        level = "Unknown"
    years = _years_experience(raw)

    skill = {
        "name": name,
        "category": category,
        "years_experience": round(years, 2),
        "skill_level": level,
        "level": level,
        "evidence": evidence,
    }

    if not _has_evidence(skill, cv_text):
        return None

    normalized_name = _normalize_text(name)
    if (
        normalized_name in GENERIC_FILLER_SKILLS
        and normalized_name not in _normalize_text(cv_text)
        and not (
            category == "soft_skill"
            and _generic_soft_skill_supported(name, evidence)
        )
    ):
        return None

    if years > 0 and not (_has_duration_evidence(evidence) or _has_duration_evidence(cv_text)):
        skill["years_experience"] = 0.0

    if skill["years_experience"] >= 7:
        skill["skill_level"] = skill["level"] = "Expert"
    elif skill["years_experience"] >= 4 and skill["skill_level"] in {"Junior", "Mid-Level", "Unknown"}:
        skill["skill_level"] = skill["level"] = "Senior"
    elif 1 <= skill["years_experience"] < 4 and skill["skill_level"] in {"Junior", "Unknown"}:
        skill["skill_level"] = skill["level"] = "Mid-Level"
    elif (
        skill["years_experience"] == 0
        and skill["skill_level"] == "Senior"
        and not _has_senior_signal(evidence)
    ):
        skill["skill_level"] = skill["level"] = "Mid-Level"
    elif skill["years_experience"] == 0 and skill["skill_level"] == "Expert":
        skill["skill_level"] = skill["level"] = "Unknown"

    return skill


def _skill_strength(skill: dict) -> tuple:
    category_priority = {
        "language": 0,
        "soft_skill": 1,
        "tool_tech": 2,
        "hard_skill": 3,
    }
    level_rank = {"Unknown": 0, "Junior": 1, "Mid-Level": 2, "Senior": 3, "Expert": 4}
    return (
        category_priority.get(skill.get("category"), 9),
        -float(skill.get("years_experience") or 0),
        -level_rank.get(skill.get("skill_level") or "Unknown", 0),
        str(skill.get("name") or "").lower(),
    )


def _normalize_and_balance_payload(payload: dict, cv_text: str) -> dict:
    raw_skills = payload.get("skills") if isinstance(payload, dict) else []
    if not isinstance(raw_skills, list):
        raw_skills = []

    by_key: Dict[tuple[str, str], dict] = {}
    for raw in raw_skills:
        skill = _normalize_skill_item(raw, cv_text)
        if not skill:
            continue
        key = (skill["category"], _normalize_text(skill["name"]))
        existing = by_key.get(key)
        if not existing or _skill_strength(skill) < _skill_strength(existing):
            by_key[key] = skill

    grouped: Dict[str, List[dict]] = {category: [] for category in CATEGORY_LIMITS}
    for skill in by_key.values():
        grouped.setdefault(skill["category"], []).append(skill)

    balanced: List[dict] = []
    for category, limit in CATEGORY_LIMITS.items():
        items = sorted(grouped.get(category, []), key=_skill_strength)[:limit]
        balanced.extend(items)

    return {"skills": sorted(balanced, key=lambda item: (item["category"], item["name"].lower()))}


def _summary_from_flat_payload(payload: dict, cv_text: str) -> dict:
    normalized = _normalize_and_balance_payload(payload, cv_text)
    grouped = {category: [] for category in CATEGORY_LIMITS}
    for skill in normalized["skills"]:
        grouped[skill["category"]].append(skill)
    return {
        "core_hard_skills": grouped["hard_skill"],
        "core_soft_skills": grouped["soft_skill"],
        "core_tools_and_tech": grouped["tool_tech"],
        "core_languages": grouped["language"],
    }


def _flatten_summary(summary: dict) -> List[dict]:
    category_map = {
        "core_hard_skills": "hard_skill",
        "core_soft_skills": "soft_skill",
        "core_tools_and_tech": "tool_tech",
        "core_languages": "language",
    }
    flat: List[dict] = []
    for key, category in category_map.items():
        for raw in summary.get(key, []) or []:
            if isinstance(raw, dict):
                item = dict(raw)
                item["category"] = category
                flat.append(item)
    return flat


def _is_rate_limit_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return "rate_limit" in text or "rate limit" in text or "429" in text


def _heuristic_extract_from_text(cv_text: str) -> dict:
    normalized = _normalize_text(cv_text)
    skills: List[dict] = []

    def add_skill(name: str, category: str, evidence: str, level: str = "Unknown") -> None:
        canonical = _canonical_skill_name(name, category)
        skills.append(
            {
                "name": canonical,
                "category": category,
                "years_experience": 0.0,
                "skill_level": level,
                "level": level,
                "evidence": evidence or canonical,
            }
        )

    tool_terms = PROGRAMMING_LANGUAGES | COMMON_TOOLS_AND_TECH | set(CANONICAL_TOOL_NAMES)
    for name in sorted(tool_terms, key=len, reverse=True):
        if name == "r" and not any(
            _contains_normalized_term(cv_text, marker)
            for marker in ("r programming", "r language", "rstudio")
        ):
            continue
        if name == "c" and not any(
            _contains_normalized_term(cv_text, marker)
            for marker in ("c programming", "c language")
        ):
            continue
        if name == "scala" and not _contains_exact_normalized_term(cv_text, name):
            continue
        if _contains_normalized_term(cv_text, name):
            add_skill(name, "tool_tech", _find_evidence_snippet(cv_text, name))

    for name in sorted(HUMAN_LANGUAGES):
        if _contains_normalized_term(cv_text, name):
            add_skill(name, "language", _find_evidence_snippet(cv_text, name))

    for hard_skill, markers in HEURISTIC_HARD_SKILLS.items():
        marker = next((item for item in markers if _contains_normalized_term(cv_text, item)), None)
        if marker:
            add_skill(hard_skill, "hard_skill", _find_evidence_snippet(cv_text, marker), "Mid-Level")

    soft_evidence = {
        "Leadership": ("led", "lead", "supervised", "mentored"),
        "Problem Solving": ("solved", "resolved", "debugged", "troubleshot", "optimized"),
        **HEURISTIC_SOFT_SKILLS,
    }
    tokens = set(normalized.split())
    for skill_name, markers in soft_evidence.items():
        marker = next(
            (
                item
                for item in markers
                if (
                    item in tokens
                    if " " not in item
                    else _contains_normalized_term(cv_text, item)
                )
            ),
            None,
        )
        if marker:
            add_skill(skill_name, "soft_skill", _find_evidence_snippet(cv_text, marker), "Mid-Level")

    return _summary_from_flat_payload({"skills": skills}, cv_text)


def _merge_summary_with_heuristics(summary: dict, cv_text: str) -> dict:
    flat = _flatten_summary(summary)
    heuristic = _heuristic_extract_from_text(cv_text)
    flat.extend(_flatten_summary(heuristic))
    return _summary_from_flat_payload({"skills": flat}, cv_text)


def _reflect_and_validate_skills(initial_skills: dict, cv_text: str) -> dict:
    """Reflection node core: merge sources, verify evidence, de-duplicate, and cap output."""
    flat = list(initial_skills.get("skills") or [])
    flat.extend(_flatten_summary(_heuristic_extract_from_text(cv_text)))
    return _normalize_and_balance_payload({"skills": flat}, cv_text)


def extraction_node(state: GraphState):
    cv_text = state["cv_text"]

    system_msg = """You are an expert CV skill extraction engine. Extract only skills with evidence in the CV text.

STRICT BALANCED EXTRACTION RULES:
- Extract skills across ALL four categories equally and proportionally based on what is actually in the CV.
- The four categories are: hard_skill, soft_skill, tool_tech, language.
- Do NOT over-extract from one category at the expense of others.
- Category rules:
  - hard_skill: Core technical competencies (e.g., Machine Learning, Backend Development, Civil Engineering). Maximum 10.
  - soft_skill: Interpersonal/behavioral traits explicitly evidenced by activities in the CV (e.g., "Led a team" -> Leadership, "Presented to clients" -> Communication). Maximum 6.
  - tool_tech: Specific named software, frameworks, platforms, libraries, and programming languages (e.g., Python, Java, React, PostgreSQL, Figma, Docker). Maximum 45.
  - language: Human spoken languages only (e.g., Arabic, English, French). Maximum 6.
- If a category genuinely has no evidence in the CV, return an empty list for that category. Do NOT invent skills to fill it.

STRICT EVIDENCE RULES:
- You MUST ONLY extract skills that are explicitly mentioned or directly evidenced by a short quote from the CV.
- Do not infer skills from job title, employer, industry, or generic responsibilities.
- Do NOT extract generic filler such as "Data Analysis", "Problem Solving", "Leadership", "Communication", or "Project Management" unless the CV directly supports it with a specific skill line, certification, coursework, or activity.
- If a CV says only "read reports" or "prepared reports", do NOT extract "Data Analysis".
- Every extracted skill MUST include `evidence`: a short exact quote from the CV that justifies the skill.
- If you cannot provide evidence, do not add the skill.

EXPERIENCE AND LEVEL RULES:
For every skill, attach:
- `years_experience`: float
  - Look for EXPLICIT duration mentions: "3 years of Python", "since 2019", "2018-2022".
  - If a date range is given, calculate the years: "2020-2024" = 4 years.
  - If no skill-specific duration is mentioned but the skill is used in a job role, estimate conservatively based on the employment duration.
  - If there is absolutely no evidence, return 0.
- `skill_level`: "Junior" | "Mid-Level" | "Senior" | "Expert" | "Unknown"
  - Junior: beginner, learning, coursework only, internship, less than 1 year.
  - Mid-Level: 1-3 years, used in projects, self-described as intermediate.
  - Senior: 4+ years, led projects using the skill, mentored others in it.
  - Expert: published work, certified expert, 7+ years, recognized authority.
  - Unknown: no evidence of proficiency level.
  - DO NOT default everything to Junior. If the person has 5 years of Java, use Senior.

Return JSON matching this schema:
{{
  "skills": [
    {{
      "name": "string",
      "category": "hard_skill|soft_skill|tool_tech|language",
      "years_experience": 0.0,
      "skill_level": "Junior|Mid-Level|Senior|Expert|Unknown",
      "evidence": "short exact quote from the CV"
    }}
  ]
}}"""

    prompt = ChatPromptTemplate.from_messages([("system", system_msg), ("human", "{cv_text}")])
    chain = prompt | llm.with_structured_output(SkillsExtraction)
    result = chain.invoke({"cv_text": cv_text})
    return {"initial_skills": _normalize_and_balance_payload(_model_to_dict(result), cv_text)}


def reflection_node(state: GraphState):
    cv_text = state["cv_text"]
    initial_skills = state["initial_skills"]
    return {"refined_skills": _reflect_and_validate_skills(initial_skills, cv_text)}


def summary_node(state: GraphState):
    cv_text = state["cv_text"]
    refined_skills = state["refined_skills"]
    return {"final_summary": _summary_from_flat_payload(refined_skills, cv_text)}


workflow = StateGraph(GraphState)
workflow.add_node("extract", extraction_node)
workflow.add_node("reflect", reflection_node)
workflow.add_node("summarize", summary_node)
workflow.set_entry_point("extract")
workflow.add_edge("extract", "reflect")
workflow.add_edge("reflect", "summarize")
workflow.add_edge("summarize", END)
app = workflow.compile()


def _load_cv_text_from_bytes(file_bytes: bytes, filename: str) -> str:
    ext = os.path.splitext(filename)[1].lower()
    if ext == ".pdf":
        pdf_bytes = file_bytes
        header_index = pdf_bytes.find(b"%PDF")
        if header_index > 0:
            pdf_bytes = pdf_bytes[header_index:]
        if header_index < 0:
            raise RuntimeError(
                "This file is named as a PDF, but it does not contain a valid PDF header. "
                "Please export it again as PDF or upload DOCX/TXT."
            )
        try:
            reader = PdfReader(BytesIO(pdf_bytes))
            return "\n".join([page.extract_text() or "" for page in reader.pages])
        except Exception as exc:
            raise RuntimeError(
                "Could not read this PDF. It may be corrupted, encrypted, or scanned as an image. "
                "Please export it again as PDF or upload DOCX/TXT."
            ) from exc
    if ext in (".docx", ".doc"):
        doc = Document(BytesIO(file_bytes))
        return "\n".join([p.text for p in doc.paragraphs])
    if ext == ".txt":
        return file_bytes.decode("utf-8", errors="ignore")
    raise RuntimeError("Unsupported file type. Use PDF, DOCX, or TXT.")


def extract_skills_from_bytes(file_bytes: bytes, filename: str) -> dict:
    cv_text = _load_cv_text_from_bytes(file_bytes, filename)
    if not cv_text.strip():
        raise RuntimeError("Could not extract text from the uploaded file.")

    initial_state: GraphState = {"cv_text": cv_text}  # type: ignore
    try:
        final_state = cast(dict, app.invoke(initial_state))
    except Exception as exc:
        if not _is_rate_limit_error(exc):
            raise
        fallback_summary = _heuristic_extract_from_text(cv_text)
        return {
            "summary": fallback_summary,
            "initial_extraction": {"skills": []},
            "refined_extraction": {"skills": []},
            "fallback": "rate_limited",
        }
    return {
        "summary": final_state.get("final_summary", {}),
        "initial_extraction": final_state.get("initial_skills", {}),
        "refined_extraction": final_state.get("refined_skills", {}),
    }
