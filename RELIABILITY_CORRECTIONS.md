# Reliability and verification notes — Daily AI replacement

- The former 20/30/60-minute prediction system has been removed from desktop and Android code and dashboard copies.
- New forecasts use a separate database; legacy prediction tables are dropped at startup while the market-observation tables remain intact.
- Daily target outcome handling, dynamic Total-Investment weights, E1 exact-contract option tracking, manual close and target configuration have regression tests.
- The same canonical dashboard HTML is copied to all web and Android locations and checked by `android-app/verify-dashboard-parity.sh`.

The automated verification performed for this archive is listed in the delivery notes. Live Upstox behaviour and a physical-device Android build still require external credentials and hardware.
