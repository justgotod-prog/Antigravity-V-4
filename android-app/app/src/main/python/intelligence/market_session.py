"""NSE session-state helpers shared by desktop and Android backends."""
from __future__ import annotations

import os
from datetime import datetime, time as clock_time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
REGULAR_OPEN = clock_time(9, 15)
REGULAR_CLOSE = clock_time(15, 30)


def _special_hours_for(day):
    """Read optional YYYY-MM-DD=HH:MM-HH:MM entries for special sessions."""
    raw = os.environ.get("NIFTY_SPECIAL_SESSION_HOURS", "")
    for item in raw.replace("\n", ";").split(";"):
        if "=" not in item:
            continue
        date_text, hours = item.strip().split("=", 1)
        if date_text.strip() != day.isoformat() or "-" not in hours:
            continue
        start_text, end_text = hours.split("-", 1)
        try:
            start = clock_time.fromisoformat(start_text.strip())
            end = clock_time.fromisoformat(end_text.strip())
            return start, end
        except ValueError:
            continue
    return None


def market_session_status(now=None):
    """Return a truthful NSE session state; never assume a Muhurat schedule."""
    now = now or datetime.now(IST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=IST)
    now = now.astimezone(IST)
    day = now.date()
    from .market_calendar import market_calendar
    calendar = market_calendar()
    holidays = calendar["holidays"]
    specials = calendar["special_trading_days"]

    if day in specials:
        hours = _special_hours_for(day)
        if hours is None:
            return {
                "state": "SPECIAL_SESSION_SCHEDULE_REQUIRED", "is_open": False,
                "date": day.isoformat(), "time": now.strftime("%H:%M:%S"),
                "message": "Special NSE trading day; session hours are not configured.",
                "holiday": False, "special_session": True,
            }
        start, end = hours
        opened = start <= now.time() <= end
        return {
            "state": "OPEN" if opened else "SPECIAL_SESSION_CLOSED", "is_open": opened,
            "date": day.isoformat(), "time": now.strftime("%H:%M:%S"),
            "message": "NSE special trading session live" if opened else f"NSE special session · {start:%H:%M}–{end:%H:%M}",
            "holiday": False, "special_session": True,
            "session_start": start.isoformat(), "session_end": end.isoformat(),
        }

    if day.weekday() >= 5:
        state, message = "WEEKEND", f"NSE market closed · weekend · {day.isoformat()}"
    elif day in holidays:
        state, message = "HOLIDAY", f"NSE market closed · trading holiday · {day.isoformat()}"
    elif now.time() < REGULAR_OPEN:
        state, message = "PRE_OPEN", "NSE trading day · market opens at 09:15 IST"
    elif now.time() <= REGULAR_CLOSE:
        state, message = "OPEN", "NSE market open · regular session"
    else:
        state, message = "POST_CLOSE", "NSE market closed · regular session ended"
    return {
        "state": state, "is_open": state == "OPEN", "date": day.isoformat(),
        "time": now.strftime("%H:%M:%S"), "message": message,
        "holiday": day in holidays, "special_session": False,
        "session_start": REGULAR_OPEN.isoformat(), "session_end": REGULAR_CLOSE.isoformat(),
    }
