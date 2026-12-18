#!/usr/bin/env sh
# Copy canonical root dashboard/backend sources into Android's packaged runtime.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"
ANDROID_PY="android-app/app/src/main/python"

mkdir -p "$ANDROID_PY/templates" "$ANDROID_PY/intelligence" "$ANDROID_PY/static"
cp static/nifty-socketio-fallback.js "$ANDROID_PY/static/nifty-socketio-fallback.js"
for target in \
  templates/index.html \
  web-app/templates/index.html \
  android-app/app/src/main/assets/index.html \
  "$ANDROID_PY/templates/index.html"
do
  mkdir -p "$(dirname "$target")"
  cp index.html "$target"
done

for module in app.py instrument_manager.py protobuf_decoder.py; do
  cp "$module" "$ANDROID_PY/$module"
done

for source_file in intelligence/*.py; do
  [ -f "$source_file" ] || continue
  cp "$source_file" "$ANDROID_PY/$source_file"
done

# Remove stale mirrored intelligence modules if one was deleted from canonical source.
for target in "$ANDROID_PY"/intelligence/*.py; do
  [ -f "$target" ] || continue
  relative_path="${target#"$ANDROID_PY"/}"
  [ -f "$relative_path" ] || rm -f "$target"
done

sh android-app/verify-dashboard-parity.sh
