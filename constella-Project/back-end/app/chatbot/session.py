from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import RLock
from uuid import uuid4

from app.chatbot.graph import GraphState, initial_graph_state


@dataclass
class SessionRecord:
    state: GraphState
    updated_at: datetime


class SessionManager:
    def __init__(self, ttl_minutes: int = 30) -> None:
        self.ttl = timedelta(minutes=ttl_minutes)
        self._sessions: dict[str, SessionRecord] = {}
        self._lock = RLock()

    def _session_key(self, user_id: str, session_id: str) -> str:
        return f"{user_id}:{session_id}"

    def _cleanup_locked(self) -> None:
        now = datetime.now(timezone.utc)
        expired = [
            key
            for key, record in self._sessions.items()
            if now - record.updated_at > self.ttl
        ]
        for key in expired:
            self._sessions.pop(key, None)

    def get_or_create(self, user_id: str, session_id: str | None = None) -> tuple[str, GraphState]:
        clean_session_id = str(session_id or "").strip() or uuid4().hex
        key = self._session_key(str(user_id), clean_session_id)
        with self._lock:
            self._cleanup_locked()
            record = self._sessions.get(key)
            if record is None:
                record = SessionRecord(
                    state=initial_graph_state(),
                    updated_at=datetime.now(timezone.utc),
                )
                self._sessions[key] = record
            else:
                record.updated_at = datetime.now(timezone.utc)
            return clean_session_id, record.state

    def update(self, user_id: str, session_id: str, state: GraphState) -> None:
        key = self._session_key(str(user_id), str(session_id))
        with self._lock:
            self._sessions[key] = SessionRecord(
                state=state,
                updated_at=datetime.now(timezone.utc),
            )

    def reset(self, user_id: str, session_id: str | None = None) -> None:
        with self._lock:
            if session_id:
                self._sessions.pop(self._session_key(str(user_id), str(session_id)), None)
                return
            prefix = f"{user_id}:"
            for key in list(self._sessions):
                if key.startswith(prefix):
                    self._sessions.pop(key, None)
