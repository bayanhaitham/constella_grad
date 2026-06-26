import logging
import os
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_DIR / ".env")

from app.alert_scheduler import start_alert_scheduler, stop_alert_scheduler
from app.routes import auth, chat, cv, dashboard, employees, projects, tasks

app = FastAPI(title="Constella API")

DEFAULT_FRONTEND_ORIGINS = (
    "http://localhost:3000,"
    "http://127.0.0.1:3000,"
    "http://localhost:3001,"
    "http://127.0.0.1:3001,"
    "http://localhost:3002,"
    "http://127.0.0.1:3002"
)
FRONTEND_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv("FRONTEND_URL", DEFAULT_FRONTEND_ORIGINS).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(cv.router)
app.include_router(dashboard.router)
app.include_router(projects.router)
app.include_router(tasks.router)
app.include_router(employees.router)
app.include_router(chat.router, prefix="/chat", tags=["Chat"])


@app.on_event("startup")
async def startup_event():
    auth.ensure_auth_schema()
    start_alert_scheduler()


@app.on_event("shutdown")
async def shutdown_event():
    await stop_alert_scheduler()


def _code_from_status(status_code: int) -> str:
    return {
        400: "BAD_REQUEST",
        401: "UNAUTHORIZED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        422: "VALIDATION_ERROR",
        429: "RATE_LIMITED",
    }.get(status_code, "SERVER_ERROR")


def _friendly_message(code: str, status_code: int) -> str:
    messages = {
        "BAD_REQUEST": "Invalid request.",
        "UNAUTHORIZED": "Please sign in again.",
        "FORBIDDEN": "You do not have access to this resource.",
        "NOT_FOUND": "Not found.",
        "RATE_LIMITED": "Too many requests. Please wait a few minutes and try again.",
        "CV_EXTRACTOR_RATE_LIMITED": "The AI extractor is temporarily rate-limited. Please wait a few minutes and try again.",
        "PROJECT_ANALYZER_RATE_LIMITED": "The AI project analyzer is temporarily rate-limited. Please wait a few minutes and try again.",
        "VALIDATION_ERROR": "Some fields are invalid. Please review and try again.",
        "SERVER_ERROR": "Server error. Please try again.",
    }
    return messages.get(code) or ("Invalid request." if status_code < 500 else "Server error. Please try again.")


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    debug_id = uuid4().hex
    detail = exc.detail
    if isinstance(detail, dict) and detail.get("code"):
        code = detail.get("code")
        message = detail.get("message") or _friendly_message(code, exc.status_code)
    else:
        code = _code_from_status(exc.status_code)
        if isinstance(detail, str) and detail.strip() and exc.status_code < 500:
            message = detail
        else:
            message = _friendly_message(code, exc.status_code)

    if exc.status_code >= 500:
        logger = logging.getLogger("uvicorn.error")
        cause = exc.__cause__ or exc.__context__
        if cause:
            logger.error(
                "HTTPException debugId=%s code=%s path=%s",
                debug_id,
                code,
                request.url.path,
                exc_info=cause,
            )
        else:
            logger.exception(
                "HTTPException debugId=%s code=%s path=%s",
                debug_id,
                code,
                request.url.path,
            )

    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": code, "message": message, "debugId": debug_id}},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    debug_id = uuid4().hex
    logging.getLogger("uvicorn.error").warning(
        "Validation error debugId=%s path=%s errors=%s",
        debug_id,
        request.url.path,
        exc.errors(),
    )
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Some fields are invalid. Please review and try again.",
                "debugId": debug_id,
            }
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    debug_id = uuid4().hex
    logging.getLogger("uvicorn.error").exception(
        "Unhandled error debugId=%s path=%s",
        debug_id,
        request.url.path,
    )
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "SERVER_ERROR",
                "message": "Server error. Please try again.",
                "debugId": debug_id,
            }
        },
    )

@app.get("/")
def root():
    return {"message": "Backend running 🚀"}
