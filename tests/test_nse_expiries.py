import unittest
from unittest.mock import patch

from intelligence.nse_expiries import fetch_nse_nifty_expiries


class FakeResponse:
    def __init__(self, payload=None):
        self.payload = payload or {}

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self):
        self.headers = {}
        self.calls = []

    def get(self, url, timeout):
        self.calls.append((url, timeout))
        if len(self.calls) == 1:
            return FakeResponse()
        return FakeResponse({"expiryDates": ["17-Dec-2026", "24-Dec-2026", "17-Dec-2026"]})

    def close(self):
        pass


class NseExpiryTests(unittest.TestCase):
    def test_nse_expiry_dates_are_normalised_and_deduplicated(self):
        session = FakeSession()
        with patch("intelligence.nse_expiries.requests.Session", return_value=session):
            result = fetch_nse_nifty_expiries(timeout=5)
        self.assertEqual(result, ["2026-12-17", "2026-12-24"])
        self.assertEqual(len(session.calls), 2)
        self.assertTrue(session.calls[0][0].endswith("/option-chain"))
        self.assertIn("option-chain-contract-info?symbol=NIFTY", session.calls[1][0])

    def test_nse_block_or_error_returns_empty_for_fallback(self):
        class BrokenSession(FakeSession):
            def get(self, url, timeout):
                raise OSError("blocked")
        with patch("intelligence.nse_expiries.requests.Session", return_value=BrokenSession()):
            self.assertEqual(fetch_nse_nifty_expiries(timeout=5), [])


if __name__ == "__main__":
    unittest.main()
