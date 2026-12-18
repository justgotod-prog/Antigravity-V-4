# Manual MAX/MIN bracket editing

Each E1/E2/E3 manual MAX/MIN control now collects two independent inputs:

1. The selected metric value (Total Investment in Cr or % Diff).
2. The NIFTY change in points displayed beside that extreme in brackets.

The second prompt is prefilled with the currently stored bracket value, or the latest known NIFTY change when no bracket value has been stored. The user can replace it with a positive or negative number. Leaving it blank clears the bracket value. Cancel leaves the existing metric and bracket pair unchanged.

The metric and its bracket points are saved together using the existing day-scoped local storage keys. All five dashboard HTML copies are synchronized, including the Android WebView asset.
