# Sanourah

Fast, self-contained, portable multi-game server management panel written in **Python 3** (standard library + SQLite) with a responsive vanilla **HTML / CSS / JS** frontend and a built-in **Docs** tab.

## Highlights
- **8 Supported Game Engines + Modpack Importers**:
  - **Minecraft** (Paper, Purpur, Fabric, NeoForge, Forge, Vanilla, Velocity Proxy, Bedrock Dedicated) + Modrinth, CurseForge, and `.mrpack`/`.zip`/URL modpack importers.
  - **Palworld** (Steam AppID `2394010` via portable `DepotDownloader`, REST API console & player tracking, manual updates).
  - **Factorio** (Official headless Linux tarball, `server-settings.json`, RCON, Factorio Mod Portal browser).
  - **Terraria** (Official Dedicated Server & TShock with `serverconfig.txt`).
  - **Rust** (Steam AppID `258550` via `DepotDownloader`, WebRCON console, Oxide/uMod/Carbon mods, A2S_INFO queries).
  - **Hytale** (Java 25 + `hytale-downloader`, OAuth2 `/auth login device` helper, UDP `5520` QUIC).
  - **Counter-Strike 2** (Steam AppID `730` via `DepotDownloader`, Source RCON & A2S_INFO, GSLT token & disk/lib preflight).
  - **Stardew Valley** (Requires Docker `JunimoServer` or `xvfb-run` + Steam + SMAPI — detected honestly via preflight checks).
- **Linux cgroups v2 Resource Limits & Server Templates**: Per-server CPU Quota (`%`) and Memory Limit (`MB`) via `systemd-run --user --scope` (when available on the host), plus reusable **Server Templates** (`Save as Template` / `Create from Template`).
- **Scheduled Whole-App & Per-Server Backups + Offsite Sync**: S3 / Cloudflare R2 / WebDAV / SFTP / Local NAS / rclone offsite sync with automatic `pre-restore-*` safety snapshots.
- **World Manager, Scheduler & Webhooks**: World switcher, nested `level.dat` upload, dimension reset, interval/`HH:MM` tasks, Discord/Slack/custom webhooks, visual MOTD designer, and Prometheus `/api/metrics`.
- **Security & RBAC**: PBKDF2-SHA256 passwords, RFC 6238 TOTP 2FA, login rate limiting, Origin CSRF checks, session token revocation, custom roles, non-admin protected-file denylist, and full audit logs.

## Portable Install on Linux

```bash
tar -xzf sanourah-portable.tar.gz
cd sanourah
./install.sh
```

Options:
- `./install.sh --dir /opt/sanourah --system` — install system-wide with a systemd service
- `./install.sh --port 8090` — run Sanourah on custom port `8090`
- `./install.sh --with-java 21,25` — pre-download Adoptium Java JREs (`8, 17, 21, 25`)
- `./uninstall.sh` — remove systemd unit and `sanourah` / `crafty-neko` / `mc` CLI symlinks while keeping server worlds and backups

## Quick Start on Windows

```powershell
tar -xzf sanourah-portable.tar.gz
cd sanourah
.\start.bat
```

Then open `http://127.0.0.1:8080` (Stable) or `http://127.0.0.1:8081` (Beta) — press `Ctrl+K` anywhere for the quick Command Palette.

## Monitoring & External Control

1. **Prometheus / Grafana**:
   ```bash
   curl "http://<PANEL_HOST>:8080/api/metrics?token=<METRICS_TOKEN>"
   ```
   (Token available in **Settings → Prometheus Monitoring**.)
2. **Full Linux CLI (`sanourah` / `sanourah-beta` / `crafty-neko` / `mc`)** (see [COMMANDS.md](COMMANDS.md), click **Docs** in the web panel, or run `sanourah manual`):
   ```bash
   sanourah shell                  # Interactive terminal shell + quick menu
   sanourah help                   # Overview & command groups
   sanourah manual                 # Complete reference manual
   sanourah list                   # List servers & live state
   sanourah create                 # Guided server installer
   sanourah start                  # Start server (auto-picks if 1 server exists)
   sanourah attach                 # Live interactive console (/detach to exit)
   sanourah theme cyber            # Switch web theme live
   sanourah stats                  # Host CPU/RAM/disk, players & IPs
   sanourah doctor                 # Health & diagnostics check
   sanourah ai diagnose            # Offline crash/log/mod diagnostics
   sanourah service status         # Check systemd panel service status
   sanourah completion install     # Enable bash tab completion
   ```
3. **External Action Webhooks** (found in **Server → Settings → External Shortcuts**):
   ```bash
   curl -X POST -H "X-Sanourah-Token: <ACTION_TOKEN>" "http://<PANEL_HOST>:8080/api/hooks/<SERVER_ID>/restart"
   ```
