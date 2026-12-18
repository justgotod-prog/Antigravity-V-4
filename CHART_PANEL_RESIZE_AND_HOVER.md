# Synchronized chart panel resizing and hover details

- Drag the dashed divider between the upper `%Diff` panel and lower `Total Investment` panel with a mouse or touch pointer.
- Each panel keeps a 92 CSS-pixel minimum plot height. Resizing changes only the panel layout; it does not clear series history or reset chart zoom, pan, or crosshair state.
- The upper/lower split is stored in browser/WebView `localStorage` under `niftyChartPanelSplitV1` and restored when the dashboard is reopened.
- Use **Reset panels** in the chart header to restore the default 50:50 split.
- The hover tooltip reports `Nifty chg` from the saved time-series samples even when the NIFTY-change chart line/right axis is hidden. On desktop it refreshes as the pointer moves; on touch it refreshes while interacting with the chart.
- E1/E2/E3 line colors continue to come from the existing expiry slot color configuration.

Validation performed for this update: JavaScript syntax checks, dashboard source parity checks, and the Python test suite. Browser/physical Android interaction testing remains a manual validation step.
