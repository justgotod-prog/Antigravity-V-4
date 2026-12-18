#!/usr/bin/env sh
# Verify every dashboard and Python source mirrored into the Android runtime.
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"

compare_pair() {
  source_file="$1"
  target_file="$2"
  if [ ! -f "$source_file" ]; then
    echo "Missing canonical source: $source_file" >&2
    exit 1
  fi
  if [ ! -f "$target_file" ]; then
    echo "Missing Android mirror: $target_file" >&2
    exit 1
  fi
  if ! cmp -s "$source_file" "$target_file"; then
    echo "Parity mismatch: $source_file != $target_file" >&2
    exit 1
  fi
  printf 'OK  %s\n' "$target_file"
}

# Canonical dashboard is index.html. Include every copy Flask or Android may render.
for target in \
  templates/index.html \
  web-app/templates/index.html \
  android-app/app/src/main/assets/index.html \
  android-app/app/src/main/python/templates/index.html
do
  compare_pair index.html "$target"
done

# The locally bundled Socket.IO-compatible client is a runtime asset too.
compare_pair static/nifty-socketio-fallback.js android-app/app/src/main/python/static/nifty-socketio-fallback.js

# Canonical Python backend modules and intelligence package live at repository root.
for module in app.py instrument_manager.py protobuf_decoder.py; do
  compare_pair "$module" "android-app/app/src/main/python/$module"
done

for source_file in intelligence/*.py; do
  [ -f "$source_file" ] || continue
  relative_path="${source_file#./}"
  compare_pair "$source_file" "android-app/app/src/main/python/$relative_path"
done

# Detect Android-only Python modules that have no canonical counterpart.
find android-app/app/src/main/python/intelligence -maxdepth 1 -type f -name '*.py' -print | while IFS= read -r target; do
  relative_path="${target#android-app/app/src/main/python/}"
  [ -f "$relative_path" ] || {
    echo "Android-only Python module: $target" >&2
    exit 1
  }
done

echo "Dashboard and Python source parity: OK"
