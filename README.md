# Crafty Neko

Fast, self-contained, portable Minecraft server management panel written in **Python 3** (zero third-party dependencies — standard library + SQLite) with a responsive vanilla **HTML / CSS / JS** frontend and a built-in **Docs** tab.

## Highlights
- **6 Server Engines + One-Click Importers**: Paper, Purpur, Fabric, NeoForge, Forge, and Vanilla — plus **Modrinth**, **CurseForge**, and **Archive/URL** modpack imports, and in-place software/version upgrades.
- **World Manager (Apex / Aternos Style)**: List worlds, upload zipped singleplayer worlds (auto-detects nested `level.dat`), switch active `level-name`, download world ZIPs, and selectively reset **Overworld**, **Nether**, or **End** dimensions.
- **Custom Task Scheduler (Crafty / Pterodactyl Style)**: Interval or daily `HH:MM` tasks for console announcements/commands, scheduled restarts, backups, starts, and stops — plus boot **Auto-Start** and dashboard **Start All / Stop All** bulk controls.
- **Discord, Slack & Custom Alert Webhooks**: Non-blocking rich embed notifications for server start, stop, crash, player join/leave, and backups.
- **Visual MOTD Designer & Quick Config Bar**: Live 2-line Minecraft server-list MOTD preview with `§` color/format swatches, plus 1-click access to `bukkit.yml`, `spigot.yml`, `paper-global.yml`, `purpur.yml`, and `eula.txt`.
- **Smart Addons & File Manager**: Automatic Modrinth required-dependency installation, SHA-1 batch mod/plugin update checker & 1-click updater, plus File Manager **Zip** / **Unzip**.
- **Live Telemetry, Crash Reports & mclo.gs**: ANSI-colorized SSE console with Tab autocomplete, 1-click **mclo.gs** log sharing (auto-redacts IPs), crash-report viewer + **AI Sysadmin Helper** (inspects host specs, configs, mods, and client-only mod mistakes), per-server SVG CPU/RAM/player history charts, and a `/api/metrics` **Prometheus / OpenMetrics** endpoint.
- **Security & RBAC**: PBKDF2-SHA256 passwords, **RFC 6238 TOTP Two-Factor Authentication (2FA)**, login rate limiting, Origin CSRF checks, session token versioning, custom roles, and full per-actor audit logs.
- **Cross-Platform & Built-in Tunnels**: Runs natively on Linux VMs (`./install.sh`, `./start.sh`) and Windows (`start.bat` / `python app.py`) with automatic portable Adoptium Java (8, 17, 21, 25), `bore.pub`, `playit.gg`, and ZeroTier monitoring.

## Portable Install on Linux

```bash
tar -xzf crafty-neko-portable.tar.gz
cd crafty-neko
./install.sh
```

Options:
- `./install.sh --dir /opt/crafty-neko --system` — install system-wide under `/opt/crafty-neko` with a root systemd service (`crafty-neko.service`)
- `./install.sh --port 8090` — run Crafty Neko on custom port `8090`
- `./install.sh --with-java 21,25` — pre-download Adoptium Java JREs (8, 17, 21, 25 on `x86_64` and `aarch64`)
- `./uninstall.sh` — remove systemd unit and `crafty-neko` / `mc` CLI symlinks while keeping server worlds and backups

## Quick Start on Windows

```powershell
tar -xzf crafty-neko-portable.tar.gz
cd crafty-neko
.\start.bat
```

Then open `http://127.0.0.1:8080` (press `Ctrl+K` anywhere for the quick Command Palette).

## Monitoring & External Control

1. **Prometheus / Grafana**:
   ```bash
   curl "http://<PANEL_HOST>:8080/api/metrics?token=<METRICS_TOKEN>"
   ```
   (Token available in **Settings → Prometheus Monitoring**.)
2. **Full Linux CLI (`crafty-neko` / `mc`)** (see [COMMANDS.md](COMMANDS.md), click **Docs** in the web panel, or run `crafty-neko manual`):
   ```bash
   crafty-neko shell                  # Interactive terminal shell + quick menu
   crafty-neko help                   # Overview & command groups
   crafty-neko manual                 # Complete reference manual
   crafty-neko list                   # List servers & live state
   crafty-neko create                 # Guided server installer
   crafty-neko start                  # Start server (auto-picks if 1 server exists)
   crafty-neko attach                 # Live interactive console (/detach to exit)
   crafty-neko theme cyber            # Switch web theme live
   crafty-neko stats                  # Host CPU/RAM/disk, players & IPs
   crafty-neko doctor                 # Health & diagnostics check
   crafty-neko ai diagnose            # Offline crash/log/mod diagnostics
   crafty-neko service status         # Check systemd panel service status
   crafty-neko completion install     # Enable bash tab completion
   ```
3. **External Action Webhooks** (found in **Server → Settings → External Shortcuts**):
   ```bash
   curl -X POST "http://<PANEL_HOST>:8080/api/hooks/<SERVER_ID>/restart?token=<ACTION_TOKEN>"
   ```
