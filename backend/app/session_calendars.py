"""Session-calendar validation and fail-closed readiness assessment."""
from datetime import date, datetime, time
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SESSION_CALENDARS = {}

def _date(value, field):
    try: parsed = date.fromisoformat(str(value))
    except (TypeError, ValueError): raise ValueError(f"{field} must be a valid ISO date.")
    if parsed.isoformat() != value: raise ValueError(f"{field} must be a valid ISO date.")
    return parsed

def _time(value, field):
    try: parsed = time.fromisoformat(str(value))
    except (TypeError, ValueError): raise ValueError(f"{field} must use HH:MM time.")
    if parsed.second or parsed.microsecond or parsed.tzinfo: raise ValueError(f"{field} must use HH:MM time.")
    return parsed.hour * 60 + parsed.minute

def _aware(value, field):
    try: parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError): raise ValueError(f"{field} must be a valid ISO timestamp.")
    if parsed.tzinfo is None or parsed.utcoffset() is None: raise ValueError(f"{field} must include a timezone.")
    return parsed

def validate_session_calendar_record(record):
    if not isinstance(record, dict): raise ValueError("Calendar record must be an object.")
    required = ("provider","symbol","timezone","weekly_sessions","holidays","maintenance_windows","effective_from","effective_to","source_url","retrieved_at")
    for field in required:
        if field not in record: raise ValueError(f"{field} is required.")
    provider, symbol = str(record["provider"]).strip(), str(record["symbol"]).strip().upper()
    if not provider or len(provider)>120: raise ValueError("provider must contain 1 to 120 characters.")
    if not symbol or len(symbol)>30: raise ValueError("symbol must contain 1 to 30 characters.")
    try: ZoneInfo(str(record["timezone"]))
    except (ZoneInfoNotFoundError, TypeError, ValueError): raise ValueError("timezone must be a valid IANA timezone.")
    sessions=record["weekly_sessions"]
    if not isinstance(sessions,list) or not sessions: raise ValueError("weekly_sessions must be a non-empty list.")
    normalized, intervals=[],[]
    week=7*1440
    for item in sessions:
        if not isinstance(item,dict): raise ValueError("Each weekly session must be an object.")
        day=item.get("weekday")
        if isinstance(day,bool) or not isinstance(day,int) or not 0<=day<=6: raise ValueError("weekday must be an integer from 0 to 6.")
        start,end=_time(item.get("start"),"session start"),_time(item.get("end"),"session end")
        if start==end: raise ValueError("Session start and end cannot be equal.")
        normalized.append({"weekday":day,"start":item["start"],"end":item["end"]})
        begin=day*1440+start; finish=day*1440+end
        if finish<=begin: finish+=1440
        intervals.append((begin,finish))
        if finish>week: intervals.append((begin-week,finish-week))
    ordered=sorted(intervals)
    for prev,current in zip(ordered,ordered[1:]):
        if current[0]<prev[1]: raise ValueError("Weekly sessions cannot overlap.")
    if not isinstance(record["holidays"],list): raise ValueError("holidays must be a list.")
    holidays=[_date(x,"holiday").isoformat() for x in record["holidays"]]
    if not isinstance(record["maintenance_windows"],list): raise ValueError("maintenance_windows must be a list.")
    windows=[]
    for item in record["maintenance_windows"]:
        if not isinstance(item,dict): raise ValueError("Each maintenance window must be an object.")
        start,end=_aware(item.get("start"),"maintenance start"),_aware(item.get("end"),"maintenance end")
        if end<=start: raise ValueError("Maintenance window end must follow its start.")
        windows.append({"start":start.isoformat(),"end":end.isoformat()})
    first,last=_date(record["effective_from"],"effective_from"),_date(record["effective_to"],"effective_to")
    if last<first: raise ValueError("effective_to cannot precede effective_from.")
    source=str(record["source_url"]).strip(); parsed=urlparse(source)
    if parsed.scheme!="https" or not parsed.netloc: raise ValueError("source_url must be an HTTPS URL.")
    retrieved=_aware(record["retrieved_at"],"retrieved_at")
    version=record.get("version",1)
    if isinstance(version,bool) or not isinstance(version,int) or version<1: raise ValueError("version must be a positive integer.")
    return {"provider":provider,"symbol":symbol,"timezone":str(record["timezone"]),
      "weekly_sessions":normalized,"holidays":holidays,"maintenance_windows":windows,
      "effective_from":first.isoformat(),"effective_to":last.isoformat(),"source_url":source,
      "retrieved_at":retrieved.isoformat(),"submitted_by":str(record.get("submitted_by","admin-review-pending")),
      "version":version,"status":"PENDING_SOURCE_VERIFICATION","source_verified":False,
      "admin_reviewed":False,"session_calendar_applied":False,
      "session_adjusted_coverage_available":False,"backtest_eligible":False,"execution_eligible":False}

def assess_session_calendar_readiness(symbol, calendar=None):
    normalized=str(symbol).strip().upper()
    if calendar is None: calendar=SESSION_CALENDARS.get(normalized)
    if calendar is None:
        return {"symbol":normalized,"status":"NOT_CONFIGURED","session_calendar_id":None,
          "session_adjusted_coverage_available":False,"backtest_eligible":False,"execution_eligible":False}
    if calendar.get("status")!="APPROVED" or not calendar.get("source_verified") or not calendar.get("admin_reviewed"):
        return {"symbol":normalized,"status":"PENDING_VERIFICATION","session_calendar_id":None,
          "session_adjusted_coverage_available":False,"backtest_eligible":False,"execution_eligible":False}
    return {"symbol":normalized,"status":"APPROVED_PENDING_INTEGRATION_REVIEW",
      "session_calendar_id":calendar.get("calendar_id"),"session_adjusted_coverage_available":False,
      "backtest_eligible":False,"execution_eligible":False}
