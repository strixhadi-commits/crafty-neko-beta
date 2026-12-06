#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$DIR/sanourah-portable.tar.gz"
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

mkdir -p "$TMP_STAGING/sanourah/static" "$TMP_STAGING/sanourah/bin" "$TMP_STAGING/sanourah/games"
cp -f "$DIR"/*.py "$DIR"/*.sh "$DIR"/*.bat "$DIR"/*.md "$TMP_STAGING/sanourah/" 2>/dev/null || true
if [[ -d "$DIR/games" ]]; then
  cp -rf "$DIR/games/." "$TMP_STAGING/sanourah/games/"
  rm -rf "$TMP_STAGING/sanourah/games/__pycache__"
fi
cp -rf "$DIR/static/." "$TMP_STAGING/sanourah/static/"
[[ -f "$DIR/bin/mc" ]] && cp -f "$DIR/bin/mc" "$TMP_STAGING/sanourah/bin/mc"

if [[ "$INCLUDE_BINS" -eq 1 ]]; then
  for item in "$DIR/bin/"*; do
    [[ -e "$item" ]] || continue
    [[ "$(basename "$item")" == "mc" ]] && continue
    cp -rf "$item" "$TMP_STAGING/sanourah/bin/" 2>/dev/null || true
  done
fi

if [[ "$INCLUDE_DATA" -eq 1 ]]; then
  mkdir -p "$TMP_STAGING/sanourah/data"
  chmod 700 "$TMP_STAGING/sanourah/data"
  if [[ -f "$DIR/data/panel.db" ]]; then
    python3 - "$DIR/data/panel.db" "$TMP_STAGING/sanourah/data/panel.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
PY
    chmod 600 "$TMP_STAGING/sanourah/data/panel.db"
  fi
  if [[ -f "$DIR/data/playit.toml" ]]; then
    cp -f "$DIR/data/playit.toml" "$TMP_STAGING/sanourah/data/"
    chmod 600 "$TMP_STAGING/sanourah/data/playit.toml"
  fi
fi

OUT_TMP="$OUT.tmp.$$"
tar -C "$TMP_STAGING" -czf "$OUT_TMP" sanourah
if [[ "$INCLUDE_DATA" -eq 1 ]]; then
  chmod 600 "$OUT_TMP" 2>/dev/null || true
fi
mv -f "$OUT_TMP" "$OUT"
echo "Created portable bundle: $OUT ($(du -h "$OUT" | cut -f1))"
echo "Deploy to another VM with:"
echo "  scp $OUT user@new-vm:~/"
echo "  ssh user@new-vm 'tar -xzf sanourah-portable.tar.gz && cd sanourah && ./install.sh'"
