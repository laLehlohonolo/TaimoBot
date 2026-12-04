"""Validation and readiness assessment for broker session calendars.

Calendar submissions are evidence records only. This module never enables
trading or applies a calendar to execution.
"""
from datetime import date, datetime, time
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SESSION_CALENDARS = {}


def _parse_date(value, field):
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field} must be a valid ISO date.") from error


def _parse_time(value, field):
    try:
        parsed = time.fromisoformat(str(value))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field} must be a valid 24-hour time.") from error
    if parsed.tzinfo is not None:
        raise ValueError(f"{field} must be a local wall-clock time.")
    return parsed


def _parse_aware_datetime(value, field):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field} must be a valid ISO timestamp.") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone.")
    return parsed


def validate_session_calendar_record(record):
    if not isinstance(record, dict):
        raise ValueError("Session calendar must be an object.")

    provider = str(record.get("provider", "")).strip()
    symbol = str(record.get("symbol", "")).strip().upper()
    timezone = str(record.get("timezone", "")).strip()
    if not provider or len(provider) > 100:
        raise ValueError("Provider is required and must be at most 100 characters.")
    if not symbol or len(symbol) > 30:
        raise ValueError("A valid instrument symbol is required.")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError("Timezone must be a valid IANA timezone.") from error

    sessions = record.get("weekly_sessions")
    if not isinstance(sessions, list) or not sessions:
        raise ValueError("weekly_sessions must be a non-empty list.")

    occupied = {day: [] for day in range(7)}
    normalized_sessions = []
    for session in sessions:
        if not isinstance(session, dict):
            raise ValueError("Each weekly session must be an object.")
        weekday = session.get("weekday")
        if isinstance(weekday, bool) or not isinstance(weekday, int) or weekday not in range(7):
            raise ValueError("weekday must be an integer from 0 to 6.")
        start = _parse_time(session.get("start"), "Session start")
        end = _parse_time(session.get("end"), "Session end")
        start_min = start.hour * 60 + start.minute
        end_min = end.hour * 60 + end.minute
        if start_min == end_min:
            raise ValueError("Session start and end cannot be equal.")
        normalized_sessions.append({
            "weekday": weekday,
            "start": start.strftime("%H:%M"),
            "end": end.strftime("%H:%M"),
        })
        finish = end_min if end_min > start_min else end_min + 1440
        occupied[weekday].append((start_min, min(finish, 1440)))
        if finish > 1440:
            occupied[(weekday + 1) % 7].append((0, finish - 1440))

    for intervals in occupied.values():
        intervals.sort()
        for previous, current in zip(intervals, intervals[1:]):
            if current[0] < previous[1]:
                raise ValueError("Weekly sessions cannot overlap.")

    holidays = record.get("holidays", [])
    if not isinstance(holidays, list):
        raise ValueError("holidays must be a list.")
    normalized_holidays = sorted({_parse_date(item, "Holiday").isoformat() for item in holidays})

    maintenance = record.get("maintenance_windows", [])
    if not isinstance(maintenance, list):
        raise ValueError("maintenance_windows must be a list.")
    normalized_maintenance = []
    for window in maintenance:
        if not isinstance(window, dict):
            raise ValueError("Each maintenance window must be an object.")
        start = _parse_aware_datetime(window.get("start"), "Maintenance start")
        end = _parse_aware_datetime(window.get("end"), "Maintenance end")
        if end <= start:
            raise ValueError("Maintenance window end must follow its start.")
        normalized_maintenance.append({
            "start": start.isoformat(),
            "end": end.isoformat(),
        })

    effective_from = _parse_date(record.get("effective_from"), "effective_from")
    effective_to = _parse_date(record.get("effective_to"), "effective_to")
    if effective_to < effective_from:
        raise ValueError("effective_to cannot precede effective_from.")

    source_url = str(record.get("source_url", "")).strip()
    parsed_url = urlparse(source_url)
    if parsed_url.scheme != "https" or not parsed_url.netloc:
        raise ValueError("source_url must be an HTTPS URL.")
    retrieved_at = _parse_aware_datetime(record.get("retrieved_at"), "retrieved_at")

    version = record.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("version must be a positive integer.")

    # Verification and approval flags are deliberately server-controlled.
    return {
        "provider": provider,
        "symbol": symbol,
        "timezone": timezone,
        "weekly_sessions": normalized_sessions,
        "holidays": normalized_holidays,
        "maintenance_windows": normalized_maintenance,
        "effective_from": effective_from.isoformat(),
        "effective_to": effective_to.isoformat(),
        "source_url": source_url,
        "retrieved_at": retrieved_at.isoformat(),
        "submitted_by": "admin-review-pending",
        "version": version,
        "status": "PENDING_SOURCE_VERIFICATION",
        "source_verified": False,
        "admin_reviewed": False,
        "session_calendar_applied": False,
        "session_adjusted_coverage_available": False,
        "backtest_eligible": False,
        "execution_eligible": False,
    }


def assess_session_calendar_readiness(symbol, record=None):
    normalized_symbol = str(symbol).strip().upper()
    base = {
        "symbol": normalized_symbol,
        "session_calendar_id": None,
        "session_adjusted_coverage_available": False,
        "backtest_eligible": False,
        "execution_eligible": False,
    }
    if record is None:
        base["status"] = "NOT_CONFIGURED"
        return base

    if (
        record.get("status") == "APPROVED"
        and record.get("source_verified") is True
        and record.get("admin_reviewed") is True
    ):
        base["status"] = "APPROVED_PENDING_INTEGRATION_REVIEW"
        base["session_calendar_id"] = record.get("calendar_id")
    else:
        base["status"] = "PENDING_VERIFICATION"
    return base
