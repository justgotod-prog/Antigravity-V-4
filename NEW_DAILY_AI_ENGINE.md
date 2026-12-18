# New NIFTY Daily Self-Learning AI Engine

## Replacement boundary
The old horizon-based predictor, trainer, model tables, scoring endpoints and dashboard controls have been removed. The new engine uses `daily_ai_database/nifty_daily_forecasts.sqlite3` and never opens or migrates the former prediction database tables. Market-observation collection remains separate.

## Directional signal
For each expiry, normalize the signed inputs: `pct_diff_component = tanh(pct_diff / 50)`, `pcr_component = tanh((PCR - 1) / 0.30)`, and `max_pain_component = tanh((max_pain - spot) / 100)`. The expiry signal is `0.45*pct_diff_component + 0.30*pcr_component + 0.25*max_pain_component`. Weight each expiry signal by its live Total Investment share. UP requires aggregate score >= +0.16 and at least two expiry signals >= +0.10. DOWN requires aggregate score <= -0.16 and at least two expiry signals <= -0.10. Otherwise return NO TRADE. These are explicit bootstrap rules, not a claim of validated predictive accuracy.

## Forecast lifecycle
Default target points are 40 and configurable from 1 to 500. UP target is reference spot + target; DOWN target is reference spot - target. The opposite threshold is monitored too. First target hit determines TARGET ACHIEVED or WRONG DIRECTION. If neither is reached by market close, the forecast expires. Manual close is separately recorded and excluded from target accuracy. Only one forecast can be active at a time; completed cards remain visible for the current IST trading date.

## Weights and option contract
Weights are recalculated as `TI_i / (TI_E1 + TI_E2 + TI_E3) * 100`, validated as positive, and captured at generation. UP records E1 ATM CALL; DOWN records E1 ATM PUT. The exact instrument key, expiry, strike, option type, LTP and quote timestamp are captured; the same contract is tracked during the active forecast. NIFTY spot observations older than 15 seconds and option quotes older than 30 seconds (or with missing quote-age metadata) are rejected for new actionable forecasts.

## Learning and confidence
Only TARGET ACHIEVED, WRONG DIRECTION and EXPIRED outcomes become labels; MANUALLY CLOSED is excluded. The engine fits a small logistic model on an earlier chronological 70% partition and evaluates the later 30%. A model is trained after at least 67 eligible completed outcomes (which provides at least 20 samples in the chronological 30% validation partition). A model is promoted only when holdout accuracy beats the majority baseline and the current champion evaluated on that same holdout. Every promoted version and its validation metrics are retained. Empirical success-rate bins from the validation partition calibrate the confidence display; bins with fewer than four validation samples are not used. Until a validated model and usable calibration bin exist, confidence is not displayed.

## API
- `GET /api/ai/status`
- `POST /api/ai/forecast`
- `POST /api/ai/config` (`{"target_points": 40}`)
- `GET /api/ai/forecasts?limit=100`
- `POST /api/ai/close`
- `GET /api/ai/snapshots` (market observations only)

All persisted timestamps are UTC; dashboard timestamps are shown in Asia/Kolkata (IST).
