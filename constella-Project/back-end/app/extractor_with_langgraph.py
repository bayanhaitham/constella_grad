"""CV skill extractor pipeline built with LangGraph."""

from __future__ import annotations

from io import BytesIO
from typing import Any, Dict, List, Literal, TypedDict, cast
import logging
import os
import re
from time import perf_counter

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
    load_env,
    make_llm,
)


load_env()
llm = make_llm(temperature=0)
LOGGER = logging.getLogger("uvicorn.error")

SkillCategory = Literal["hard_skill", "soft_skill", "tool_tech", "language"]
SkillLevel = Literal["Junior", "Mid-Level", "Senior", "Expert", "Unknown"]

CATEGORY_LIMITS: Dict[str, int] = {
    "hard_skill": 10,
    "soft_skill": 4,
    "tool_tech": 22,
    "language": 4,
}

GENERIC_FILLER_SKILLS = {
    "data analysis",
    "problem solving",
    "leadership",
    "communication",
    "project management",
    "management",
}

VAGUE_SKILLS = {
    "programming",
    "technical skills",
    "computer skills",
    "it skills",
    "software",
    "development",
}

WEAK_SOFT_SKILLS = {
    "fast learner",
    "hard working",
    "hard worker",
    "self motivated",
    "self-motivated",
    "dedicated",
    "continuous learning",
    "proactivity",
    "proactive",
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
    "acl": "ACL",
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
    "pytorch": "PyTorch",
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
    "tensorflow": "TensorFlow",
    "tdd": "TDD",
    "typescript": "TypeScript",
    "matlab": "MATLAB",
    "nat": "NAT",
    "vlan": "VLAN",
    "yaml": "YAML",
    "socket programming": "Socket Programming",
    ".net": ".NET",
    ".net core": ".NET Core",
    "adobe xd": "Adobe XD",
    "angular": "Angular",
    "apex": "Apex",
    "asp.net": "ASP.NET",
    "asp.net core": "ASP.NET Core",
    "asp.net mvc": "ASP.NET MVC",
    "autocad": "AutoCAD",
    "bootstrap": "Bootstrap",
    "bootstrape": "Bootstrap",
    "ccna": "CCNA",
    "cisco": "Cisco",
    "css": "CSS",
    "entity framework": "Entity Framework",
    "html": "HTML",
    "jquery": "jQuery",
    "keras": "Keras",
    "laravel": "Laravel",
    "mvc framework": "ASP.NET MVC",
    "powerbi": "Power BI",
    "rest api": "REST API",
    "salesforce": "Salesforce",
    "spring boot": "Spring Boot",
    "sql server": "SQL Server",
    "vgg": "VGG",
    "visualforce": "Visualforce",
    "vue": "Vue.js",
    "vue.js": "Vue.js",
    "web api": "Web API",
    "wep api": "Web API",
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
    "acl",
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
    "nat",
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
    "vlan",
    "yaml",
    "http",
    "fuse",
    "lkms",
    "multi-threading",
    ".net",
    ".net core",
    "adobe xd",
    "angular",
    "apex",
    "asp.net",
    "asp.net core",
    "asp.net mvc",
    "autocad",
    "bootstrap",
    "ccna",
    "cisco",
    "css",
    "entity framework",
    "html",
    "jquery",
    "keras",
    "laravel",
    "powerbi",
    "rest api",
    "salesforce",
    "spring boot",
    "sql server",
    "vgg",
    "visualforce",
    "vue",
    "vue.js",
    "web api",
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

SEMANTIC_CAPABILITY_RULES = (
    {
        "name": "Frontend Development",
        "any": (
            "html",
            "css",
            "javascript",
            "typescript",
            "react",
            "angular",
            "vue",
            "bootstrap",
            "jquery",
            "ui",
            "user interface",
            "responsive design",
        ),
    },
    {
        "name": "Backend Development",
        "any": (
            "asp.net",
            "node.js",
            "express.js",
            "express",
            "nest.js",
            "fastapi",
            "django",
            "flask",
            "spring boot",
            "laravel",
            "c#",
            "java",
            "php",
            "go",
            "rest api",
            "web api",
            "server-side",
            "server side",
        ),
    },
    {
        "name": ".NET Development",
        "any": (".net", ".net core", "asp.net", "asp.net core", "asp.net mvc", "c#", "mvc", "web api"),
    },
    {
        "name": "Full-Stack Development",
        "any": ("full stack", "full-stack"),
        "all_groups": (
            (
                "html",
                "css",
                "javascript",
                "typescript",
                "react",
                "angular",
                "vue",
                "frontend",
                "front-end",
            ),
            (
                "asp.net",
                "node.js",
                "express",
                "fastapi",
                "django",
                "flask",
                "rest api",
                "web api",
                "backend",
                "back-end",
                "server-side",
            ),
        ),
    },
    {
        "name": "Web Development",
        "any": (
            "website",
            "websites",
            "web application",
            "web applications",
            "web app",
            "web apps",
            "web forms",
            "mvc",
            "api",
            "frontend",
            "backend",
            "front-end",
            "back-end",
        ),
    },
    {
        "name": "Database Management",
        "any": (
            "sql",
            "sql server",
            "postgresql",
            "mysql",
            "mongodb",
            "redis",
            "database",
            "databases",
            "data tables",
            "relationships",
            "schema",
            "orm",
            "entity framework",
            "sequelize",
            "gorm",
        ),
    },
    {
        "name": "Database Design",
        "any": (
            "created tables",
            "create tables",
            "linked tables",
            "schema design",
            "relationships between tables",
            "database design",
        ),
    },
    {
        "name": "Network Administration",
        "any": ("vlan", "acl", "nat", "cisco", "ccna", "routers", "switches", "network hardware"),
    },
    {
        "name": "Network Infrastructure",
        "any": ("network infrastructure", "routers", "switches", "network hardware", "vlan", "acl", "nat"),
    },
    {
        "name": "Technical Support",
        "any": ("user accounts", "password reset", "troubleshooting", "replacing hardware", "technical support"),
    },
    {
        "name": "Salesforce Development",
        "any": ("apex", "visualforce", "web components", "salesforce developer"),
    },
    {
        "name": "Salesforce Administration",
        "any": ("salesforce administrator", "salesforce administration", "flows", "salesforce"),
    },
    {
        "name": "Data Analysis",
        "any": ("data analysis", "statistics", "reports", "excel", "power bi", "tableau", "sql"),
    },
    {
        "name": "Business Intelligence",
        "any": ("dashboards", "power bi", "tableau", "reports", "business intelligence"),
    },
    {
        "name": "Machine Learning",
        "any": ("machine learning", "model training", "tensorflow", "pytorch", "keras", "nlp"),
    },
    {
        "name": "Deep Learning",
        "any": ("deep learning", "cnn", "neural networks", "pytorch", "keras", "tensorflow", "vgg"),
    },
    {
        "name": "Computer Vision",
        "any": ("computer vision", "image classification", "cnn", "vgg", "transfer learning"),
    },
    {
        "name": "Natural Language Processing",
        "any": ("nlp", "natural language processing"),
    },
    {
        "name": "Digital Signal Processing",
        "any": ("dsp", "signal processing", "audio", "sound", "voice recognition"),
    },
    {
        "name": "DevOps",
        "any": ("ci/cd", "docker", "kubernetes", "terraform", "linux deployment", "github actions", "pipelines"),
    },
    {
        "name": "Infrastructure Automation",
        "any": ("terraform", "infrastructure automation", "deployment pipelines", "github actions", "ci/cd"),
    },
    {
        "name": "Systems Programming",
        "any": (
            "kernel",
            "filesystem",
            "fuse",
            "linux namespaces",
            "cgroups",
            "shell",
            "socket programming",
            "process scheduling",
            "memory management",
        ),
    },
    {
        "name": "UI/UX Design",
        "any": ("figma", "adobe xd", "ui/ux", "wireframes", "prototypes", "user interface"),
    },
    {
        "name": "Graphic Design",
        "any": ("photoshop", "illustrator", "graphic design", "brand assets"),
    },
    {
        "name": "Sales",
        "any": ("sales", "leads", "real estate", "account management"),
    },
    {
        "name": "Customer Relationship Management",
        "any": ("clients", "crm", "customer relationship", "account management"),
    },
    {
        "name": "Accounting",
        "any": ("accounting", "bookkeeping", "tax", "invoices", "auditing"),
    },
    {
        "name": "Finance",
        "any": ("financial statements", "finance", "tax", "auditing"),
    },
    {
        "name": "Engineering Design",
        "any": ("autocad", "revit", "electrical", "mechanical", "plumbing", "engineering design"),
    },
    {
        "name": "Site Supervision",
        "any": ("construction", "site supervision", "site engineer"),
    },
)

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
    "business intelligence": "Business Intelligence",
    "ci cd pipelines": "DevOps",
    "computer vision": "Computer Vision",
    "customer relationship management": "Customer Relationship Management",
    "database design": "Database Design",
    "concurrent programming": "Concurrent Programming",
    "containerization": "Containerization",
    "database management": "Database Management",
    "deep learning": "Deep Learning",
    "digital signal processing": "Digital Signal Processing",
    "devops": "DevOps",
    "dot net development": ".NET Development",
    ".net development": ".NET Development",
    "engineering design": "Engineering Design",
    "finance": "Finance",
    "frontend development": "Frontend Development",
    "full stack development": "Full-Stack Development",
    "full-stack development": "Full-Stack Development",
    "graphic design": "Graphic Design",
    "infrastructure automation": "Infrastructure Automation",
    "machine learning": "Machine Learning",
    "microservices": "Microservices",
    "natural language processing": "Natural Language Processing",
    "network administration": "Network Administration",
    "network infrastructure": "Network Infrastructure",
    "performance optimization": "Performance Optimization",
    "salesforce administration": "Salesforce Administration",
    "salesforce development": "Salesforce Development",
    "site supervision": "Site Supervision",
    "software engineering": "Software Engineering",
    "systems programming": "Systems Programming",
    "technical support": "Technical Support",
    "test driven development": "Test Driven Development",
    "ui ux design": "UI/UX Design",
    "web development": "Web Development",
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


def _make_extraction_prompt() -> ChatPromptTemplate:
    system_msg = """Analyze the CV and extract a balanced skill profile for task assignment and team building.

Do not copy keywords blindly.
Do not extract every possible word.
Do not return vague skills.
Do not miss important capabilities shown by projects, responsibilities, experience, certificates, or skills.

Extract two kinds of value:
1. Capabilities: what the candidate can do.
2. Tools: what the candidate used.

Categories:
hard_skill = professional capability or domain.
tool_tech = named tool, software, framework, programming language, database, platform, protocol, certification, or technology.
soft_skill = behavioral skill proven by strong action evidence.
language = spoken human language only.

Programming languages are tool_tech, never language.

Rules:
- Use the whole CV, not only the Skills section.
- A hard skill can be inferred from evidence even if the exact name is not written.
- Keep skills useful for assigning real tasks.
- Remove vague skills like Programming, Technical Skills, Computer Skills, IT Skills, Software.
- Do not extract Java from JavaScript.
- Do not extract C from C++ unless C is separately mentioned.
- Normalize names: Powerbi -> Power BI, Bootstrape -> Bootstrap, Web Api/Wep Api -> Web API, MVC framework -> ASP.NET MVC, sql server -> SQL Server.
- If the CV shows websites or web applications, extract Web Development.
- If it shows backend frameworks, APIs, server-side work, or databases, extract Backend Development.
- If it shows Angular/React/HTML/CSS/JavaScript/TypeScript/UI work, extract Frontend Development.
- If it shows .NET, ASP.NET, C#, MVC, Web API, or .NET Core, extract .NET Development.
- If it shows tables, relationships, schema, SQL databases, or database creation, extract Database Design or Database Management.
- If it shows VLAN, ACL, NAT, Cisco, routers, switches, hardware, or user account support, extract Network Administration or Technical Support.
- If it shows CI/CD, Docker, Kubernetes, Terraform, deployment pipelines, or infrastructure automation, extract DevOps or Infrastructure Automation.
- If it shows CNN, PyTorch, Keras, VGG, image classification, model training, or transfer learning, extract Deep Learning and Computer Vision.
- If it shows DSP, signal processing, audio, sound, or voice recognition, extract Digital Signal Processing.

Balance:
For normal CVs, aim for:
hard_skill: 5-10
tool_tech: 8-20
soft_skill: 0-4
language: 0-4

For very senior/rich CVs, do not exceed:
hard_skill: 10
tool_tech: 22
soft_skill: 4
language: 4

Soft skills:
Only extract soft skills with strong action evidence such as led, managed, coordinated, presented, negotiated, interviewed, mentored, collaborated with team members, or communicated with clients/stakeholders.
Do not extract weak personality claims like fast learner, hard working, self motivated, proactive, continuous learning, dedicated.

Years:
Set years_experience above 0 only if explicit duration or dates prove it.
Otherwise use 0.0.

Skill level:
Junior = listed only, coursework, training, basic project.
Mid-Level = real project/work usage, implemented/built/designed/tested something.
Senior = ownership, architecture, production responsibility, leadership, mentoring, 4+ years.
Expert = 7+ years or recognized authority.
Unknown = mentioned but not enough context.

Every skill must include short evidence from the CV.

Before returning:
- Add missing semantic capabilities.
- Remove vague/general skills.
- Remove weak soft skills.
- Remove duplicates.
- Fix categories.
- Fix normalized names.
- Keep the result balanced.

Return only valid JSON:
{{
  "skills": [
    {{
      "name": "string",
      "category": "hard_skill|tool_tech|soft_skill|language",
      "years_experience": 0.0,
      "skill_level": "Junior|Mid-Level|Senior|Expert|Unknown",
      "evidence": "short evidence from CV"
    }}
  ]
}}"""
    return ChatPromptTemplate.from_messages([("system", system_msg), ("human", "{cv_text}")])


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


def _first_matching_marker(cv_text: str, markers: tuple[str, ...]) -> str | None:
    return next((marker for marker in markers if _contains_normalized_term(cv_text, marker)), None)


def _rule_matches(cv_text: str, rule: dict) -> str | None:
    direct_marker = _first_matching_marker(cv_text, tuple(rule.get("any", ())))
    if direct_marker:
        return direct_marker

    all_groups = rule.get("all_groups") or ()
    if all_groups:
        matched_markers = []
        for group in all_groups:
            marker = _first_matching_marker(cv_text, tuple(group))
            if not marker:
                return None
            matched_markers.append(marker)
        return matched_markers[0]

    return None


def _semantic_map_from_text(cv_text: str) -> dict:
    skills: List[dict] = []

    def add_skill(name: str, category: str, marker: str, level: str = "Mid-Level") -> None:
        skills.append(
            {
                "name": name,
                "category": category,
                "years_experience": 0.0,
                "skill_level": level,
                "level": level,
                "evidence": _find_evidence_snippet(cv_text, marker),
            }
        )

    for rule in SEMANTIC_CAPABILITY_RULES:
        marker = _rule_matches(cv_text, rule)
        if marker:
            add_skill(str(rule["name"]), "hard_skill", marker)

    return {"skills": skills}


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
    if normalized_name in VAGUE_SKILLS:
        return None
    if category == "soft_skill" and normalized_name in WEAK_SOFT_SKILLS:
        return None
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

    skills.extend(_semantic_map_from_text(cv_text)["skills"])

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
    flat.extend(_semantic_map_from_text(cv_text)["skills"])
    return _normalize_and_balance_payload({"skills": flat}, cv_text)


def extraction_node(state: GraphState):
    cv_text = state["cv_text"]
    started = perf_counter()
    prompt = _make_extraction_prompt()
    chain = prompt | llm.with_structured_output(SkillsExtraction)
    try:
        result = chain.invoke({"cv_text": cv_text})
        return {"initial_skills": _normalize_and_balance_payload(_model_to_dict(result), cv_text)}
    finally:
        LOGGER.info(
            "CV extractor timing stage=llm_extract duration_ms=%s text_chars=%s",
            round((perf_counter() - started) * 1000),
            len(cv_text),
        )


def reflection_node(state: GraphState):
    cv_text = state["cv_text"]
    initial_skills = state["initial_skills"]
    started = perf_counter()
    try:
        return {"refined_skills": _reflect_and_validate_skills(initial_skills, cv_text)}
    finally:
        LOGGER.info(
            "CV extractor timing stage=reflect_validate duration_ms=%s text_chars=%s",
            round((perf_counter() - started) * 1000),
            len(cv_text),
        )


def summary_node(state: GraphState):
    cv_text = state["cv_text"]
    refined_skills = state["refined_skills"]
    started = perf_counter()
    try:
        return {"final_summary": _summary_from_flat_payload(refined_skills, cv_text)}
    finally:
        LOGGER.info(
            "CV extractor timing stage=summarize duration_ms=%s text_chars=%s",
            round((perf_counter() - started) * 1000),
            len(cv_text),
        )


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
    started = perf_counter()
    ext = os.path.splitext(filename)[1].lower()
    page_count = None
    paragraph_count = None
    text = ""
    try:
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
                page_count = len(reader.pages)
                text = "\n".join([page.extract_text() or "" for page in reader.pages])
            except Exception as exc:
                raise RuntimeError(
                    "Could not read this PDF. It may be corrupted, encrypted, or scanned as an image. "
                    "Please export it again as PDF or upload DOCX/TXT."
                ) from exc
        elif ext in (".docx", ".doc"):
            doc = Document(BytesIO(file_bytes))
            paragraph_count = len(doc.paragraphs)
            text = "\n".join([p.text for p in doc.paragraphs])
        elif ext == ".txt":
            text = file_bytes.decode("utf-8", errors="ignore")
        else:
            raise RuntimeError("Unsupported file type. Use PDF, DOCX, or TXT.")
        return text
    finally:
        LOGGER.info(
            "CV extractor timing stage=parse_file duration_ms=%s filename=%s ext=%s file_bytes=%s text_chars=%s pages=%s paragraphs=%s",
            round((perf_counter() - started) * 1000),
            filename,
            ext or "none",
            len(file_bytes or b""),
            len(text or ""),
            page_count,
            paragraph_count,
        )


def extract_skills_from_bytes(file_bytes: bytes, filename: str) -> dict:
    total_started = perf_counter()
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
            "timing": {
                "total_ms": round((perf_counter() - total_started) * 1000),
                "text_chars": len(cv_text),
            },
        }
    payload = {
        "summary": final_state.get("final_summary", {}),
        "initial_extraction": final_state.get("initial_skills", {}),
        "refined_extraction": final_state.get("refined_skills", {}),
    }
    total_ms = round((perf_counter() - total_started) * 1000)
    payload["timing"] = {"total_ms": total_ms, "text_chars": len(cv_text)}
    LOGGER.info(
        "CV extractor timing stage=total duration_ms=%s filename=%s text_chars=%s",
        total_ms,
        filename,
        len(cv_text),
    )
    return payload
