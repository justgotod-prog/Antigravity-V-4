# WebView and local Socket.IO security hardening

- The dashboard no longer fetches Socket.IO from a CDN. It loads the bundled
  `static/nifty-socketio-fallback.js` implementation from the local Flask
  service. The client implements the Engine.IO v4 WebSocket handshake and the
  `on`/`emit`/reconnect behavior used by this dashboard; it is intentionally a
  small compatibility client, not the full upstream Socket.IO JavaScript SDK.
- Android WebView file/content access is disabled, mixed content is denied,
  and top-level navigation is restricted to `http://127.0.0.1:50001`.
- The unused JavaScript bridge method that returned the Upstox access token has
  been removed. The native token dialog and write-only save operation remain.
- Flask responses apply a restrictive Content Security Policy and common
  browser hardening headers.
- `FLASK_SECRET_KEY` should be set in deployed environments. If absent, the
  local/embedded process generates a cryptographically random per-process key;
  signed Flask sessions (if added later) will not persist across restarts until
  a stable environment key is configured.

The Android WebView currently loads the dashboard from the loopback Flask
server, not directly from `file:///android_asset/`. The bundled asset HTML also
resolves the local fallback through `AndroidBridge.getServerUrl()` if it is
opened under an asset origin.
