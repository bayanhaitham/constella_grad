from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class SkillsService:
    def __init__(self, base_url: str | None = None, timeout_seconds: float = 45.0) -> None:
        self.base_url = (base_url or os.getenv("BACKEND_BASE_URL", "http://127.0.0.1:8000")).rstrip("/")
        env_timeout = os.getenv("BACKEND_TIMEOUT_SECONDS")
        if env_timeout is not None:
            try:
                timeout_seconds = float(env_timeout)
            except Exception:
                pass
        self.timeout_seconds = timeout_seconds

    def _request_json(
        self,
        path: str,
        method: str = "GET",
        query: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        query = query or {}
        qs = urllib.parse.urlencode({k: v for k, v in query.items() if v is not None}, doseq=True)

        url = f"{self.base_url}{path}"
        if qs:
            url = f"{url}?{qs}"

        data = None
        headers: dict[str, str] = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url=url, data=data, headers=headers, method=method)

        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
                payload = json.loads(raw) if raw else {}
                if not isinstance(payload, dict):
                    raise RuntimeError("Backend returned non-object JSON")
                return payload
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Backend HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Backend connection failed: {exc.reason}") from exc

    def extract(self, text: str) -> dict[str, Any]:
        return self._request_json("/skills/extract", method="POST", body={"text": text})

    def search(self, query: str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
        filters = filters or {}
        return self._request_json(
            "/skills/search",
            method="GET",
            query={
                "query": query,
                "category": filters.get("category"),
                "min_level": filters.get("min_level"),
            },
        )

    def get_gap(self, project_id: int) -> dict[str, Any]:
        return self._request_json(f"/skills/gap/{project_id}", method="GET")

    def get_relationship_graph(self, skill_id: int) -> dict[str, Any]:
        return self._request_json(f"/skills/relationship-graph/{skill_id}", method="GET")

    def ask_pm(
        self,
        question: str,
        max_rows: int = 20,
        context: str | None = None,
        last_mentioned_employee_name: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"question": question, "max_rows": max_rows}
        if context is not None:
            body["context"] = context
        if last_mentioned_employee_name is not None:
            body["last_mentioned_employee_name"] = last_mentioned_employee_name
        return self._request_json("/pm/ask", method="POST", body=body)

    def get_schema(self) -> dict[str, Any]:
        return self._request_json("/pm/schema", method="GET")

    def mcp_query(self, query: str, max_rows: int = 100) -> dict[str, Any]:
        return self._request_json(
            "/pm/query",
            method="POST",
            body={"query": query, "max_rows": max_rows},
        )

    def create_task(
        self,
        project_id: int,
        name: str,
        description: str | None = None,
        status: str = "todo",
        estimated_hours: int | None = None,
        priority: str | None = None,
        deadline: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "project_id": project_id,
            "name": name,
            "status": status,
        }
        if description is not None:
            body["description"] = description
        if estimated_hours is not None:
            body["estimated_hours"] = estimated_hours
        if priority is not None:
            body["priority"] = priority
        if deadline is not None:
            body["deadline"] = deadline
        return self._request_json("/pm/tasks", method="POST", body=body)
