from __future__ import annotations

import os
from typing import Any


class DecisionMemoryStore:
    """Small ChromaDB-backed store with in-memory fallback."""

    def __init__(self) -> None:
        self._fallback_docs: list[dict[str, str]] = [
            {
                "id": "seed-1",
                "text": "Prefer querying the live PM database for task status updates before using memory.",
                "source": "policy",
            },
            {
                "id": "seed-2",
                "text": "When task blockers are requested, include dependency and alert context.",
                "source": "playbook",
            },
        ]
        self._collection = None
        self._ready = False
        self._init_chroma()

    def _init_chroma(self) -> None:
        try:
            import chromadb  # type: ignore
        except Exception:
            self._ready = False
            return

        persist_path = os.getenv("CHROMA_PERSIST_DIR", ".chroma")
        client = chromadb.PersistentClient(path=persist_path)
        self._collection = client.get_or_create_collection(name="pm_decisions")
        ids = [doc["id"] for doc in self._fallback_docs]
        docs = [doc["text"] for doc in self._fallback_docs]
        metas = [{"source": doc["source"]} for doc in self._fallback_docs]
        try:
            self._collection.upsert(ids=ids, documents=docs, metadatas=metas)
        except Exception:
            pass
        self._ready = True

    def search(self, query: str, k: int = 5) -> dict[str, Any]:
        k = max(1, min(k, 20))
        if self._ready and self._collection is not None:
            result = self._collection.query(query_texts=[query], n_results=k)
            docs = (result.get("documents") or [[]])[0]
            metas = (result.get("metadatas") or [[]])[0]
            rows = []
            for idx, doc in enumerate(docs):
                rows.append(
                    {
                        "text": doc,
                        "source": (metas[idx] or {}).get("source", "unknown") if idx < len(metas) else "unknown",
                    }
                )
            return {"query": query, "results": rows, "backend": "chromadb"}

        # Fallback lexical match for local development.
        query_terms = {t for t in query.lower().split() if t}
        scored: list[tuple[int, dict[str, str]]] = []
        for item in self._fallback_docs:
            text_terms = set(item["text"].lower().split())
            score = len(query_terms.intersection(text_terms))
            scored.append((score, item))
        scored.sort(key=lambda x: x[0], reverse=True)
        rows = [
            {"text": item["text"], "source": item["source"]}
            for score, item in scored[:k]
            if score > 0
        ]
        return {"query": query, "results": rows, "backend": "fallback"}

