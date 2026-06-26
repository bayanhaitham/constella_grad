from __future__ import annotations

from typing import Any, Callable

import anyio

from app.chatbot.direct_service import ChatAccessContext, ConstellaToolService
from app.chatbot.memory import DecisionMemoryStore


class DirectToolAdapter:
    """Tool adapter that preserves the MCP tool shape used by the graph."""

    def __init__(self, name: str, handler: Callable[..., Any]) -> None:
        self.name = name
        self._handler = handler

    async def ainvoke(self, args: dict[str, Any]) -> Any:
        payload = dict(args or {})
        return await anyio.to_thread.run_sync(lambda: self._handler(**payload))


def build_direct_tools(access_context: ChatAccessContext | None = None) -> dict[str, DirectToolAdapter]:
    service = ConstellaToolService(access_context=access_context)
    memory = DecisionMemoryStore()

    def scope_limited(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "summary": (
                "For employee accounts, Tella can only answer questions about your own assigned tasks, "
                "your project context, your own alerts, and teammate task names only within projects you share."
            ),
            "scope_limited": True,
            "rows": [],
        }

    employee_scoped = bool(access_context and not access_context.is_project_manager)

    return {
        "pm.ask": DirectToolAdapter("pm.ask", service.ask_pm),
        "mcp_query": DirectToolAdapter("mcp_query", service.mcp_query),
        "create_task": DirectToolAdapter("create_task", scope_limited if employee_scoped else service.create_task),
        "search_past_decisions": DirectToolAdapter(
            "search_past_decisions",
            scope_limited if employee_scoped else memory.search,
        ),
        "skills.extract": DirectToolAdapter("skills.extract", scope_limited if employee_scoped else service.extract),
        "skills.search": DirectToolAdapter("skills.search", scope_limited if employee_scoped else service.search),
        "skills.get_gap": DirectToolAdapter("skills.get_gap", scope_limited if employee_scoped else service.get_gap),
        "skills.get_relationship_graph": DirectToolAdapter(
            "skills.get_relationship_graph",
            scope_limited if employee_scoped else service.get_relationship_graph,
        ),
        "get_pm_schema": DirectToolAdapter("get_pm_schema", service.get_schema),
    }
