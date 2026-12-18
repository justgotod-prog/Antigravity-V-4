from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SLOTS = ("e1", "e2", "e3")
# Nine-element model schema: eight predictors plus intercept. E3 TI weight is
# implied by 100% - E1 weight - E2 weight, avoiding a redundant weight column.
FEATURE_NAMES = (
    "aggregate_score", "absolute_score", "nifty_change_scaled",
    "e1_signed_signal", "e2_signed_signal", "e3_signed_signal",
    "e1_ti_weight", "e2_ti_weight", "intercept",
)
FEATURE_COUNT = len(FEATURE_NAMES)
MIN_TRAINING_SAMPLES = 65  # 70/30 split: 45 training rows + 20 validation rows.
MIN_VALIDATION_SAMPLES = 20


def _now():
    return datetime.now(timezone.utc).isoformat()


def _finite(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _ist(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(IST).strftime("%Y-%m-%d %I:%M:%S %p IST")
    except Exception:
        return value


class DailyForecastEngine:
    """Fresh, daily target-based forecast store and live outcome monitor.

    It deliberately uses a separate SQLite database and never opens the legacy
    prediction_history / prediction_models tables.
    """

    def __init__(self, db_path=None, target_points=40):
        root = Path(os.environ.get("NIFTY_DAILY_AI_DIR", "daily_ai_database"))
        self.db_path = Path(db_path) if db_path else root / "nifty_daily_forecasts.sqlite3"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.target_points = max(1.0, min(500.0, float(target_points)))
        self.last_trigger = None
        self.last_trigger_date = None
        self._initialize()

    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=20)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=20000")
        return conn

    @contextmanager
    def _connection(self):
        """Yield a SQLite connection and always close it after the transaction.

        sqlite3.Connection's built-in context manager only commits or rolls
        back; it does not close the handle. Keep connection ownership here so
        every engine operation releases file handles on success and failure.
        """
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _initialize(self):
        with self._connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
              CREATE TABLE IF NOT EXISTS daily_forecasts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                forecast_id TEXT UNIQUE NOT NULL,
                session_date TEXT NOT NULL,
                generated_at_utc TEXT NOT NULL,
                generated_at_ist TEXT NOT NULL,
                direction TEXT NOT NULL,
                status TEXT NOT NULL,
                reference_spot REAL NOT NULL,
                nifty_change_at_generation REAL,
                target_points REAL NOT NULL,
                target_spot REAL NOT NULL,
                opposite_target_spot REAL NOT NULL,
                confidence REAL,
                regime TEXT,
                reason TEXT,
                feature_json TEXT NOT NULL,
                expiry_json TEXT NOT NULL,
                option_json TEXT NOT NULL,
                current_spot REAL,
                current_option_ltp REAL,
                current_option_quote_utc TEXT,
                outcome_option_ltp REAL,
                outcome_option_quote_utc TEXT,
                max_favourable REAL NOT NULL DEFAULT 0,
                max_adverse REAL NOT NULL DEFAULT 0,
                outcome_spot REAL,
                outcome_at_utc TEXT,
                outcome_at_ist TEXT,
                outcome TEXT,
                time_to_target_seconds INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
              );
              CREATE INDEX IF NOT EXISTS idx_daily_forecasts_session ON daily_forecasts(session_date, id DESC);
              CREATE INDEX IF NOT EXISTS idx_daily_forecasts_status ON daily_forecasts(status);
              CREATE TABLE IF NOT EXISTS daily_ai_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS daily_ai_model (
                id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL,
                coefficients_json TEXT NOT NULL, trained_at TEXT NOT NULL,
                training_samples INTEGER NOT NULL, validation_samples INTEGER NOT NULL,
                validation_accuracy REAL, baseline_accuracy REAL, calibration_json TEXT NOT NULL DEFAULT '[]', promoted INTEGER NOT NULL
              );
              CREATE TABLE IF NOT EXISTS daily_ai_model_versions (
                version INTEGER PRIMARY KEY, coefficients_json TEXT NOT NULL, trained_at TEXT NOT NULL,
                training_samples INTEGER NOT NULL, validation_samples INTEGER NOT NULL,
                validation_accuracy REAL NOT NULL, baseline_accuracy REAL NOT NULL,
                calibration_json TEXT NOT NULL, validation_strategy TEXT NOT NULL,
                promoted INTEGER NOT NULL DEFAULT 1
              );
            """)
            forecast_columns = {r[1] for r in conn.execute("PRAGMA table_info(daily_forecasts)")}
            for name, sql_type in (("current_option_quote_utc", "TEXT"), ("outcome_option_ltp", "REAL"),
                                   ("outcome_option_quote_utc", "TEXT")):
                if name not in forecast_columns:
                    conn.execute(f"ALTER TABLE daily_forecasts ADD COLUMN {name} {sql_type}")
            model_columns = {r[1] for r in conn.execute("PRAGMA table_info(daily_ai_model)")}
            if "calibration_json" not in model_columns:
                conn.execute("ALTER TABLE daily_ai_model ADD COLUMN calibration_json TEXT NOT NULL DEFAULT '[]'")
            conn.execute("INSERT OR IGNORE INTO daily_ai_settings(key,value) VALUES('target_points','40')")
            row = conn.execute("SELECT value FROM daily_ai_settings WHERE key='target_points'").fetchone()
            self.target_points = float(row[0])

    def configure(self, target_points):
        value = _finite(target_points)
        if value is None or value < 1 or value > 500:
            raise ValueError("Target points must be between 1 and 500.")
        with self.lock, self._connection() as conn:
            conn.execute("UPDATE daily_ai_settings SET value=? WHERE key='target_points'", (str(value),))
        self.target_points = value
        return self.status()

    @staticmethod
    def _expiry_features(snapshots):
        values = {}
        total = 0.0
        for slot in SLOTS:
            row = snapshots.get(slot) or {}
            ti = _finite(row.get("total_investment"))
            if ti is None or ti <= 0:
                return None, f"{slot.upper()} Total Investment is missing or invalid."
            values[slot] = {"total_investment": ti, "pct_diff": _finite(row.get("pct_diff")),
                            "pcr": _finite(row.get("pcr")), "max_pain": _finite(row.get("max_pain")),
                            "expiry": row.get("expiry"), "atm_strike": _finite(row.get("atm_strike")),
                            "atm_call_ltp": _finite(row.get("atm_call_ltp")),
                            "atm_put_ltp": _finite(row.get("atm_put_ltp")),
                            "timestamp": row.get("timestamp")}
            total += ti
        if total <= 0:
            return None, "Total Investment sum must be positive."
        for slot in SLOTS:
            values[slot]["weight_pct"] = values[slot]["total_investment"] / total * 100.0
        return values, None

    @staticmethod
    def _feature_vector(score, nifty_change, contributions, expiry_weights):
        """Canonical nine-value feature vector shared by training and inference."""
        return [
            float(score),
            abs(float(score)),
            float(nifty_change or 0) / 100.0,
            float((contributions.get("e1") or {}).get("signed_signal") or 0),
            float((contributions.get("e2") or {}).get("signed_signal") or 0),
            float((contributions.get("e3") or {}).get("signed_signal") or 0),
            float(expiry_weights.get("e1") or 0) / 100.0,
            float(expiry_weights.get("e2") or 0) / 100.0,
            1.0,
        ]

    def _calibrated_confidence(self, score, nifty_change, contributions, expiries, conn=None):
        """Return empirical validation-bin success rate only for a compatible promoted model."""
        try:
            if conn is not None:
                row = conn.execute("SELECT coefficients_json,calibration_json FROM daily_ai_model WHERE id=1 AND promoted=1").fetchone()
            else:
                with self._connection() as temp_conn:
                    row = temp_conn.execute("SELECT coefficients_json,calibration_json FROM daily_ai_model WHERE id=1 AND promoted=1").fetchone()
            if not row:
                return None
            coeff = json.loads(row["coefficients_json"])
            if not isinstance(coeff, list) or len(coeff) != FEATURE_COUNT:
                return None  # Do not use legacy/incompatible coefficient layouts.
            bins = json.loads(row["calibration_json"] or "[]")
            weights = {slot: expiries[slot]["weight_pct"] for slot in SLOTS}
            x = self._feature_vector(score, nifty_change, contributions, weights)
            z = max(-30.0, min(30.0, sum(a*b for a,b in zip(coeff,x))))
            predicted = 1.0 / (1.0 + math.exp(-z))
            usable = [b for b in bins if int(b.get("count",0)) >= 4]
            if not usable:
                return None
            nearest = min(usable, key=lambda b: abs(float(b["center"]) - predicted))
            return max(0.0, min(1.0, float(nearest["success_rate"])))
        except Exception:
            return None

    def evaluate_signal(self, snapshots, conn=None):
        expiries, error = self._expiry_features(snapshots)
        if error:
            return {"direction": "NO TRADE", "reason": error, "expiry": expiries}
        for slot in SLOTS:
            age = _finite((snapshots.get(slot) or {}).get("spot_age_seconds"))
            if age is not None and age > 15:
                return {"direction": "NO TRADE", "reason": f"{slot.upper()} NIFTY spot observation is stale ({age:.1f}s).", "expiry": expiries}
            if (snapshots.get(slot) or {}).get("spot_age_seconds") is None and "spot_age_seconds" in (snapshots.get(slot) or {}):
                return {"direction": "NO TRADE", "reason": f"{slot.upper()} NIFTY spot timestamp is unavailable.", "expiry": expiries}
        spots = [_finite((snapshots.get(s) or {}).get("spot")) for s in SLOTS]
        spots = [x for x in spots if x is not None and x > 0]
        if not spots:
            return {"direction": "NO TRADE", "reason": "Live NIFTY spot is unavailable.", "expiry": expiries}
        spot = spots[0]
        if any(abs(x - spot) > 2.0 for x in spots):
            return {"direction": "NO TRADE", "reason": "Expiry snapshots do not agree on the live NIFTY spot.", "expiry": expiries}
        # Transparent bootstrap signal. Expiry contributions are signed separately,
        # then weighted by live Total Investment. This is a starting model, not a
        # claimed statistically trained model; completed outcomes feed validation.
        contributions = {}
        for slot in SLOTS:
            row = expiries[slot]
            pdiff = row["pct_diff"]
            pcr = row["pcr"]
            pain = row["max_pain"]
            if pdiff is None or pcr is None or pain is None:
                return {"direction": "NO TRADE", "reason": f"{slot.upper()} directional inputs are incomplete.", "expiry": expiries}
            pct_component = math.tanh(pdiff / 50.0)
            pcr_component = math.tanh((pcr - 1.0) / 0.30)
            pain_component = math.tanh((pain - spot) / 100.0)
            signed = 0.45 * pct_component + 0.30 * pcr_component + 0.25 * pain_component
            contributions[slot] = {"pct_diff_component": pct_component, "pcr_component": pcr_component,
                                   "max_pain_component": pain_component, "signed_signal": signed,
                                   "weighted_contribution": signed * row["weight_pct"] / 100.0}
        score = sum(x["weighted_contribution"] for x in contributions.values())
        # Require directional agreement from at least two expiries and a material aggregate score.
        positive = sum(1 for x in contributions.values() if x["signed_signal"] >= 0.10)
        negative = sum(1 for x in contributions.values() if x["signed_signal"] <= -0.10)
        if score >= 0.16 and positive >= 2:
            direction = "UP"
        elif score <= -0.16 and negative >= 2:
            direction = "DOWN"
        else:
            direction = "NO TRADE"
        regime = "SIDEWAYS"
        change = _finite((snapshots.get("e1") or {}).get("nifty_change")) or 0.0
        if score >= 0.16 and change > 0:
            regime = "TRENDING_UP"
        elif score <= -0.16 and change < 0:
            regime = "TRENDING_DOWN"
        nifty_change = _finite((snapshots.get("e1") or {}).get("nifty_change"))
        confidence = self._calibrated_confidence(score, nifty_change, contributions, expiries, conn=conn) if conn is not None else self._calibrated_confidence(score, nifty_change, contributions, expiries)
        observed_regime = regime
        confidence_suppressed = direction != "NO TRADE" and confidence is not None and confidence < 0.55
        if confidence_suppressed:
            direction = "NO TRADE"
            # Keep the stored regime consistent with the suppressed decision;
            # expose the underlying market regime separately for diagnostics.
            regime = "NO_TRADE"
        reason = (f"Weighted expiry signal {score:+.3f}; E1/E2/E3 directional agreement "
                  f"{positive} bullish / {negative} bearish. Live Total-Investment weights used.")
        if confidence is not None:
            reason += f" Validation-calibrated target-hit likelihood: {confidence*100:.1f}%."
        if confidence_suppressed:
            reason += (f" Direction suppressed to NO TRADE because calibrated confidence "
                       f"{confidence*100:.1f}% is below the 55.0% minimum; "
                       f"underlying market regime was {observed_regime}.")
        return {"direction": direction, "score": score, "reason": reason, "regime": regime,
                "observed_regime": observed_regime, "expiry": expiries,
                "contributions": contributions, "spot": spot,
                "nifty_change": nifty_change, "confidence": confidence}

    def _active(self, conn):
        row = conn.execute("SELECT * FROM daily_forecasts WHERE status='ACTIVE' ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def has_active(self):
        with self.lock, self._connection() as conn:
            return self._active(conn) is not None

    def _expire_stale_previous_day(self, conn, active, today):
        if not active or active.get("session_date") == today:
            return False
        spot = _finite(active.get("current_spot"))
        if spot is None:
            spot = float(active["reference_spot"])
        now = datetime.now(timezone.utc)
        conn.execute("""UPDATE daily_forecasts SET status='EXPIRED — TARGET NOT ACHIEVED',
          outcome='EXPIRED — TARGET NOT ACHIEVED', outcome_spot=?, outcome_at_utc=?, outcome_at_ist=?,
          outcome_option_ltp=COALESCE(outcome_option_ltp, current_option_ltp),
          outcome_option_quote_utc=COALESCE(outcome_option_quote_utc, current_option_quote_utc),
          updated_at=? WHERE id=?""",
          (spot, now.isoformat(), _ist(now.isoformat()), now.isoformat(), active["id"]))
        self._learn(conn)
        return True

    def generate(self, snapshots, option_quote_provider=None, source="manual", conn=None):
        signal = self.evaluate_signal(snapshots, conn=conn)
        if signal["direction"] == "NO TRADE":
            return {"status": "no_trade", "direction": "NO TRADE", "reason": signal["reason"]}
        spot = signal["spot"]
        e1 = signal["expiry"]["e1"]
        strike = e1["atm_strike"]
        option_type = "CE" if signal["direction"] == "UP" else "PE"
        ltp_key = "atm_call_ltp" if option_type == "CE" else "atm_put_ltp"
        option_ltp = e1.get(ltp_key)
        quote = None
        if option_quote_provider and strike is not None:
            quote = option_quote_provider(e1.get("expiry"), strike, option_type)
            if quote and _finite(quote.get("age_seconds")) is not None and float(quote.get("age_seconds")) <= 30:
                option_ltp = _finite(quote.get("ltp"))
                option_key = quote.get("instrument_key")
            else:
                option_ltp = None
                option_key = None
        else:
            option_key = None
        if strike is None or option_ltp is None or option_ltp <= 0 or (option_quote_provider and not option_key):
            return {"status": "no_trade", "direction": "NO TRADE", "reason": "Valid E1 ATM option contract quote is unavailable."}
        now = datetime.now(timezone.utc)
        now_ist = now.astimezone(IST)
        target = self.target_points
        forecast_id = "NF-" + now_ist.strftime("%Y%m%d-") + uuid.uuid4().hex[:8].upper()
        feature = {"score": signal["score"], "contributions": signal["contributions"],
                   "nifty_change": signal["nifty_change"],
                   "expiry_weights": {slot: signal["expiry"][slot]["weight_pct"] for slot in SLOTS},
                   "expiry_total_investment": {slot: signal["expiry"][slot]["total_investment"] for slot in SLOTS},
                   "source": source}
        option = {"expiry": e1.get("expiry"), "strike": strike, "option_type": option_type,
                  "instrument_key": option_key, "ltp_at_generation": option_ltp,
                  "quote_at_utc": (quote or {}).get("timestamp_utc") or now.isoformat(),
                  "quote_at_ist": _ist((quote or {}).get("timestamp_utc") or now.isoformat())}
        with self.lock, self._connection() as conn:
            active = self._active(conn)
            if active and not self._expire_stale_previous_day(conn, active, now_ist.date().isoformat()):
                return {"status": "active_exists", "forecast": self._serialize(active)}
            conn.execute("""INSERT INTO daily_forecasts
              (forecast_id,session_date,generated_at_utc,generated_at_ist,direction,status,
               reference_spot,nifty_change_at_generation,target_points,target_spot,opposite_target_spot,
               confidence,regime,reason,feature_json,expiry_json,option_json,current_spot,current_option_ltp,
               created_at,updated_at)
              VALUES(?,?,?,?,?,'ACTIVE',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (forecast_id, now_ist.date().isoformat(), now.isoformat(), _ist(now.isoformat()),
               signal["direction"], spot, signal["nifty_change"], target,
               spot + target if signal["direction"] == "UP" else spot - target,
               spot - target if signal["direction"] == "UP" else spot + target,
               signal.get("confidence"), signal["regime"], signal["reason"], json.dumps(feature), json.dumps(signal["expiry"]),
               json.dumps(option), spot, option_ltp, now.isoformat(), now.isoformat()))
            row = conn.execute("SELECT * FROM daily_forecasts WHERE forecast_id=?", (forecast_id,)).fetchone()
            return {"status": "created", "forecast": self._serialize(dict(row))}

    def on_market_update(self, snapshots, option_quote_provider=None, market_open=True):
        if not snapshots:
            return None
        spot = _finite((snapshots.get("e1") or {}).get("spot"))
        if spot is None:
            return None
        today = datetime.now(IST).date().isoformat()
        with self.lock, self._connection() as conn:
            if self.last_trigger_date != today:
                self.last_trigger = None
                self.last_trigger_date = today
            active = self._active(conn)
            if active:
                if self._expire_stale_previous_day(conn, active, today):
                    active = None
                else:
                    self._update_active(conn, active, snapshots, spot, option_quote_provider, market_open)
                    return {"event": "updated"}
            if not market_open:
                return None
            signal = self.evaluate_signal(snapshots, conn=conn)
            if signal.get("direction") == "NO TRADE":
                return None
            movement_bucket = round(spot / max(1.0, self.target_points * 1.5))
            signature = (signal.get("direction"), round(signal.get("score", 0), 1), movement_bucket)
            if signature == self.last_trigger:
                return None
            # Serialize this previous-forecast read with all other engine DB access.
            # The connection context closes the handle; the RLock also coordinates
            # concurrent market-update callbacks on different feed threads.
            previous = conn.execute("SELECT direction,reference_spot,feature_json,generated_at_utc FROM daily_forecasts WHERE session_date=? ORDER BY id DESC LIMIT 1",
                                    (today,)).fetchone()
            if previous and previous["direction"] == signal.get("direction") and abs(spot-float(previous["reference_spot"])) < self.target_points*1.5:
                try:
                    old_score = float(json.loads(previous["feature_json"]).get("score", 0))
                    if abs(float(signal.get("score", 0))-old_score) < 0.15:
                        return None
                except Exception:
                    pass
            result = self.generate(snapshots, option_quote_provider, source="automatic", conn=conn)
            if result.get("status") == "created":
                self.last_trigger = signature
                return {"event": "generated", "forecast": result["forecast"]}
            return None

    def _update_active(self, conn, row, snapshots, spot, option_quote_provider, market_open):
        if market_open:
            age = _finite((snapshots.get("e1") or {}).get("spot_age_seconds"))
            if age is None or age > 15:
                return
        ref = float(row["reference_spot"])
        direction = row["direction"]
        favourable = max(float(row["max_favourable"] or 0), (spot - ref) if direction == "UP" else (ref - spot))
        adverse = max(float(row["max_adverse"] or 0), (ref - spot) if direction == "UP" else (spot - ref))
        option = json.loads(row["option_json"] or "{}")
        option_ltp = None
        option_quote_utc = None
        if option_quote_provider and option.get("instrument_key"):
            quote = option_quote_provider(option.get("expiry"), option.get("strike"), option.get("option_type"), option.get("instrument_key"))
            if quote and _finite(quote.get("age_seconds")) is not None and float(quote.get("age_seconds")) <= 30:
                option_ltp = _finite(quote.get("ltp"))
                option_quote_utc = quote.get("timestamp_utc")
        outcome = None
        if direction == "UP":
            if spot >= float(row["target_spot"]): outcome = "TARGET ACHIEVED"
            elif spot <= float(row["opposite_target_spot"]): outcome = "WRONG DIRECTION"
        else:
            if spot <= float(row["target_spot"]): outcome = "TARGET ACHIEVED"
            elif spot >= float(row["opposite_target_spot"]): outcome = "WRONG DIRECTION"
        if not market_open and not outcome:
            outcome = "EXPIRED — TARGET NOT ACHIEVED"
        now = datetime.now(timezone.utc)
        event_time = now
        if outcome and market_open:
            raw_spot_time = (snapshots.get("e1") or {}).get("spot_timestamp_utc")
            if raw_spot_time:
                try:
                    event_time = datetime.fromisoformat(str(raw_spot_time).replace("Z", "+00:00"))
                    if event_time.tzinfo is None:
                        event_time = event_time.replace(tzinfo=timezone.utc)
                    event_time = event_time.astimezone(timezone.utc)
                except (TypeError, ValueError):
                    event_time = now
        status = outcome or "ACTIVE"
        if not outcome:
            prev_spot = _finite(row.get("current_spot"))
            prev_opt = _finite(row.get("current_option_ltp"))
            prev_fav = float(row.get("max_favourable") or 0)
            prev_adv = float(row.get("max_adverse") or 0)
            if (prev_spot is not None and abs(spot - prev_spot) < 0.005
                    and (option_ltp is None or (prev_opt is not None and abs(option_ltp - prev_opt) < 0.005))
                    and abs(favourable - prev_fav) < 0.005 and abs(adverse - prev_adv) < 0.005):
                return
        seconds = max(0, int((event_time - datetime.fromisoformat(row["generated_at_utc"])).total_seconds())) if outcome == "TARGET ACHIEVED" else None
        conn.execute("""UPDATE daily_forecasts SET current_spot=?,current_option_ltp=COALESCE(?,current_option_ltp),
          current_option_quote_utc=COALESCE(?,current_option_quote_utc),
          outcome_option_ltp=CASE WHEN ? IS NOT NULL THEN COALESCE(?,current_option_ltp) ELSE outcome_option_ltp END,
          outcome_option_quote_utc=CASE WHEN ? IS NOT NULL THEN COALESCE(?,current_option_quote_utc) ELSE outcome_option_quote_utc END,
          max_favourable=?,max_adverse=?,status=?,outcome=?,outcome_spot=CASE WHEN ? IS NOT NULL THEN ? ELSE outcome_spot END,
          outcome_at_utc=CASE WHEN ? IS NOT NULL THEN ? ELSE outcome_at_utc END,
          outcome_at_ist=CASE WHEN ? IS NOT NULL THEN ? ELSE outcome_at_ist END,
          time_to_target_seconds=COALESCE(?,time_to_target_seconds),updated_at=? WHERE id=?""",
          (spot, option_ltp, option_quote_utc, outcome, option_ltp, outcome, option_quote_utc,
           favourable, adverse, status, outcome, outcome, spot,
           outcome, event_time.isoformat(), outcome, _ist(event_time.isoformat()), seconds, now.isoformat(), row["id"]))
        if outcome:
            self._learn(conn)

    def close_active(self, snapshots, option_quote_provider=None):
        spot = _finite((snapshots.get("e1") or {}).get("spot"))
        now = datetime.now(timezone.utc)
        with self.lock, self._connection() as conn:
            row = self._active(conn)
            if not row:
                return {"status": "no_active_forecast"}
            ref = float(row["reference_spot"])
            direction = row["direction"]
            option = json.loads(row["option_json"] or "{}")
            option_quote = None
            if option_quote_provider and option.get("instrument_key"):
                option_quote = option_quote_provider(option.get("expiry"), option.get("strike"), option.get("option_type"), option.get("instrument_key"))
            close_ltp = _finite(option_quote.get("ltp")) if option_quote and _finite(option_quote.get("age_seconds")) is not None and float(option_quote.get("age_seconds")) <= 30 else None
            close_quote_time = option_quote.get("timestamp_utc") if close_ltp is not None else None
            favourable = max(float(row["max_favourable"] or 0), ((spot or ref) - ref) if direction == "UP" else (ref - (spot or ref)))
            adverse = max(float(row["max_adverse"] or 0), (ref - (spot or ref)) if direction == "UP" else ((spot or ref) - ref))
            conn.execute("""UPDATE daily_forecasts SET status='MANUALLY CLOSED',outcome='MANUALLY CLOSED',
              outcome_spot=?,outcome_at_utc=?,outcome_at_ist=?,current_spot=?,max_favourable=?,max_adverse=?,
              current_option_ltp=COALESCE(?,current_option_ltp),current_option_quote_utc=COALESCE(?,current_option_quote_utc),
              outcome_option_ltp=COALESCE(?,current_option_ltp),outcome_option_quote_utc=COALESCE(?,current_option_quote_utc),
              updated_at=? WHERE id=?""",
              (spot, now.isoformat(), _ist(now.isoformat()), spot, favourable, adverse, close_ltp, close_quote_time,
               close_ltp, close_quote_time, now.isoformat(), row["id"]))
            return {"status": "closed", "forecast_id": row["forecast_id"], "outcome": "MANUALLY CLOSED"}

    def _learn(self, conn):
        # Fresh-system learning store: only terminal target outcomes become labels.
        # Manual closes are intentionally excluded. A chronological logistic model
        # is trained only after a meaningful sample and a 20+ row holdout exist.
        rows = conn.execute("SELECT feature_json,outcome FROM daily_forecasts WHERE outcome IN ('TARGET ACHIEVED','WRONG DIRECTION','EXPIRED — TARGET NOT ACHIEVED') ORDER BY id").fetchall()
        samples = []
        for row in rows:
            try:
                f = json.loads(row["feature_json"])
                vector = self._feature_vector(
                    f.get("score") or 0,
                    f.get("nifty_change") or 0,
                    f.get("contributions") or {},
                    f.get("expiry_weights") or {},
                )
                if len(vector) != FEATURE_COUNT or not all(math.isfinite(v) for v in vector):
                    continue
                samples.append((vector, 1.0 if row["outcome"] == "TARGET ACHIEVED" else 0.0))
            except Exception:
                continue
        split = int(len(samples) * 0.7)
        train, valid = samples[:split], samples[split:]
        # Require enough chronological history for a meaningful holdout.
        if len(samples) < MIN_TRAINING_SAMPLES or len(valid) < MIN_VALIDATION_SAMPLES:
            return
        coeff = [0.0] * FEATURE_COUNT
        for _ in range(600):
            grad = [0.0] * FEATURE_COUNT
            for x, y in train:
                z = max(-30.0, min(30.0, sum(a*b for a,b in zip(coeff,x))))
                p = 1.0 / (1.0 + math.exp(-z))
                for j in range(FEATURE_COUNT):
                    grad[j] += (p-y)*x[j]
            for j in range(FEATURE_COUNT):
                coeff[j] -= 0.03 * grad[j] / len(train)
        correct = 0
        for x, y in valid:
            z = max(-30.0, min(30.0, sum(a*b for a,b in zip(coeff,x))))
            correct += int((1.0/(1.0+math.exp(-z)) >= 0.5) == bool(y))
        accuracy = correct / len(valid)
        positives = sum(y for _,y in valid) / len(valid)
        baseline = max(positives, 1.0-positives)
        previous = conn.execute("SELECT version,coefficients_json FROM daily_ai_model WHERE id=1").fetchone()
        champion_accuracy = None
        if previous:
            try:
                champion_coeff = json.loads(previous["coefficients_json"])
            except Exception:
                champion_coeff = []
            if isinstance(champion_coeff, list) and len(champion_coeff) == FEATURE_COUNT:
                champion_correct = 0
                for x, y in valid:
                    z = max(-30.0, min(30.0, sum(a*b for a,b in zip(champion_coeff,x))))
                    champion_correct += int((1.0/(1.0+math.exp(-z)) >= 0.5) == bool(y))
                champion_accuracy = champion_correct / len(valid)
        if accuracy <= baseline or (champion_accuracy is not None and accuracy <= champion_accuracy):
            return
        # Empirical probability calibration: bins are derived only from the later
        # chronological validation partition, never from training predictions.
        buckets = {}
        for x, y in valid:
            z = max(-30.0, min(30.0, sum(a*b for a,b in zip(coeff,x))))
            probability = 1.0 / (1.0 + math.exp(-z))
            bucket = min(4, int(probability * 5))
            buckets.setdefault(bucket, []).append(float(y))
        calibration = [{"center": (k + 0.5) / 5.0, "count": len(v), "success_rate": sum(v)/len(v)}
                       for k,v in sorted(buckets.items())]
        version = int(previous["version"] + 1) if previous else 1
        trained_at = _now()
        coefficients_json = json.dumps(coeff)
        calibration_json = json.dumps(calibration)
        conn.execute("""INSERT INTO daily_ai_model_versions(version,coefficients_json,trained_at,training_samples,
          validation_samples,validation_accuracy,baseline_accuracy,calibration_json,validation_strategy,promoted)
          VALUES(?,?,?,?,?,?,?,?,?,1)""",
          (version, coefficients_json, trained_at, len(train), len(valid), accuracy, baseline,
           calibration_json, "chronological 70/30 walk-forward holdout; candidate compared with baseline and current champion on same holdout"))
        conn.execute("""INSERT INTO daily_ai_model(id,version,coefficients_json,trained_at,training_samples,
          validation_samples,validation_accuracy,baseline_accuracy,calibration_json,promoted)
          VALUES(1,?,?,?,?,?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET version=excluded.version,
          coefficients_json=excluded.coefficients_json,trained_at=excluded.trained_at,
          training_samples=excluded.training_samples,validation_samples=excluded.validation_samples,
          validation_accuracy=excluded.validation_accuracy,baseline_accuracy=excluded.baseline_accuracy,
          calibration_json=excluded.calibration_json,promoted=1""",
          (version, coefficients_json, trained_at, len(train), len(valid), accuracy, baseline, calibration_json))

    @staticmethod
    def _serialize(row):
        for key in ("feature_json", "expiry_json", "option_json"):
            try: row[key.replace("_json", "")] = json.loads(row.pop(key) or "{}")
            except Exception: row[key.replace("_json", "")] = {}
        for key in ("generated_at_utc", "outcome_at_utc", "current_option_quote_utc", "outcome_option_quote_utc"):
            row[key.replace("_utc", "_ist_display")] = _ist(row.get(key)) if row.get(key) else None
        return row

    def history(self, limit=100):
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM daily_forecasts WHERE session_date=? ORDER BY id DESC LIMIT ?",
                                (datetime.now(IST).date().isoformat(), max(1,min(int(limit),500)))).fetchall()
            return [self._serialize(dict(x)) for x in rows]

    def status(self):
        today = datetime.now(IST).date().isoformat()
        eligible_outcomes = ("TARGET ACHIEVED", "WRONG DIRECTION", "EXPIRED — TARGET NOT ACHIEVED")
        with self._connection() as conn:
            counts = {r["status"]: r["n"] for r in conn.execute("SELECT status,COUNT(*) n FROM daily_forecasts WHERE session_date=? GROUP BY status", (today,))}
            eligible = sum(counts.get(x,0) for x in eligible_outcomes)
            achieved = counts.get("TARGET ACHIEVED",0)
            training_samples = conn.execute("SELECT COUNT(*) FROM daily_forecasts WHERE outcome IN (?,?,?)", eligible_outcomes).fetchone()[0]
            model = conn.execute("SELECT * FROM daily_ai_model WHERE id=1").fetchone()
            if model:
                try:
                    active_coefficients = json.loads(model["coefficients_json"] or "[]")
                except Exception:
                    active_coefficients = []
                if not isinstance(active_coefficients, list) or len(active_coefficients) != FEATURE_COUNT:
                    model = None
            model_versions = [dict(r) for r in conn.execute("SELECT version,trained_at,training_samples,validation_samples,validation_accuracy,baseline_accuracy,promoted FROM daily_ai_model_versions ORDER BY version DESC LIMIT 5")]
            model_versions_count = conn.execute("SELECT COUNT(*) FROM daily_ai_model_versions").fetchone()[0]
            active = self._active(conn)
            completed = conn.execute("""SELECT direction,regime,outcome,max_favourable,max_adverse,time_to_target_seconds
              FROM daily_forecasts WHERE session_date=? AND outcome IN (?,?,?)""", (today, *eligible_outcomes)).fetchall()
            def group_stats(key):
                groups = {}
                for row in completed:
                    name = row[key] or "UNKNOWN"
                    g = groups.setdefault(name, {"total":0,"achieved":0,"wrong_direction":0,"expired":0})
                    g["total"] += 1
                    if row["outcome"] == "TARGET ACHIEVED": g["achieved"] += 1
                    elif row["outcome"] == "WRONG DIRECTION": g["wrong_direction"] += 1
                    else: g["expired"] += 1
                for g in groups.values():
                    g["accuracy"] = (g["achieved"] / g["total"] * 100.0) if g["total"] else None
                return groups
            fav = [float(r["max_favourable"] or 0) for r in completed]
            adv = [float(r["max_adverse"] or 0) for r in completed]
            times = [int(r["time_to_target_seconds"]) for r in completed if r["time_to_target_seconds"] is not None]
            performance = {"by_direction":group_stats("direction"), "by_regime":group_stats("regime"),
                           "average_max_favourable":sum(fav)/len(fav) if fav else None,
                           "average_max_adverse":sum(adv)/len(adv) if adv else None,
                           "average_time_to_target_seconds":sum(times)/len(times) if times else None}
            return {"system":"NIFTY Daily Self-Learning AI Engine", "database":str(self.db_path),
                    "target_points":self.target_points, "training_samples":int(training_samples),
                    "model_ready":bool(model), "model_version":model["version"] if model else 0,
                    "validation_accuracy":model["validation_accuracy"] if model else None,
                    "validation_samples":model["validation_samples"] if model else 0,
                    "model_versions_retained":int(model_versions_count), "recent_model_versions":model_versions,
                    "warmup":"LEARNING / BOOTSTRAP SIGNAL" if not model else "VALIDATED MODEL AVAILABLE",
                    "model_feature_count":FEATURE_COUNT,
                    "model_feature_names":list(FEATURE_NAMES),
                    "minimum_training_samples":MIN_TRAINING_SAMPLES,
                    "minimum_validation_samples":MIN_VALIDATION_SAMPLES,
                    "counts":{"total":sum(counts.values()),"active":counts.get("ACTIVE",0),
                      "achieved":achieved,"wrong_direction":counts.get("WRONG DIRECTION",0),
                      "expired":counts.get("EXPIRED — TARGET NOT ACHIEVED",0),
                      "manually_closed":counts.get("MANUALLY CLOSED",0)},
                    "accuracy":(achieved/eligible*100.0) if eligible else None,
                    "performance":performance,
                    "active_forecast":self._serialize(active) if active else None}

