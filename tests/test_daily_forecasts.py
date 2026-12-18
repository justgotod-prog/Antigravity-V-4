import tempfile
import unittest
from pathlib import Path

from intelligence.daily_forecasts import DailyForecastEngine


class DailyForecastEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = DailyForecastEngine(Path(self.tmp.name) / "fresh.sqlite3")
        self.snapshots = self.market()
        self.quote = lambda expiry, strike, kind, instrument_key=None: {
            "instrument_key": "NSE_FO|NIFTY_TEST_25000_" + kind,
            "ltp": 125.5,
            "timestamp_utc": "2026-12-15T10:00:00+00:00",
            "age_seconds": 1,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_connection_context_closes_sqlite_handle(self):
        import sqlite3
        with self.engine._connection() as conn:
            conn.execute("SELECT 1")
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    def test_connection_context_closes_handle_when_operation_raises(self):
        import sqlite3
        conn = None
        with self.assertRaisesRegex(RuntimeError, "expected failure"):
            with self.engine._connection() as conn:
                conn.execute("SELECT 1")
                raise RuntimeError("expected failure")
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    @staticmethod
    def market(spot=25000, bullish=True):
        rows = {}
        for slot, ti in (("e1", 500), ("e2", 300), ("e3", 200)):
            rows[slot] = {
                "expiry": "2026-12-17", "spot": spot, "nifty_change": 35 if bullish else -35,
                "total_investment": ti, "pct_diff": 55 if bullish else -55,
                "pcr": 1.45 if bullish else 0.65, "max_pain": spot + 100 if bullish else spot - 100,
                "atm_strike": 25000, "atm_call_ltp": 125.5, "atm_put_ltp": 118.0,
                "spot_age_seconds": 1,
            }
        return rows

    def test_live_total_investment_weights_are_dynamic(self):
        result = self.engine.evaluate_signal(self.snapshots)
        self.assertEqual(result["direction"], "UP")
        self.assertEqual(result["expiry"]["e1"]["weight_pct"], 50.0)
        self.assertEqual(result["expiry"]["e2"]["weight_pct"], 30.0)
        self.assertEqual(result["expiry"]["e3"]["weight_pct"], 20.0)
        self.snapshots["e1"]["total_investment"] = 100
        result = self.engine.evaluate_signal(self.snapshots)
        self.assertAlmostEqual(result["expiry"]["e1"]["weight_pct"], 100 / 600 * 100)


    def test_down_forecast_selects_e1_put_and_lower_target(self):
        bearish = self.market(bullish=False)
        result = self.engine.generate(bearish, self.quote)
        self.assertEqual(result["status"], "created")
        self.assertEqual(result["forecast"]["direction"], "DOWN")
        self.assertEqual(result["forecast"]["target_spot"], 24960)
        self.assertEqual(result["forecast"]["option"]["option_type"], "PE")

    def test_stale_spot_data_returns_no_trade(self):
        self.snapshots["e2"]["spot_age_seconds"] = 20
        result = self.engine.evaluate_signal(self.snapshots)
        self.assertEqual(result["direction"], "NO TRADE")
        self.assertIn("stale", result["reason"])

    def test_missing_or_zero_total_investment_returns_no_trade(self):
        self.snapshots["e2"]["total_investment"] = 0
        self.assertEqual(self.engine.evaluate_signal(self.snapshots)["direction"], "NO TRADE")

    def test_default_target_is_40_and_up_forecast_persists_generation_snapshot(self):
        result = self.engine.generate(self.snapshots, self.quote)
        self.assertEqual(result["status"], "created")
        forecast = result["forecast"]
        self.assertEqual(forecast["target_points"], 40)
        self.assertEqual(forecast["target_spot"], 25040)
        self.assertEqual(forecast["direction"], "UP")
        self.assertEqual(forecast["option"]["option_type"], "CE")
        self.assertEqual(forecast["option"]["instrument_key"], "NSE_FO|NIFTY_TEST_25000_CE")
        self.assertEqual(forecast["expiry"]["e1"]["weight_pct"], 50)
        self.assertTrue(forecast["generated_at_ist"])

    def test_one_active_forecast_only(self):
        first = self.engine.generate(self.snapshots, self.quote)
        second = self.engine.generate(self.snapshots, self.quote)
        self.assertEqual(first["status"], "created")
        self.assertEqual(second["status"], "active_exists")


    def test_automatic_generation_is_event_driven_and_deduplicated(self):
        first = self.engine.on_market_update(self.snapshots, self.quote, market_open=True)
        second = self.engine.on_market_update(self.snapshots, self.quote, market_open=True)
        self.assertEqual(first["event"], "generated")
        self.assertEqual(second["event"], "updated")
        self.assertEqual(len(self.engine.history(10)), 1)
        self.engine.on_market_update(self.market(spot=25040), self.quote, market_open=True)
        next_opportunity = self.engine.on_market_update(self.market(spot=25070), self.quote, market_open=True)
        self.assertEqual(next_opportunity["event"], "generated")

    def test_target_achievement_completes_forecast(self):
        self.engine.generate(self.snapshots, self.quote)
        moved = self.market(spot=25040)
        self.engine.on_market_update(moved, self.quote, market_open=True)
        status = self.engine.status()
        self.assertEqual(status["counts"]["achieved"], 1)
        self.assertEqual(status["counts"]["active"], 0)
        history = self.engine.history(10)
        self.assertEqual(history[0]["outcome"], "TARGET ACHIEVED")
        self.assertTrue(history[0]["outcome_at_ist"])
        self.assertEqual(history[0]["outcome_option_ltp"], 125.5)
        self.assertTrue(history[0]["outcome_option_quote_utc"])

    def test_opposite_target_is_wrong_direction(self):
        self.engine.generate(self.snapshots, self.quote)
        self.engine.on_market_update(self.market(spot=24960), self.quote, market_open=True)
        self.assertEqual(self.engine.history(10)[0]["outcome"], "WRONG DIRECTION")

    def test_manual_close_is_separate_from_target_accuracy(self):
        self.engine.generate(self.snapshots, self.quote)
        result = self.engine.close_active(self.market(spot=25010))
        status = self.engine.status()
        self.assertEqual(result["outcome"], "MANUALLY CLOSED")
        self.assertEqual(status["counts"]["manually_closed"], 1)
        self.assertIsNone(status["accuracy"])
        self.assertEqual(status["training_samples"], 0)


    def test_fresh_daily_database_contains_no_legacy_forecast_tables(self):
        with self.engine._connection() as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("daily_forecasts", tables)
        self.assertIn("daily_ai_model_versions", tables)
        self.assertNotIn("prediction_history", tables)
        self.assertNotIn("prediction_models", tables)

    def test_target_configuration_persists(self):
        self.engine.configure(55)
        restarted = DailyForecastEngine(self.engine.db_path)
        self.assertEqual(restarted.status()["target_points"], 55)

    def test_stale_option_quote_prevents_actionable_forecast(self):
        stale = lambda *args: {"instrument_key": "stale", "ltp": 100, "age_seconds": 60}
        result = self.engine.generate(self.snapshots, stale)
        self.assertEqual(result["status"], "no_trade")
        self.assertIn("option contract quote", result["reason"])

    def test_learning_uses_completed_outcomes_and_calibrates_from_chronological_holdout(self):
        import json
        from datetime import datetime
        session = datetime.now().astimezone().date().isoformat()
        with self.engine._connection() as conn:
            for i in range(100):
                score = 0.35 if i % 2 else -0.35
                outcome = "TARGET ACHIEVED" if score > 0 else "WRONG DIRECTION"
                feature = {"score": score, "nifty_change": 20 if score > 0 else -20}
                conn.execute("""INSERT INTO daily_forecasts
                  (forecast_id,session_date,generated_at_utc,generated_at_ist,direction,status,reference_spot,
                   target_points,target_spot,opposite_target_spot,feature_json,expiry_json,option_json,
                   created_at,updated_at,outcome) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (f"LEARN-{i}", session, "2026-12-15T10:00:00+00:00", "IST", "UP", outcome,
                   25000, 40, 25040, 24960, json.dumps(feature), "{}", "{}", "now", "now", outcome))
            conn.commit()
            self.engine._learn(conn)
        status = self.engine.status()
        self.assertTrue(status["model_ready"])
        self.assertEqual(status["model_versions_retained"], 1)
        self.assertEqual(status["training_samples"], 100)
        self.assertGreaterEqual(status["validation_samples"], 20)
        self.assertEqual(status["model_feature_count"], 9)
        self.assertEqual(len(status["model_feature_names"]), 9)
        with self.engine._connection() as conn:
            coeff = conn.execute("SELECT coefficients_json FROM daily_ai_model WHERE id=1").fetchone()[0]
        import json
        self.assertEqual(len(json.loads(coeff)), 9)
        signal = self.engine.evaluate_signal(self.snapshots)
        self.assertEqual(signal["direction"], "UP")
        self.assertIsNotNone(signal["confidence"])


    def test_learning_waits_for_65_usable_outcomes_for_70_30_holdout(self):
        import json
        from datetime import datetime
        session = datetime.now().astimezone().date().isoformat()
        with self.engine._connection() as conn:
            for i in range(64):
                score = 0.35 if i % 2 else -0.35
                outcome = "TARGET ACHIEVED" if score > 0 else "WRONG DIRECTION"
                feature = {"score": score, "nifty_change": 20 if score > 0 else -20}
                conn.execute("""INSERT INTO daily_forecasts
                  (forecast_id,session_date,generated_at_utc,generated_at_ist,direction,status,reference_spot,
                   target_points,target_spot,opposite_target_spot,feature_json,expiry_json,option_json,
                   created_at,updated_at,outcome) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (f"WARM-{i}", session, "2026-12-15T10:00:00+00:00", "IST", "UP", outcome,
                   25000, 40, 25040, 24960, json.dumps(feature), "{}", "{}", "now", "now", outcome))
            conn.commit()
            self.engine._learn(conn)
            self.assertIsNone(conn.execute("SELECT id FROM daily_ai_model WHERE id=1").fetchone())
            feature = {"score": 0.35, "nifty_change": 20}
            conn.execute("""INSERT INTO daily_forecasts
              (forecast_id,session_date,generated_at_utc,generated_at_ist,direction,status,reference_spot,
               target_points,target_spot,opposite_target_spot,feature_json,expiry_json,option_json,
               created_at,updated_at,outcome) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              ("WARM-64", session, "2026-12-15T10:00:00+00:00", "IST", "UP", "TARGET ACHIEVED",
               25000, 40, 25040, 24960, json.dumps(feature), "{}", "{}", "now", "now", "TARGET ACHIEVED"))
            conn.commit()
            self.engine._learn(conn)
        self.assertEqual(self.engine.status()["training_samples"], 65)
        self.assertEqual(self.engine.status()["model_versions_retained"], 1)
        self.assertTrue(self.engine.status()["model_ready"])


    def test_low_calibrated_confidence_suppresses_direction_and_explains_why(self):
        self.engine._calibrated_confidence = lambda *args: 0.54
        result = self.engine.evaluate_signal(self.snapshots)
        self.assertEqual(result["direction"], "NO TRADE")
        self.assertEqual(result["regime"], "NO_TRADE")
        self.assertEqual(result["observed_regime"], "TRENDING_UP")
        self.assertIn("below the 55.0% minimum", result["reason"])
        self.assertIn("underlying market regime was TRENDING_UP", result["reason"])

    def test_previous_forecast_read_is_performed_while_engine_lock_is_held(self):
        original_connect = self.engine._connect
        observed = []

        def connect_with_trace():
            conn = original_connect()
            def trace(sql):
                if "SELECT direction,reference_spot,feature_json,generated_at_utc" in sql:
                    observed.append(self.engine.lock._is_owned())
            conn.set_trace_callback(trace)
            return conn

        self.engine._connect = connect_with_trace
        self.engine.on_market_update(self.snapshots, self.quote, market_open=True)
        self.assertEqual(observed, [True])

    def test_time_to_target_seconds_is_clamped_when_feed_timestamp_predates_generation(self):
        created = self.engine.generate(self.snapshots, self.quote)
        self.assertEqual(created["status"], "created")
        with self.engine.lock, self.engine._connection() as conn:
            conn.execute("UPDATE daily_forecasts SET generated_at_utc=? WHERE forecast_id=?",
                         ("2099-01-01T00:00:00+00:00", created["forecast"]["forecast_id"]))
        moved = self.market(spot=25040)
        moved["e1"]["spot_timestamp_utc"] = "2020-01-01T00:00:00+00:00"
        self.engine.on_market_update(moved, self.quote, market_open=True)
        self.assertEqual(self.engine.history(1)[0]["time_to_target_seconds"], 0)

    def test_old_four_coefficient_model_is_not_used_for_confidence(self):
        import json
        with self.engine._connection() as conn:
            conn.execute("""INSERT INTO daily_ai_model
              (id,version,coefficients_json,trained_at,training_samples,validation_samples,
               validation_accuracy,baseline_accuracy,calibration_json,promoted)
              VALUES(1,1,?,?,?,?,?,?,?,1)""",
              (json.dumps([0.1, 0.2, 0.3, 0.4]), "now", 40, 20, 0.8, 0.5, "[]"))
            conn.commit()
        self.assertFalse(self.engine.status()["model_ready"])
        self.assertIsNone(self.engine.evaluate_signal(self.snapshots)["confidence"])

    def test_market_close_expires_active_forecast(self):
        self.engine.generate(self.snapshots, self.quote)
        self.engine.on_market_update(self.market(spot=25010), self.quote, market_open=False)
        self.assertEqual(self.engine.history(10)[0]["outcome"], "EXPIRED — TARGET NOT ACHIEVED")



if __name__ == "__main__":
    unittest.main()
