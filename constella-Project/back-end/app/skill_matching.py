from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, Iterable, List

import chromadb
from chromadb.utils import embedding_functions

BACKEND_DIR = Path(__file__).resolve().parents[1]
DEFAULT_VECTOR_DB_PATH = BACKEND_DIR / "employee_db"
SKILL_COLLECTION = "skill_embeddings"


def initialize_db(path: str | Path | None = None, model_name="all-mpnet-base-v2"):
    """Initializes a persistent ChromaDB client and an embedding function."""
    db_path = str(path or DEFAULT_VECTOR_DB_PATH)
    persistent_client = chromadb.PersistentClient(path=db_path)
    embedding_function = embedding_functions.SentenceTransformerEmbeddingFunction(model_name=model_name)
    return persistent_client, embedding_function


def _clean_skill_text(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("name") or value.get("skill_name") or ""
    return " ".join(str(value or "").strip().split())


def _skill_record_id(kind: str, owner_id: Any, skill_name: str) -> str:
    normalized = skill_name.strip().lower()
    digest = hashlib.sha1(f"{kind}:{owner_id}:{normalized}".encode("utf-8")).hexdigest()
    return f"{kind}-{digest}"


def get_skill_collection(
    path: str | Path | None = None,
    model_name="all-mpnet-base-v2",
    embedding_function=None,
):
    if embedding_function is None:
        client, embedding_function = initialize_db(path=path, model_name=model_name)
    else:
        client = chromadb.PersistentClient(path=str(path or DEFAULT_VECTOR_DB_PATH))
    return client.get_or_create_collection(
        name=SKILL_COLLECTION,
        embedding_function=embedding_function,
        metadata={"hnsw:space": "cosine"},
    )


def upsert_skill_vectors(records: Iterable[Dict[str, Any]], embedding_function=None) -> int:
    """Persist skill texts in Chroma so semantic matching has reusable vectors."""
    ids: List[str] = []
    documents: List[str] = []
    metadatas: List[Dict[str, Any]] = []

    for record in records:
        skill_name = _clean_skill_text(record.get("skill_name") or record.get("name"))
        kind = str(record.get("kind") or "").strip()
        owner_id = str(record.get("owner_id") or "").strip()
        if not skill_name or not kind or not owner_id:
            continue
        ids.append(str(record.get("id") or _skill_record_id(kind, owner_id, skill_name)))
        documents.append(skill_name)
        metadatas.append(
            {
                "kind": kind,
                "owner_id": owner_id,
                "skill_name": skill_name,
                "category": str(record.get("category") or ""),
                "source": str(record.get("source") or ""),
            }
        )

    if not ids:
        return 0

    collection = get_skill_collection(embedding_function=embedding_function)
    collection.upsert(ids=ids, documents=documents, metadatas=metadatas)
    return len(ids)


def upsert_employee_skill_vectors(employee_id: Any, skills: Iterable[Any]) -> int:
    records = []
    for skill in skills or []:
        skill_name = _clean_skill_text(skill)
        if not skill_name:
            continue
        records.append(
            {
                "kind": "employee",
                "owner_id": employee_id,
                "skill_name": skill_name,
                "category": skill.get("category") if isinstance(skill, dict) else "",
                "source": "cv",
            }
        )
    return upsert_skill_vectors(records)


def upsert_task_skill_vectors(task_id: Any, skills: Iterable[Any], project_id: Any = None) -> int:
    records = []
    owner_id = f"{project_id}:{task_id}" if project_id is not None else task_id
    for skill in skills or []:
        skill_name = _clean_skill_text(skill)
        if not skill_name:
            continue
        records.append(
            {
                "kind": "task",
                "owner_id": owner_id,
                "skill_name": skill_name,
                "category": skill.get("category") if isinstance(skill, dict) else "",
                "source": "task",
            }
        )
    return upsert_skill_vectors(records)


def vector_skill_similarity_lookup(
    task_skills: List[str],
    employee_skills: List[str],
    embedding_function=None,
) -> Dict[tuple[str, str], float]:
    """Return task-skill to employee-skill cosine similarities from Chroma."""
    if not task_skills or not employee_skills:
        return {}

    collection = get_skill_collection(embedding_function=embedding_function)
    try:
        collection.delete(where={"source": "team_builder"})
    except Exception:
        pass

    records = [
        {
            "kind": "team_builder_task",
            "owner_id": "current",
            "skill_name": skill,
            "source": "team_builder",
        }
        for skill in task_skills
    ] + [
        {
            "kind": "team_builder_employee",
            "owner_id": "current",
            "skill_name": skill,
            "source": "team_builder",
        }
        for skill in employee_skills
    ]
    upsert_skill_vectors(records, embedding_function=embedding_function)

    result = collection.query(
        query_texts=task_skills,
        n_results=min(max(len(employee_skills), 1), 100),
        where={"kind": "team_builder_employee"},
        include=["documents", "distances"],
    )

    lookup: Dict[tuple[str, str], float] = {}
    documents_by_query = result.get("documents") or []
    distances_by_query = result.get("distances") or []
    employee_skill_set = {skill.lower(): skill for skill in employee_skills}
    for row_index, task_skill in enumerate(task_skills):
        documents = documents_by_query[row_index] if row_index < len(documents_by_query) else []
        distances = distances_by_query[row_index] if row_index < len(distances_by_query) else []
        for document, distance in zip(documents or [], distances or []):
            matched_skill = employee_skill_set.get(str(document or "").lower())
            if not matched_skill:
                continue
            similarity = 1.0 - float(distance or 0.0)
            lookup[(task_skill, matched_skill)] = max(0.0, min(1.0, similarity))

    return lookup
