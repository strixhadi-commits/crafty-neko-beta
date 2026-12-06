#!/usr/bin/env bash
set -euo pipefail
umask 027

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

exec /usr/bin/env python3 "$DIR/app.py" "$@"
