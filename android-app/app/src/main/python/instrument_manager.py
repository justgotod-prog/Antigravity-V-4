"""Load and filter Upstox's public NSE instrument master safely.

The BOD master is a public static file (not an authenticated Upstox API call).
Only NSE NIFTY CE/PE contracts are exposed to the option-chain subscription layer.
"""
from __future__ import annotations

import gzip
import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger("nifty-live.instrument-master")

MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
CACHE_FILE = Path(os.environ.get("NIFTY_DATA_DIR", str(Path(__file__).parent / "data"))) / "NSE.json.gz"
IST = ZoneInfo("Asia/Kolkata")
CACHE_MAX_AGE = 20 * 60 * 60
DOWNLOAD_TIMEOUT = (8, 20)
DOWNLOAD_RETRY_SECONDS = 5 * 60
_NIFTY_UNDERLYING = "NSE_INDEX|Nifty 50"
_OPTION_TYPES = {"CE", "PE"}


class InstrumentMaster:
    def __init__(self):
        self._lock = threading.Lock()
        self._rows: list[dict] = []
        self._total_records = 0
        # This is the source data's timestamp, not the time a stale fallback was read.
        self._loaded_at = 0.0
        self._next_download_retry_at = 0.0

    @staticmethod
    def _expiry_date(value):
        """Normalize Upstox expiry values to YYYY-MM-DD in Indian market time."""
        if value is None or isinstance(value, bool):
            return ""
        try:
            if isinstance(value, (int, float)):
                timestamp = float(value)
                if not math.isfinite(timestamp) or timestamp <= 0:
                    return ""
                return datetime.fromtimestamp(timestamp / 1000.0, tz=timezone.utc).astimezone(IST).date().isoformat()

            text = str(value).strip()
            if not text:
                return ""
            if text.isdigit() and len(text) >= 12:
                return datetime.fromtimestamp(int(text) / 1000.0, tz=timezone.utc).astimezone(IST).date().isoformat()
            return datetime.fromisoformat(text[:10]).date().isoformat()
        except (ValueError, TypeError, OverflowError, OSError):
            log.warning("Ignoring invalid instrument expiry: %r", value)
            return ""

    @staticmethod
    def _decode_master(raw):
        """Decode gzip/plain JSON and reject incomplete or unrelated payloads."""
        if not raw:
            raise ValueError("Downloaded NSE instrument master is empty")
        decoded = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
        records = json.loads(decoded.decode("utf-8"))
        if not isinstance(records, list) or not records:
            raise ValueError("Unexpected NSE instrument master format: expected a non-empty JSON list")
        if not all(isinstance(row, dict) for row in records):
            raise ValueError("NSE instrument master contains a non-object record")
        has_nifty_options = any(
            row.get("underlying_key") == _NIFTY_UNDERLYING
            and row.get("segment") == "NSE_FO"
            and row.get("instrument_type") in _OPTION_TYPES
            for row in records
        )
        if not has_nifty_options:
            raise ValueError("NSE instrument master contains no recognizable NIFTY option contracts")
        return records

    def _download_and_decode(self):
        """Download, validate once, then atomically replace the on-disk cache."""
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        response = requests.get(
            MASTER_URL,
            timeout=DOWNLOAD_TIMEOUT,
            headers={"User-Agent": "NiftyLiveOptionChain/1.0", "Accept": "application/gzip, application/json"},
        )
        response.raise_for_status()
        raw = response.content
        records = self._decode_master(raw)  # Never replace a working cache with an invalid response.

        temp_file = CACHE_FILE.with_name(CACHE_FILE.name + f".{os.getpid()}.tmp")
        try:
            temp_file.write_bytes(raw)
            temp_file.replace(CACHE_FILE)
        finally:
            try:
                temp_file.unlink(missing_ok=True)
            except OSError:
                log.warning("Could not remove temporary instrument cache file: %s", temp_file)
        log.info("Downloaded and cached NSE instrument master: %d bytes", len(raw))
        return raw, records

    def _download_master(self):
        """Download, validate, then atomically replace the on-disk cache."""
        raw, _ = self._download_and_decode()
        return raw

    def load(self, force=False):
        """Load memory/disk cache, retry stale-cache downloads every five minutes."""
        with self._lock:
            now = time.time()
            memory_age = now - self._loaded_at if self._loaded_at else float("inf")
            if self._rows and not force and memory_age < CACHE_MAX_AGE:
                return self._total_records or len(self._rows)

            # A stale fallback remains usable, but does not masquerade as fresh.
            if self._rows and not force and now < self._next_download_retry_at:
                return self._total_records or len(self._rows)

            cache_exists = CACHE_FILE.is_file()
            cache_mtime = 0.0
            if cache_exists:
                try:
                    cache_mtime = CACHE_FILE.stat().st_mtime
                except OSError:
                    cache_exists = False

            cache_fresh = cache_exists and now - cache_mtime < CACHE_MAX_AGE
            if cache_fresh and not force:
                try:
                    records = self._decode_master(CACHE_FILE.read_bytes())
                    self._total_records = len(records)
                    self._rows = [row for row in records if self._is_nifty_option(row)]
                    self._loaded_at = cache_mtime
                    self._next_download_retry_at = 0.0
                    log.info("Loaded %d NIFTY option rows from fresh disk cache (%d total)", len(self._rows), self._total_records)
                    return self._total_records
                except Exception:
                    log.exception("Fresh NSE instrument cache is invalid; attempting download")

            try:
                _, records = self._download_and_decode()
                self._total_records = len(records)
                self._rows = [row for row in records if self._is_nifty_option(row)]
                self._loaded_at = time.time()
                self._next_download_retry_at = 0.0
                log.info("Loaded %d NIFTY option rows (%d total)", len(self._rows), self._total_records)
                return self._total_records
            except Exception:
                log.exception("Could not refresh the public NSE instrument master")
                self._next_download_retry_at = time.time() + DOWNLOAD_RETRY_SECONDS
                if cache_exists:
                    try:
                        fallback_raw = CACHE_FILE.read_bytes()
                        records = self._decode_master(fallback_raw)
                        self._total_records = len(records)
                        self._rows = [row for row in records if self._is_nifty_option(row)]
                        self._loaded_at = cache_mtime or CACHE_FILE.stat().st_mtime
                        log.warning(
                            "Using stale NSE instrument cache; next download retry in %d seconds",
                            DOWNLOAD_RETRY_SECONDS,
                        )
                        return self._total_records
                    except Exception:
                        log.exception("Existing NSE instrument cache is unusable")
                if self._rows:
                    # Retain the last known-good in-memory copy if disk cache is unavailable.
                    log.warning("Retaining %d previously loaded instrument rows", len(self._rows))
                    return self._total_records or len(self._rows)
                raise

    @staticmethod
    def _is_nifty_option(row):
        return (
            isinstance(row, dict)
            and row.get("underlying_key") == _NIFTY_UNDERLYING
            and row.get("segment") == "NSE_FO"
            and row.get("instrument_type") in _OPTION_TYPES
        )

    def expiries(self):
        """Return sorted, valid expiry dates for NIFTY CE/PE contracts."""
        self.load()
        with self._lock:
            rows = list(self._rows)
        out = {
            expiry
            for row in rows
            if self._is_nifty_option(row)
            for expiry in [self._expiry_date(row.get("expiry"))]
            if expiry
        }
        result = sorted(out)
        log.info("Found %d NIFTY option expiry dates in instrument master", len(result))
        return result

    def contracts_for_expiries(self, expiries):
        """Return unique, valid NIFTY CE/PE contracts for the requested expiries."""
        self.load()
        with self._lock:
            rows = list(self._rows)
        if isinstance(expiries, (str, bytes)):
            expiries = [expiries]
        wanted = {self._expiry_date(value) for value in (expiries or [])}
        wanted.discard("")
        result = []
        seen_keys = set()

        for row in rows:
            if not self._is_nifty_option(row):
                continue
            expiry = self._expiry_date(row.get("expiry"))
            if expiry not in wanted:
                continue
            key = row.get("instrument_key")
            strike = row.get("strike_price")
            if not key or strike is None:
                continue
            try:
                strike_price = float(strike)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(strike_price) or strike_price <= 0:
                continue
            key = str(key).strip()
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            instrument_type = row.get("instrument_type")
            weekly = row.get("weekly")
            result.append({
                "instrument_key": key,
                "expiry": expiry,
                "strike_price": strike_price,
                "instrument_type": instrument_type,
                "trading_symbol": row.get("trading_symbol", "") or "",
                "lot_size": row.get("lot_size"),
                "expiry_type": "WEEKLY" if weekly is True else "MONTHLY" if weekly is False else None,
            })

        log.info("Built %d NIFTY option contracts for expiries: %s", len(result), sorted(wanted))
        return result


instrument_master = InstrumentMaster()
