import gzip
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import instrument_manager as im


def master_rows():
    return [
        {"underlying_key": "NSE_INDEX|Nifty 50", "segment": "NSE_FO", "instrument_type": "CE",
         "expiry": "2026-12-17", "instrument_key": "NSE_FO|NIFTY2611725000CE",
         "strike_price": 25000, "trading_symbol": "NIFTY", "weekly": True},
        {"underlying_key": "NSE_INDEX|Nifty 50", "segment": "NSE_FO", "instrument_type": "PE",
         "expiry": "2026-12-17", "instrument_key": "NSE_FO|NIFTY2611725000PE",
         "strike_price": "25000", "weekly": True},
        {"underlying_key": "NSE_INDEX|Nifty 50", "segment": "NSE_FO", "instrument_type": "CE",
         "expiry": "2026-12-17", "instrument_key": "NSE_FO|BAD", "strike_price": "not-a-number"},
        {"underlying_key": "NSE_INDEX|Nifty 50", "segment": "NSE_FO", "instrument_type": "CE",
         "expiry": "bad-date", "instrument_key": "NSE_FO|BADDATE", "strike_price": 25000},
        {"underlying_key": "NSE_INDEX|Bank Nifty", "segment": "NSE_FO", "instrument_type": "CE",
         "expiry": "2026-12-17", "instrument_key": "BANK|CE", "strike_price": 50000},
    ]


def payload(rows=None, compressed=False):
    raw = json.dumps(master_rows() if rows is None else rows).encode()
    return gzip.compress(raw) if compressed else raw


def response(content):
    return SimpleNamespace(content=content, raise_for_status=lambda: None)


def test_decode_accepts_gzip_and_plain_json():
    assert len(im.InstrumentMaster._decode_master(payload(compressed=True))) == 5
    assert len(im.InstrumentMaster._decode_master(payload())) == 5


@pytest.mark.parametrize("raw", [b"", b"not-json", b"[]", b'{"wrong":"shape"}', json.dumps([{"x": 1}]).encode()])
def test_decode_rejects_empty_or_unrelated_master(raw):
    with pytest.raises((ValueError, json.JSONDecodeError)):
        im.InstrumentMaster._decode_master(raw)


def test_expiry_and_contract_filtering_skips_bad_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(im, "CACHE_FILE", tmp_path / "NSE.json.gz")
    monkeypatch.setattr(im.requests, "get", lambda *a, **k: response(payload(compressed=True)))
    manager = im.InstrumentMaster()

    assert manager.expiries() == ["2026-12-17"]
    contracts = manager.contracts_for_expiries("2026-12-17")
    assert len(contracts) == 2
    assert {c["instrument_type"] for c in contracts} == {"CE", "PE"}
    assert all(c["strike_price"] == 25000.0 for c in contracts)


def test_contracts_deduplicate_instrument_keys(monkeypatch, tmp_path):
    rows = master_rows()[:2] + [dict(master_rows()[0])]
    monkeypatch.setattr(im, "CACHE_FILE", tmp_path / "NSE.json.gz")
    monkeypatch.setattr(im.requests, "get", lambda *a, **k: response(payload(rows)))
    manager = im.InstrumentMaster()
    assert len(manager.contracts_for_expiries(["2026-12-17"])) == 2


def test_bad_download_does_not_replace_good_cache(monkeypatch, tmp_path):
    cache = tmp_path / "NSE.json.gz"
    cache.parent.mkdir(parents=True, exist_ok=True)
    original = payload(compressed=True)
    cache.write_bytes(original)
    monkeypatch.setattr(im, "CACHE_FILE", cache)
    monkeypatch.setattr(im.requests, "get", lambda *a, **k: response(b"invalid"))
    manager = im.InstrumentMaster()
    assert manager.load(force=True) == 5  # rejected download falls back to valid cache
    assert cache.read_bytes() == original


def test_stale_cache_retries_after_backoff(monkeypatch, tmp_path):
    cache = tmp_path / "NSE.json.gz"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(payload(compressed=True))
    old = 1_600_000_000
    os.utime(cache, (old, old))
    monkeypatch.setattr(im, "CACHE_FILE", cache)

    clock = {"now": 2_000_000_000.0}
    monkeypatch.setattr(im.time, "time", lambda: clock["now"])
    calls = {"count": 0}

    def fail(*args, **kwargs):
        calls["count"] += 1
        raise OSError("offline")

    monkeypatch.setattr(im.requests, "get", fail)
    manager = im.InstrumentMaster()
    assert manager.load() == 5  # stale but usable disk fallback
    assert manager._loaded_at == old  # fallback does not look freshly downloaded
    assert manager.load() == 5
    assert calls["count"] == 1  # no request storm during the backoff window

    clock["now"] += im.DOWNLOAD_RETRY_SECONDS + 1
    monkeypatch.setattr(im.requests, "get", lambda *a, **k: (calls.__setitem__("count", calls["count"] + 1) or response(payload(compressed=True))))
    assert manager.load() == 5
    assert calls["count"] == 2
    assert manager._next_download_retry_at == 0
