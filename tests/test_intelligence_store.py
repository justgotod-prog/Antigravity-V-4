import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from intelligence.store import IntelligenceStore


class IntelligenceStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = IntelligenceStore(str(Path(self.temp_dir.name) / "test.db"))
        self.snapshot = {
            "expiry": "2026-12-17", "spot": 25000.0, "prev_close": 24900.0,
            "nifty_change": 100.0, "nifty_change_pct": 0.40, "open": 24950.0,
            "high": 25010.0, "low": 24940.0, "pct_diff": 1.2,
            "total_investment": 123456.0, "pcr": 0.95, "max_pain": 25000.0,
            "atm_strike": 25000.0, "atm_call_ltp": 120.0, "atm_put_ltp": 110.0,
            "contracts_total": 100, "contracts_with_ticks": 95,
        }

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_stores_three_expiries_and_fields(self):
        snapshots = {slot: dict(self.snapshot) for slot in ("e1", "e2", "e3")}
        inserted = self.store.save_minute(snapshots, datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(inserted, 3)
        rows = self.store.recent(10)
        self.assertEqual(len(rows), 3)
        self.assertEqual({row["expiry_slot"] for row in rows}, {"e1", "e2", "e3"})
        self.assertTrue(all(row["is_usable"] == 1 for row in rows))
        self.assertEqual(rows[0]["data"]["total_investment"], 123456.0)

    def test_duplicate_minute_is_not_inserted_twice(self):
        at = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(self.store.save_minute({"e1": self.snapshot}, at), 1)
        self.assertEqual(self.store.save_minute({"e1": self.snapshot}, at), 0)
        self.assertEqual(self.store.status()["snapshot_rows"], 1)

    def test_incomplete_feed_is_saved_but_marked_unusable(self):
        partial = dict(self.snapshot, contracts_with_ticks=40)
        self.store.save_minute({"e1": partial}, datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc))
        row = self.store.recent(1)[0]
        self.assertEqual(row["is_usable"], 0)
        self.assertIn("partial_contract_coverage", row["quality_flags"])

    def test_history_retention_counts_trading_dates_and_never_prunes(self):
        from datetime import timedelta
        start = datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc)
        for day in range(366):
            self.store.save_minute({"e1": self.snapshot}, start + timedelta(days=day))
        status = self.store.status()
        retention = status["history_retention"]
        self.assertEqual(retention["minimum_trading_days"], 365)
        self.assertEqual(retention["stored_trading_days"], 366)
        self.assertTrue(retention["meets_minimum"])
        self.assertFalse(retention["automatic_deletion_enabled"])
        self.assertEqual(retention["policy"], "retain_indefinitely_no_automatic_deletion")
        self.assertEqual(status["snapshot_rows"], 366)


if __name__ == "__main__":
    unittest.main()
