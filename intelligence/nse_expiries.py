"""NSE-first NIFTY expiry discovery with a public instrument-master fallback."""
from __future__ import annotations

from datetime import datetime
import requests

NSE_HOME = "https://www.nseindia.com/option-chain"
NSE_EXPIRY_API = "https://www.nseindia.com/api/option-chain-contract-info?symbol=NIFTY"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": NSE_HOME,
}


def _normalise(value):
    text = str(value or "").strip()
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d-%B-%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def fetch_nse_nifty_expiries(timeout=8):
    """Fetch NSE's published NIFTY expiryDates; return [] on block/unavailable."""
    session = requests.Session()
    session.headers.update(HEADERS)
    try:
        warm = session.get(NSE_HOME, timeout=timeout)
        warm.raise_for_status()
        response = session.get(NSE_EXPIRY_API, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
        raw = payload.get("expiryDates") or payload.get("expiry_dates") or []
        values = sorted({d for d in (_normalise(x) for x in raw) if d})
        return values
    except (requests.RequestException, ValueError, TypeError, OSError):
        return []
    finally:
        session.close()
