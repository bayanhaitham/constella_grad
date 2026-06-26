from __future__ import annotations

from typing import Any, Callable

import anyio

from app.chatbot.direct_service import ConstellaToolService
from app.chatbot.memory import DecisionMemoryStore


class DirectToolAdapter:
    """Tool adapter that preserves the MCP tool shape used by the graph."""

    def __init__(self, name: str, handler: Callable[..., Any]) -> None:
        self.name = name
        self._handler = handler

    async def ainvoke(self, args: dict[str, Any]) -> Any:
        payload = dict(args or {})
        return await anyio.to_thread.run_sync(lambda: self._handler(**payload))


def build_direct_tools() -> dict[str, DirectToolAdapter]:
    service = ConstellaToolService()
    memory = DecisionMemoryStore()

    return {
        "pm.ask": DirectToolAdapter("pm.ask", service.ask_pm),
        "mcp_query": DirectToolAdapter("mcp_query", service.mcp_query),
        "create_task": DirectToolAdapter("create_task", service.create_task),
        "search_past_decisions": DirectToolAdapter("search_past_decisions", memory.search),
        "skills.extract": DirectToolAdapter("skills.extract", service.extract),
        "skills.search": DirectToolAdapter("skills.search", service.search),
        "skills.get_gap": DirectToolAdapter("skills.get_gap", service.get_gap),
        "skills.get_relationship_graph": DirectToolAdapter(
            "skills.get_relationship_graph",
            service.get_relationship_graph,
        ),
        "get_pm_schema": DirectToolAdapter("get_pm_schema", service.get_schema),
    }
