from __future__ import annotations

import time
import logging
from collections import defaultdict, deque
from typing import Deque, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth_guard import get_current_user
from app.chatbot.direct_service import ChatAccessContext
from app.chatbot.graph import RuntimeContext, _init_llm, run_chat_message
from app.chatbot.session import SessionManager
from app.chatbot.tools import build_direct_tools
from app.permissions import get_current_employee, is_project_manager


router = APIRouter(tags=["Chat"])
logger = logging.getLogger(__name__)

MAX_MESSAGE_LENGTH = 500
RATE_LIMIT_COUNT = 30
RATE_LIMIT_WINDOW_SECONDS = 60

session_manager = SessionManager(ttl_minutes=30)
chat_llm = _init_llm()
_rate_limits: dict[str, Deque[float]] = defaultdict(deque)


class ChatMessageRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=MAX_MESSAGE_LENGTH)
    session_id: Optional[str] = Field(None, max_length=120)


class ChatResetRequest(BaseModel):
    session_id: Optional[str] = Field(None, max_length=120)


def _user_key(user: dict) -> str:
    raw = user.get("id") or user.get("sub") or user.get("email")
    if not raw:
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED"})
    return str(raw)


def _runtime_for_employee(employee: dict) -> RuntimeContext:
    employee_id = str(employee.get("employee_id") or employee.get("id") or "").strip()
    access_context = ChatAccessContext(
        employee_id=employee_id,
        role=str(employee.get("role") or ""),
        is_project_manager=is_project_manager(employee),
    )
    return RuntimeContext(session=None, tools=build_direct_tools(access_context), llm=chat_llm)


def _require_project_manager_chat(employee: dict) -> None:
    if not is_project_manager(employee):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "FORBIDDEN",
                "message": "Tella is available only for project managers.",
            },
        )


def _check_rate_limit(user_id: str) -> None:
    now = time.monotonic()
    window_start = now - RATE_LIMIT_WINDOW_SECONDS
    bucket = _rate_limits[user_id]
    while bucket and bucket[0] < window_start:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_COUNT:
        raise HTTPException(
            status_code=429,
            detail={
                "code": "RATE_LIMITED",
                "message": "Tella is receiving too many messages. Please wait a minute and try again.",
            },
        )
    bucket.append(now)


@router.post("/message")
async def send_chat_message(
    payload: ChatMessageRequest,
    user=Depends(get_current_user),
    current_employee=Depends(get_current_employee),
):
    _require_project_manager_chat(current_employee)
    user_id = _user_key(user)
    _check_rate_limit(user_id)

    message = payload.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Message is required.")

    session_id, state = session_manager.get_or_create(user_id, payload.session_id)
    runtime = _runtime_for_employee(current_employee)
    try:
        next_state = await run_chat_message(runtime, state, message)
    except Exception as exc:
        logger.exception("Tella chat execution failed for user_id=%s session_id=%s", user_id, session_id)
        return {
            "response": (
                "Tella could not complete that request because one of the data tools failed. "
                "Try asking it in a simpler way, or ask about projects, tasks, employees, alerts, or skills."
            ),
            "session_id": session_id,
            "debug_query": str(exc),
        }
    session_manager.update(user_id, session_id, next_state)

    response = str(next_state.get("final_response") or "").strip()
    if not response:
        response = "I could not generate a response for that request."

    result = {
        "response": response,
        "session_id": session_id,
    }
    debug_query = str(next_state.get("debug_query") or "").strip()
    if debug_query:
        result["debug_query"] = debug_query
    return result


@router.post("/reset")
async def reset_chat(
    payload: ChatResetRequest | None = None,
    user=Depends(get_current_user),
    current_employee=Depends(get_current_employee),
):
    _require_project_manager_chat(current_employee)
    user_id = _user_key(user)
    session_manager.reset(user_id, payload.session_id if payload else None)
    return {"status": "reset"}
