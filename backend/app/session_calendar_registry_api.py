"""Admin-only HTTP routes for the append-only session-calendar registry."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .auth_routes import current_user, require_admin
from .database import get_connection
from .session_calendar_registry import (
    create_calendar, get_calendar, list_calendars, record_calendar_decision,
)

router = APIRouter()


class SessionCalendarSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(min_length=1, max_length=100)
    symbol: str = Field(min_length=1, max_length=30)
    timezone: str = Field(min_length=1, max_length=100)
    weekly_sessions: list[dict]
    holidays: list[str]
    maintenance_windows: list[dict]
    effective_from: str
    effective_to: str
    source_url: str = Field(min_length=1, max_length=2048)
    retrieved_at: str


class SessionCalendarDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["VERIFY_SOURCE", "APPROVE_CALENDAR"]
    rationale: str = Field(min_length=10, max_length=2000)
    evidence_url: str = Field(min_length=1, max_length=2048)


@router.post("/admin/brain/session-calendars", status_code=201)
def submit_session_calendar(request: SessionCalendarSubmission, user=Depends(current_user)):
    require_admin(user)
    try:
        with get_connection() as connection:
            return create_calendar(connection, request.model_dump(), user["user_id"])
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/admin/brain/session-calendars")
def get_session_calendars(user=Depends(current_user)):
    require_admin(user)
    with get_connection() as connection:
        return {"calendars": list_calendars(connection)}


@router.get("/admin/brain/session-calendars/{calendar_id}")
def get_session_calendar(calendar_id: str, user=Depends(current_user)):
    require_admin(user)
    with get_connection() as connection:
        result = get_calendar(connection, calendar_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Session calendar not found.")
    return result


@router.post("/admin/brain/session-calendars/{calendar_id}/decisions", status_code=201)
def decide_session_calendar(calendar_id: str, request: SessionCalendarDecision, user=Depends(current_user)):
    require_admin(user)
    try:
        with get_connection() as connection:
            result = record_calendar_decision(
                connection, calendar_id, request.decision,
                request.rationale.strip(), request.evidence_url,
                user["user_id"],
            )
    except PermissionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if result is None:
        raise HTTPException(status_code=404, detail="Session calendar not found.")
    return result
