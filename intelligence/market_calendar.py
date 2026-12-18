"""NSE cash/F&O market holiday dates used by the expiry-aware model.

The bundled dates are taken from NSE's published 2025 and 2026 calendars.
NIFTY_MARKET_HOLIDAYS can add dates in YYYY-MM-DD form, comma/semicolon separated.
NIFTY_MARKET_SPECIAL_TRADING_DAYS marks exceptional sessions that should count
as trading days even if they fall on a weekend or a listed holiday.

The 2027 NSE holiday calendar was not published in the source checked on
2026-12-12. Dates beyond the bundled calendar therefore remain weekday estimates.
"""
from __future__ import annotations

import os
from datetime import date

# NSE 2025 Capital Market calendar (Circular NSE/CMTR/65587, 13-Dec-2024).
# NSE 2026 calendar (Circular NSE/CMTR/71775, 12-Dec-2025), 
DEFAULT_NSE_MARKET_HOLIDAYS = (
    "2025-02-26,2025-03-14,2025-03-31,2025-04-10,2025-04-14,"
    "2025-04-18,2025-05-01,2025-08-15,2025-08-27,2025-10-02,"
    "2025-10-21,2025-10-22,2025-11-05,2025-12-25,"
    "2026-01-26,2026-03-03,2026-03-26,2026-03-31,"
    "2026-04-03,2026-04-14,2026-05-01,2026-05-28,2026-06-26,"
    "2026-09-14,2026-10-02,2026-10-20,2026-11-10,2026-11-24,2026-12-25"
)

# NSE announced special Muhurat sessions on these otherwise closed dates.
DEFAULT_NSE_SPECIAL_TRADING_DAYS = "2025-10-21,2026-11-08"

# Populate process environment defaults so desktop and embedded Android use
# the same named configuration. Explicit environment values are appended below.
os.environ.setdefault("NIFTY_MARKET_HOLIDAYS", DEFAULT_NSE_MARKET_HOLIDAYS)
os.environ.setdefault("NIFTY_MARKET_SPECIAL_TRADING_DAYS", DEFAULT_NSE_SPECIAL_TRADING_DAYS)


def _parse_dates(raw: str) -> set[date]:
    values: set[date] = set()
    for token in (raw or "").replace(";", ",").replace("\n", ",").split(","):
        token = token.strip()
        if not token:
            continue
        try:
            values.add(date.fromisoformat(token[:10]))
        except ValueError:
            # Ignore malformed optional entries; valid dates remain active.
            continue
    return values


def market_calendar() -> dict:
    """Return the effective holiday and exceptional-session date sets."""
    holidays = _parse_dates(DEFAULT_NSE_MARKET_HOLIDAYS)
    holidays.update(_parse_dates(os.environ.get("NIFTY_MARKET_HOLIDAYS", "")))
    special = _parse_dates(DEFAULT_NSE_SPECIAL_TRADING_DAYS)
    special.update(_parse_dates(os.environ.get("NIFTY_MARKET_SPECIAL_TRADING_DAYS", "")))
    holidays.difference_update(special)
    return {
        "holidays": holidays,
        "special_trading_days": special,
        "published_years": (2025, 2026),
        "source": "NSE published 2025/2026 calendars; user-configured additions",
    }
