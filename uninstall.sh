#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PURGE=0
[[ "${1:-}" == "--purge" ]] && PURGE=1

if systemctl --user list-unit-files crafty-neko-beta.service >/dev/null 2>&1; then
  systemctl --user stop crafty-neko-beta.service || true
  systemctl --user disable crafty-neko-beta.service || true
  rm -f "$HOME/.config/systemd/user/crafty-neko-beta.service"
  systemctl --user daemon-reload || true
fi

if [[ -f /etc/systemd/system/crafty-neko-beta.service ]]; then
  if [[ $EUID -eq 0 ]]; then
    systemctl stop crafty-neko-beta.service || true
    systemctl disable crafty-neko-beta.service || true
    rm -f /etc/systemd/system/crafty-neko-beta.service
    systemctl daemon-reload || true
  else
    sudo systemctl stop crafty-neko-beta.service || true
    sudo systemctl disable crafty-neko-beta.service || true
    sudo rm -f /etc/systemd/system/crafty-neko-beta.service
    sudo systemctl daemon-reload || true
  fi
fi

TARGET_MC="$(readlink -f "$DIR/bin/mc")"
for link in "$HOME/.local/bin/mc-beta" "$HOME/.local/bin/crafty-neko-beta" "$HOME/.local/bin/sanourah-beta"; do
  if [[ -L "$link" ]] && [[ "$(readlink -f "$link" 2>/dev/null || true)" == "$TARGET_MC" ]]; then
    rm -f "$link"
  fi
done
for link in /usr/local/bin/mc-beta /usr/local/bin/crafty-neko-beta /usr/local/bin/sanourah-beta; do
  if [[ -L "$link" ]] && [[ "$(readlink -f "$link" 2>/dev/null || true)" == "$TARGET_MC" ]]; then
    rm -f "$link" 2>/dev/null || sudo rm -f "$link" || true
  fi
done

echo "Sanourah Beta service and CLI symlinks removed."
if [[ "$PURGE" -eq 1 ]]; then
  echo "Removing data/, servers/, backups/, java/, and downloaded binaries in $DIR..."
  rm -rf "$DIR/data" "$DIR/servers" "$DIR/backups" "$DIR/java"
  rm -rf "$DIR/bin/bore" "$DIR/bin/playit" "$DIR/bin/playitd" "$DIR/bin/depotdownloader" "$DIR/bin/steam_sdk"
else
  echo "Server data, backups, and panel DB inside $DIR were preserved."
fi
