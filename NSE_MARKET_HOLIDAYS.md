# NSE market holidays used by expiry-aware AI

The expiry-aware model bundles NSE market closures for 2025 and 2026. For NIFTY options, the 2026 list follows the Futures & Options segment circular rather than adding an equities-only closure.

- 2025: NSE Capital Market Circular NSE/CMTR/65587, 13 December 2024: https://nsearchives.nseindia.com/content/circulars/CMTR65587.pdf
- 2026: NSE Capital Market Circular NSE/CMTR/71775, 12 December 2025: https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf

`NIFTY_MARKET_HOLIDAYS` accepts additional comma- or semicolon-separated `YYYY-MM-DD` dates. These are merged with bundled dates. `NIFTY_MARKET_SPECIAL_TRADING_DAYS` marks exceptional sessions (for example Muhurat trading) that should count as sessions even if they fall on a normal holiday/weekend.

NSE's 2027 calendar was not published in the official source checked on 12 December 2026. Trading-day counts involving dates beyond 2026 are therefore explicitly identified as weekday estimates, not official calendar counts.


## Market-session display and special sessions

The dashboard reports NSE market session state separately from WebSocket connection state. It marks weekends and configured NSE holidays as closed, shows the last usable stored expiry snapshots with their timestamp, and never treats those snapshots as live data. Forecast generation is paused while the market is closed or the latest market observation is stale.

For a special session, configure its published hours with `NIFTY_SPECIAL_SESSION_HOURS` in `YYYY-MM-DD=HH:MM-HH:MM` format (multiple entries separated by semicolons). The engine intentionally does not assume regular 09:15–15:30 hours for a Muhurat or other exceptional session.

See [MARKET_SESSION_AND_AI.md](MARKET_SESSION_AND_AI.md) for the dashboard and prediction-engine behaviour.
