#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$DIR/crafty-neko-portable.tar.gz"
INCLUDE_BINS=0
INCLUDE_DATA=0

for arg in "$@"; do
  case "$arg" in
    --include-bins) INCLUDE_BINS=1 ;;
    --include-data) INCLUDE_DATA=1 ;;
    -h|--help)
      echo "Usage: ./package.sh [--include-bins] [--include-data]"
      exit 0
      ;;
  esac
done

if [[ "$INCLUDE_DATA" -eq 1 ]]; then
  umask 077
fi

TMP_STAGING="$(mktemp -d)"
chmod 700 "$TMP_STAGING"
trap 'rm -rf "$TMP_STAGING"' EXIT

mkdir -p "$TMP_STAGING/crafty-neko/static" "$TMP_STAGING/crafty-neko/bin"
cp -f "$DIR"/*.py "$DIR"/*.sh "$DIR"/*.bat "$DIR"/*.md "$TMP_STAGING/crafty-neko/" 2>/dev/null || true
cp -rf "$DIR/static/." "$TMP_STAGING/crafty-neko/static/"
[[ -f "$DIR/bin/mc" ]] && cp -f "$DIR/bin/mc" "$TMP_STAGING/crafty-neko/bin/mc"

if [[ "$INCLUDE_BINS" -eq 1 ]]; then
  cp -f "$DIR/bin/"* "$TMP_STAGING/crafty-neko/bin/" 2>/dev/null || true
fi

if [[ "$INCLUDE_DATA" -eq 1 ]]; then
  mkdir -p "$TMP_STAGING/crafty-neko/data"
  chmod 700 "$TMP_STAGING/crafty-neko/data"
  if [[ -f "$DIR/data/panel.db" ]]; then
    python3 - "$DIR/data/panel.db" "$TMP_STAGING/crafty-neko/data/panel.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
PY
    chmod 600 "$TMP_STAGING/crafty-neko/data/panel.db"
  fi
  if [[ -f "$DIR/data/playit.toml" ]]; then
    cp -f "$DIR/data/playit.toml" "$TMP_STAGING/crafty-neko/data/"
    chmod 600 "$TMP_STAGING/crafty-neko/data/playit.toml"
  fi
fi

tar -C "$TMP_STAGING" -czf "$OUT" crafty-neko
if [[ "$INCLUDE_DATA" -eq 1 ]]; then
  chmod 600 "$OUT" 2>/dev/null || true
fi
echo "Created portable bundle: $OUT ($(du -h "$OUT" | cut -f1))"
echo "Deploy to another VM with:"
echo "  scp $OUT user@new-vm:~/"
echo "  ssh user@new-vm 'tar -xzf crafty-neko-portable.tar.gz && cd crafty-neko && ./install.sh'"
