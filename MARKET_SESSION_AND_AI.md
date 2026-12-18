# Market session and NIFTY Daily AI behaviour

## Market closed / holiday mode

The dashboard reads the India-local session state from `/api/status`. A running app or connected WebSocket does not mean the exchange is open.

- NSE holidays and weekends are marked closed.
- Regular sessions are considered open from 09:15 to 15:30 Asia/Kolkata on non-holiday weekdays.
- Special sessions require configured exchange-published hours through `NIFTY_SPECIAL_SESSION_HOURS`.
- Live prices continue to arrive only through the existing Upstox WebSocket. Previous-session snapshots are not treated as live quotes.
- If an active forecast remains at market close, it is marked `EXPIRED — TARGET NOT ACHIEVED` and summarized.

## Expiry discovery and roles

The backend first asks NSE India's NIFTY option-chain contract-info endpoint for expiry dates and falls back to the public Upstox instrument master. Dashboard expiry roles remain E1=current weekly, E2=current monthly, E3=next monthly.

## New daily forecast engine

The old 20/30/60-minute engine, model tables, trainer, predictor, controls and scoring logic have been removed. The new engine uses its own SQLite database at `daily_ai_database/nifty_daily_forecasts.sqlite3` (Android uses app-private storage). It starts empty and never imports old forecast records or model weights.

### Target and direction

- Default target distance is ±40 NIFTY points; dashboard configuration supports 1–500 points.
- UP target = generation spot + configured points.
- DOWN target = generation spot − configured points.
- Model output is UP, DOWN or NO TRADE. Regime labels (SIDEWAYS, TRENDING_UP, TRENDING_DOWN) are context and never determine direction by themselves.
- A live evaluation trigger is not a forced prediction. Invalid, incomplete or conflicting data returns NO TRADE.

### Live expiry weighting and E1 option

For each valid expiry, weight = that expiry's live Total Investment divided by the sum of E1+E2+E3 Total Investment. Weights are recalculated from live data and captured at forecast generation. Missing, non-positive or invalid Total Investment prevents an actionable forecast.

UP selects the E1 ATM CALL; DOWN selects the E1 ATM PUT. The exact contract (expiry, strike, option type and instrument key) is captured and tracked without rolling the strike. A missing or stale option quote prevents generation. The selected contract's current LTP is monitored while the forecast is active.

The initial directional signal is a transparent weighted combination of each expiry's signed %Diff, PCR and Max Pain displacement contributions. It is a bootstrap signal, not a claim of trained predictive accuracy. Completed target outcomes feed a new logistic learning process. It uses a chronological training/validation split, empirical validation-bin calibration, and promotes a new model only when out-of-sample accuracy beats both the majority baseline and the previously promoted model. Until sufficient validation data exists, confidence is not displayed and the system identifies itself as warming up.

### Generation and lifecycle

- Automatic evaluation is event-driven by meaningful live spot or signal changes. The user can also press `GENERATE FORECAST`.
- Only one forecast is actively monitored at a time; duplicate opportunities are suppressed.
- Each actionable forecast triggers a five-second alarm. NO TRADE and duplicate signals do not alarm.
- `CLOSE FORECAST` requires confirmation and records `MANUALLY CLOSED`.
- Target reached first → `TARGET ACHIEVED`.
- Opposite target reached first → `WRONG DIRECTION`.
- Neither reached by market close → `EXPIRED — TARGET NOT ACHIEVED`.
- Manual close is separate and excluded from target accuracy.
- Completed forecast cards remain visible for the trading day. A new forecast may be generated after the active forecast reaches a terminal outcome.

### Forecast record and daily metrics

Each forecast records unique ID, generation time, NIFTY reference spot and change, direction, target, regime, reasons, generation-time expiry values/weights, exact E1 option contract and LTP, current movement, maximum favourable/adverse movement, outcome spot, outcome timestamp and time to target. Timestamps are stored in UTC and displayed in IST.

Target accuracy = TARGET ACHIEVED divided by TARGET ACHIEVED + WRONG DIRECTION + EXPIRED. MANUALLY CLOSED and ACTIVE forecasts are excluded. Daily summaries report all outcomes separately.

### New API endpoints

- `GET /api/ai/status`
- `POST /api/ai/forecast`
- `POST /api/ai/config` with JSON `{"target_points":40}`
- `GET /api/ai/forecasts?limit=100`
- `POST /api/ai/close`
- `GET /api/ai/snapshots` remains a market-observation inspection endpoint, not forecast history.

## Android foreground service and lifecycle

The Android embedded Python backend runs the same daily engine and uses the existing Upstox WebSocket. The app should preserve its WebView, WebSocket and Python process across rotation. The new forecast database is app-private and separate from market snapshots. No old AI forecasts or old model weights are migrated.
