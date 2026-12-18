from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

log = logging.getLogger("nifty-intelligence")

SLOTS = ("e1", "e2", "e3")
MINIMUM_HISTORY_TRADING_DAYS = 365


class IntelligenceStore:
    """Separate SQLite store for timestamped, per-expiry market observations."""

    def __init__(self, db_path: str | None = None):
        default_dir = Path(os.environ.get("NIFTY_INTELLIGENCE_DIR", "intelligence_database"))
        self.db_path = Path(db_path) if db_path else default_dir / "nifty_intelligence.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=20000")
        return conn

    @contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _json_safe(value):
        if isinstance(value, dict):
            return {str(k): IntelligenceStore._json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [IntelligenceStore._json_safe(v) for v in value]
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value

    def _initialize(self):
        with self._lock, self._connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS market_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    snapshot_id TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    observed_minute INTEGER NOT NULL,
                    expiry_slot TEXT NOT NULL CHECK(expiry_slot IN ('e1','e2','e3')),
                    expiry_date TEXT NOT NULL,
                    spot REAL,
                    prev_close REAL,
                    nifty_change REAL,
                    nifty_change_pct REAL,
                    day_open REAL,
                    day_high REAL,
                    day_low REAL,
                    pct_diff REAL,
                    total_investment REAL,
                    pcr REAL,
                    max_pain REAL,
                    atm_strike REAL,
                    atm_call_ltp REAL,
                    atm_put_ltp REAL,
                    contracts_total INTEGER NOT NULL DEFAULT 0,
                    contracts_with_ticks INTEGER NOT NULL DEFAULT 0,
                    completeness REAL NOT NULL DEFAULT 0,
                    is_usable INTEGER NOT NULL DEFAULT 0,
                    quality_flags_json TEXT NOT NULL DEFAULT '[]',
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(observed_minute, expiry_slot, expiry_date)
                );
                CREATE INDEX IF NOT EXISTS idx_snapshots_time
                    ON market_snapshots(observed_minute DESC);
                CREATE INDEX IF NOT EXISTS idx_snapshots_expiry_time
                    ON market_snapshots(expiry_slot, expiry_date, observed_minute DESC);
                CREATE TABLE IF NOT EXISTS collector_runs (
                    id INTEGER PRIMARY KEY CHECK(id=1),
                    started_at TEXT,
                    last_attempt_at TEXT,
                    last_success_at TEXT,
                    last_error TEXT,
                    total_snapshots INTEGER NOT NULL DEFAULT 0
                );
                INSERT OR IGNORE INTO collector_runs(id) VALUES(1);
            """)

    @staticmethod
    def assess_quality(data: dict) -> tuple[float, bool, list[str]]:
        flags = []
        total = int(data.get("contracts_total") or 0)
        ticked = int(data.get("contracts_with_ticks") or 0)
        completeness = min(1.0, ticked / total) if total > 0 else 0.0
        if not data.get("expiry"):
            flags.append("missing_expiry")
        if data.get("spot") is None:
            flags.append("missing_spot")
        if total <= 0:
            flags.append("no_contracts")
        if ticked <= 0:
            flags.append("no_contract_ticks")
        elif completeness < 0.90:
            flags.append("partial_contract_coverage")
        if data.get("pcr") is None or data.get("pct_diff") is None or data.get("total_investment") is None:
            flags.append("missing_calculated_metric")
        usable = bool(data.get("expiry") and data.get("spot") is not None and ticked > 0 and completeness >= 0.90)
        return completeness, usable, flags

    def save_minute(self, snapshots: dict[str, dict], observed_at: datetime | None = None) -> int:
        observed_at = observed_at or datetime.now().astimezone()
        observed_iso = observed_at.isoformat()
        observed_minute = int(observed_at.timestamp()) // 60
        snapshot_id = uuid.uuid4().hex
        now_iso = datetime.now(timezone.utc).isoformat()
        rows = []
        for slot in SLOTS:
            data = snapshots.get(slot)
            if not data or not data.get("expiry"):
                continue
            data = self._json_safe(data)
            completeness, usable, flags = self.assess_quality(data)
            rows.append((
                snapshot_id, observed_iso, observed_minute, slot, str(data.get("expiry"))[:10],
                data.get("spot"), data.get("prev_close"), data.get("nifty_change"),
                data.get("nifty_change_pct"), data.get("open"), data.get("high"), data.get("low"),
                data.get("pct_diff"), data.get("total_investment"), data.get("pcr"),
                data.get("max_pain"), data.get("atm_strike"), data.get("atm_call_ltp"),
                data.get("atm_put_ltp"), int(data.get("contracts_total") or 0),
                int(data.get("contracts_with_ticks") or 0), completeness, int(usable),
                json.dumps(flags, separators=(",", ":")),
                json.dumps(data, separators=(",", ":"), allow_nan=False), now_iso,
            ))
        if not rows:
            return 0
        with self._lock, self._connection() as conn:
            before = conn.total_changes
            conn.executemany("""
                INSERT OR IGNORE INTO market_snapshots (
                    snapshot_id, observed_at, observed_minute, expiry_slot, expiry_date,
                    spot, prev_close, nifty_change, nifty_change_pct, day_open, day_high, day_low,
                    pct_diff, total_investment, pcr, max_pain, atm_strike, atm_call_ltp, atm_put_ltp,
                    contracts_total, contracts_with_ticks, completeness, is_usable,
                    quality_flags_json, payload_json, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, rows)
            inserted = conn.total_changes - before
            conn.execute("""
                UPDATE collector_runs SET last_attempt_at=?, last_success_at=?, last_error=NULL,
                    total_snapshots=total_snapshots+? WHERE id=1
            """, (observed_iso, observed_iso, inserted))
            return inserted

    def mark_attempt(self, error: str | None = None):
        with self._lock, self._connection() as conn:
            conn.execute("UPDATE collector_runs SET last_attempt_at=?, last_error=? WHERE id=1",
                         (datetime.now(timezone.utc).isoformat(), error))

    def mark_started(self):
        with self._lock, self._connection() as conn:
            conn.execute("UPDATE collector_runs SET started_at=? WHERE id=1",
                         (datetime.now(timezone.utc).isoformat(),))

    def status(self) -> dict:
        with self._lock, self._connection() as conn:
            run = dict(conn.execute("SELECT * FROM collector_runs WHERE id=1").fetchone())
            count = conn.execute("SELECT COUNT(*) FROM market_snapshots").fetchone()[0]
            retention = conn.execute("""
                SELECT COUNT(DISTINCT substr(observed_at, 1, 10)) AS trading_days,
                       MIN(substr(observed_at, 1, 10)) AS oldest_date,
                       MAX(substr(observed_at, 1, 10)) AS newest_date
                FROM market_snapshots
            """).fetchone()
            latest = conn.execute("""
                SELECT observed_at, expiry_slot, expiry_date, is_usable, completeness
                FROM market_snapshots ORDER BY observed_minute DESC, expiry_slot LIMIT 3
            """).fetchall()
            return {
                "database": str(self.db_path),
                "snapshot_rows": count,
                "collector": run,
                "latest_snapshots": [dict(x) for x in latest],
                "history_retention": {
                    "minimum_trading_days": MINIMUM_HISTORY_TRADING_DAYS,
                    "stored_trading_days": int(retention["trading_days"] or 0),
                    "oldest_date": retention["oldest_date"],
                    "newest_date": retention["newest_date"],
                    "meets_minimum": int(retention["trading_days"] or 0) >= MINIMUM_HISTORY_TRADING_DAYS,
                    "policy": "retain_indefinitely_no_automatic_deletion",
                    "automatic_deletion_enabled": False,
                },
            }

    def recent(self, limit: int = 180, slot: str | None = None) -> list[dict]:
        limit = max(1, min(int(limit), 2000))
        query = "SELECT * FROM market_snapshots"
        params: list = []
        if slot in SLOTS:
            query += " WHERE expiry_slot=?"
            params.append(slot)
        query += " ORDER BY observed_minute DESC, expiry_slot LIMIT ?"
        params.append(limit)
        with self._lock, self._connection() as conn:
            result = []
            for row in conn.execute(query, params).fetchall():
                item = dict(row)
                item["quality_flags"] = json.loads(item.pop("quality_flags_json"))
                item["data"] = json.loads(item.pop("payload_json"))
                result.append(item)
            return result


class MinuteCollector:
    """Captures one aligned minute snapshot without making any broker/API calls."""

    def __init__(self, store: IntelligenceStore, snapshot_provider: Callable[[], dict]):
        self.store = store
        self.snapshot_provider = snapshot_provider
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self.store.mark_started()
            self._thread = threading.Thread(target=self._run, name="nifty-intelligence-collector", daemon=True)
            self._thread.start()

    def _run(self):
        while True:
            now = time.time()
            time.sleep(max(0.5, 60 - (now % 60)))
            try:
                snapshots = self.snapshot_provider()
                inserted = self.store.save_minute(snapshots)
                if inserted:
                    log.info("Intelligence collector stored %d expiry snapshots", inserted)
                else:
                    self.store.mark_attempt("No selected expiry snapshots available")
            except Exception as exc:
                log.exception("Intelligence snapshot collection failed")
                self.store.mark_attempt(str(exc)[:1000])
