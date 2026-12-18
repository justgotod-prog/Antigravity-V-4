# Instrument master reliability fixes

Both desktop and Android now use the same `instrument_manager.py` implementation.

- Validate the downloaded payload before replacing the on-disk cache.
- Accept gzip-compressed and plain JSON instrument masters, and reject empty, malformed, or unrelated payloads.
- Write cache updates through a temporary file and atomic replacement.
- Fall back to a previously valid cache if a refresh fails.
- Preserve the original cache timestamp when using stale data, so stale data is not incorrectly treated as fresh.
- Retry failed refreshes after a five-minute backoff to avoid both a 20-hour delay and repeated request storms.
- Normalize and validate expiry dates, option strikes, and contract keys; skip malformed rows and duplicate instrument keys.
- Accept a single expiry string as well as an iterable of expiry values.

Validation: `python -m pytest -q` — 49 passed. `python -m compileall -q .` passed. Desktop and Android instrument manager files are byte-identical.

Live Upstox download behavior and Android device execution were not tested as part of this offline validation.
