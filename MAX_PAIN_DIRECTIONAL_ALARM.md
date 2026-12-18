# Directional Max Pain Movement Alarm

The dashboard now tracks Max Pain independently for E1, E2 and E3.

## Detection rules

- The first valid Max Pain value for an expiry establishes its baseline and does not alarm.
- A movement must be at least one strike interval. The server calculates the interval from the selected expiry's listed strikes and includes it in each slot summary. The browser falls back to the chain strikes and then to 50 points only if the interval is unavailable.
- The new Max Pain value must be observed in two consecutive valid observations for that expiry before it is confirmed. A missing/error observation or expiry mismatch resets the pending confirmation. A slot omitted from a partial server snapshot is not treated as a failed observation.
- Once confirmed, the baseline advances to the new Max Pain value. A later confirmed movement in the opposite direction is labelled `MAX PAIN REVERSAL UP` or `MAX PAIN REVERSAL DOWN`.
- Confirmed baseline and last direction are saved per expiry in local storage. A page/process reload retains the baseline but resets any in-progress confirmation, requiring two fresh observations.

## Dashboard and alarm behaviour

Each expiry card displays the latest confirmed movement, for example `↑ UP +50` or `↓ DOWN -50`. The indicator uses green for UP and red for DOWN. The Max Pain card blinks while its alarm is active.

The alarm notification and Alarm History include expiry slot/date, direction, previous value, new value and point movement. Structured movement fields are also stored with the history record. Multiple confirmed expiry events are queued and surfaced separately. The existing 30-second auto-stop and manual stop behaviour remain unchanged.

A Max Pain direction is a description of the option-chain calculation; it is not, by itself, a bullish or bearish NIFTY trading signal.
