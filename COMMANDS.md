# Sanourah CLI Reference Manual (`sanourah` / `sanourah` / `mc`)

Everything you can manage in the Sanourah web dashboard is also controllable directly from the Linux terminal via `sanourah` (or `mc` for Stable, `sanourah-beta` / `mc-beta` for Beta).

## Quick Conventions

- `<server>` accepts a **server ID**, **exact server name**, or **unique partial name** (case-insensitive). If you only have **1 server**, you can omit `<server>` on everyday commands (`start`, `stop`, `restart`, `status`, `console`, `attach`).
- Pass `--json` to list/info commands for machine-readable JSON output.
- Destructive operations (`delete`, `world reset`, `files delete`, `backup delete`, `user delete`) require `--yes` in non-interactive scripts or prompt for confirmation on TTY.
- Commands talking to a live running server console, bulk live daemon controls, or active tunnels can either use per-server external hooks (`start`, `stop`, `restart`, `kill`, `backup`, `status`, `bulk`) or a logged-in session (`crafty-neko-beta login`).

---

## 1. Help, Interactive Shell, Docs & Session Auth

| Command | Description |
| --- | --- |
| `sanourah shell` | Launch an interactive CLI shell with tab completion and a numbered quick menu. |
| `sanourah help [topic]` | Show CLI overview or detailed help (`server`, `config`, `exec`, `props`, `players`, `world`, `addon`, `files`, `backup`, `schedule`, `webhook`, `tunnel`, `java`, `users`, `theme`, `settings`, `panel`, `about`, `logs`, `ai`, `service`, `diagnostics`). |
| `sanourah manual` | Display this complete command manual in your terminal pager (`man`-style). |
| `sanourah docs [topic]` | Read built-in topic guides or search commands right from the terminal. |
| `sanourah search <keyword>` | Search across all CLI commands and documentation lines. |
| `sanourah completion <bash\|zsh\|install>` | Print shell completions or install bash completions into `~/.local/share/bash-completion/completions/`. |
| `sanourah version` | Print Sanourah name, version, channel, port, and app directory. |
| `sanourah login [--user U]` | Sign in via `/api/auth/login` (with 2FA support) for live console commands & tunnel start/stop. |
| `sanourah logout` | Clear saved CLI session for this panel instance. |
| `sanourah whoami` | Show currently authenticated CLI session user and live daemon reachability. |

---

## 2. Servers, Creation, Importing & Power Control

| Command | Description |
| --- | --- |
| `sanourah list` | List all configured servers, ports, RAM, launch target, and live status. |
| `sanourah status <server>` | Show detailed server info, detected players, launch config, and paths. |
| `sanourah versions <software>` | List available versions (`paper`, `purpur`, `fabric`, `neoforge`, `forge`, `vanilla`, `palworld`, plus `velocity`/`bedrock` on Beta). |
| `sanourah create` *(or `create-server`)* | Interactive wizard or flag-driven installer: `--name N --software SW --version VER [--port P] [--ram MB] [--motd TEXT] [--offline] --eula` (for Palworld: `--software palworld`, defaults UDP `8211`, auto-installs via portable `DepotDownloader`). |
| `sanourah import-modrinth <project_id> --name N ...` | Import a Modrinth `.mrpack` modpack into a new server (`--version-id`, `--port`, `--ram`, `--eula`). |
| `sanourah import-curseforge <mod_id> --name N ...` | Import a CurseForge modpack into a new server (requires configured CurseForge API key). |
| `sanourah import-url <url> --name N ...` | Import a `.mrpack` or server `.zip` archive from an HTTP/HTTPS URL. |
| `sanourah import-file <archive_path> --name N ...` | Import a local `.mrpack`, `.zip`, or server `.jar` directly into a new server. |
| `sanourah clone <server> --name N [--port P]` | Duplicate an existing server directory & settings to a new server. |
| `sanourah reinstall <server> [--software SW] [--version V]` | Switch or repair server loader/MC version while preserving worlds & configs. |
| `sanourah delete <server> --yes` | Permanently remove server record and files (`delete-server` / `rm`). |
| `sanourah start <server>` | Start server via the running panel daemon. |
| `sanourah stop <server>` | Gracefully stop server (`stop` + wait). |
| `sanourah restart <server>` | Restart server gracefully. |
| `sanourah kill <server>` | Force-kill server (`SIGKILL`). |
| `sanourah bulk <start_all\|stop_all\|restart_all>` | Run power action across all ready servers. |
| `sanourah hook <server> [--regenerate]` | Print external webhook trigger URLs or rotate the server action token. |

---

## 3. Server Configuration & Startup Executables

| Command | Description |
| --- | --- |
| `sanourah config get <server>` | Inspect all configuration fields for a server. |
| `sanourah config set <server> [flags...]` | Change `--name`, `--port`, `--ram`, `--java`, `--launch-mode`, `--launch-target`, `--jvm-args`, `--jvm-preset standard\|aikar\|zgc`, `--auto-start true\|false`, `--auto-restart true\|false`, `--idle-stop MIN`, `--restart-hours HR`, `--backup-enabled true\|false`, `--backup-interval HR`, `--backup-keep N`. |
| `sanourah exec list <server>` | Scan server folder and list all selectable startup executables (`.jar`, `unix_args.txt`, `.sh`/`.bat`, `bedrock_server`). |
| `sanourah exec set <server> <target> [--mode M]` | Switch startup executable to `<target>` (auto-infers `jar`/`args_file`/`script`/`binary` if `--mode` is omitted). |
| `sanourah exec detect <server>` | Auto-detect and save the best launch mode & target. |
| `sanourah quickconfig <server> <list\|read\|write> [file]` *(or `qc`)* | List, read, or write `bukkit.yml`, `spigot.yml`, `paper-global.yml`, `purpur.yml`, `eula.txt`, etc. |
| `sanourah icon <server> <set <png> \| clear>` | Upload or remove the server's `server-icon.png`. |

---

## 4. Console, Commands, AI Helper & Logs

| Command | Description |
| --- | --- |
| `sanourah cmd <server> <mc command...>` | Send a console command to a running server (`requires login`). |
| `sanourah console <server> [--lines 100] [--follow \| -f]` | Show latest server console lines or live-follow stream (`-f`). |
| `sanourah attach <server>` | Attach to an interactive live server console session (`/detach` or `Ctrl+C` to exit; `requires login`). |
| `sanourah ai status` | Show current AI provider, model, base URL, and key configuration. |
| `sanourah ai set <provider> [--model M] [--key K \| --clear-key] [--url U]` | Configure `builtin`, `gemini`, `openai`, `openrouter`, or `ollama`. |
| `sanourah ai diagnose <server> [--crash FILE]` | Run Crafty Neko's crash, log, JVM, and mod mismatch diagnostics in the terminal. |
| `sanourah ai ask <server> <question...>` | Ask the AI Helper a question using the server's logs, configs, and mod list. |
| `sanourah logs audit [--limit 50] [--cat C]` | Inspect panel audit log entries. |
| `sanourah logs prune <days\|all>` | Prune audit log entries older than `<days>` or clear all. |
| `sanourah logs crash <server> [--read FILE]` | List or read crash reports under `crash-reports/`. |
| `sanourah logs share <server> [--crash FILE]` | Upload latest log or crash report to `mclo.gs` (redacts IPs). |
| `sanourah logs archived <server>` *(Beta)* | List `.log` / `.log.gz` archives; use `logs search <server> <query>` to search across them. |

---

## 5. Server Properties & Players

| Command | Description |
| --- | --- |
| `sanourah props list <server>` | Show all entries in `server.properties` (or `PalWorldSettings.ini` for Palworld). |
| `sanourah props get <server> <key>` | Print one property value. |
| `sanourah props set <server> <k>=<v> [...]` | Set one or more `server.properties` / `PalWorldSettings.ini` keys. |
| `sanourah props motd <server> "<text>"` | Update `motd=` in `server.properties`. |
| `sanourah players list <server>` | Show ops, whitelist, banned players, and banned IPs. |
| `sanourah players online <server>` | Show currently online players on the server. |
| `sanourah players <op\|deop\|kick\|ban\|pardon\|whitelist_add\|whitelist_remove> <server> <player> [reason]` | Execute a player moderation action on the running server (`requires login`). |

---

## 6. Worlds Manager

| Command | Description |
| --- | --- |
| `sanourah world list <server>` | List detected world folders and show the active `level-name`. |
| `sanourah world switch <server> <world>` | Switch `level-name` in `server.properties` (requires server stopped). |
| `sanourah world upload <server> <zip_path> [--name N]` | Import a zipped singleplayer/server world. |
| `sanourah world download <server> <world> [output.zip]` | Export a world folder cleanly as a `.zip` archive. |
| `sanourah world reset <server> <all\|overworld\|nether\|end> --yes` | Permanently reset a dimension or whole world (requires server stopped). |

---

## 7. Mods, Plugins, Datapacks & Modpacks

| Command | Description |
| --- | --- |
| `sanourah addon list <server>` | List installed mods or plugins and their enabled/disabled state. |
| `sanourah addon search <query> [--source modrinth\|curseforge] [--type mod\|plugin\|...] [--mc VER]` | Search Modrinth or CurseForge addons. |
| `sanourah addon install <server> <project_id> [--type mod] [--version VID] [--no-deps]` | Install an addon (plus required Modrinth dependencies by default). |
| `sanourah addon toggle <server> <filename>` | Enable or disable `<filename>` (`.jar` <-> `.jar.disabled`). |
| `sanourah addon remove <server> <filename>` | Delete an addon `.jar` from `mods/` or `plugins/`. |
| `sanourah addon updates <server>` | Check installed `.jar` SHA-1 hashes against Modrinth for newer versions. |
| `sanourah modpack link\|updates\|update ...` *(Beta)* | Link, check, and update Modrinth/CurseForge modpacks in-place. |

---

## 8. File Manager

| Command | Description |
| --- | --- |
| `sanourah files list <server> [dir]` | List files and directories inside a server folder. |
| `sanourah files read <server> <path>` | Print a text/config file to stdout. |
| `sanourah files write <server> <path> <local_file\|->` | Write or overwrite a file from `<local_file>` or stdin (`-`). |
| `sanourah files mkdir <server> <path>` | Create a directory inside the server. |
| `sanourah files rename <server> <old_path> <new_name>` | Rename a file or folder. |
| `sanourah files delete <server> <path> --yes` | Delete a file or folder. |
| `sanourah files zip\|unzip <server> <path>` | Compress a file/folder or extract a `.zip` archive inside the server. |

---

## 9. Backups & Cloud Sync

| Command | Description |
| --- | --- |
| `sanourah backup <server>` | Create a backup immediately (live-safe flush on running servers). |
| `sanourah backup list <server>` | List backups with size and filename. |
| `sanourah backup restore <server> <filename> --yes` | Restore a backup archive (requires server stopped). |
| `sanourah backup delete <server> <filename> --yes` | Delete a backup archive. |
| `sanourah cloud get\|set\|test\|sync ...` *(Beta)* | View, configure, test, or push backups to S3/R2/WebDAV/rclone. |

---

## 10. Schedules, Webhooks & Tunnels

| Command | Description |
| --- | --- |
| `sanourah schedule list [server]` | List scheduled tasks across all or one server. |
| `sanourah schedule add <server> --name N --action command\|restart\|backup\|start\|stop [--payload CMD] [--type interval\|daily] [--interval MIN] [--time HH:MM]` | Create a scheduled automation task. |
| `sanourah schedule enable\|disable\|delete <id>` | Toggle or delete a scheduled task. |
| `sanourah webhook list` | List configured outgoing webhooks (masked URLs). |
| `sanourah webhook add --name N --url URL [--type discord\|slack\|custom] [--events e1,e2] [--server SID]` | Add an alert webhook. |
| `sanourah webhook enable\|disable\|test\|delete <id>` | Toggle, send test notification, or delete a webhook. |
| `sanourah tunnel status` | Inspect ZeroTier, bore, playit, and public address settings. |
| `sanourah tunnel address [addr]` | Show or update displayed public address (`""` clears it). |
| `sanourah tunnel autostart <on\|off>` | Toggle automatic tunnel restore on boot. |
| `sanourah tunnel start\|stop <playit\|bore> [port]` | Control live daemon tunnels (`requires login`). |

---

## 11. System Diagnostics, Themes, Settings, Java, Users & About

| Command | Description |
| --- | --- |
| `sanourah stats` *(or `dashboard` / `top`)* | Show host CPU/RAM/disk, active servers, players online, LAN/public IPs, and theme. |
| `sanourah doctor` *(or `health`)* | Run full health diagnostics (Python, SQLite DB, HTTP daemon, systemd, disk, Java, tunnels, ports). |
| `sanourah service <status\|start\|stop\|restart\|logs>` | Manage the panel systemd unit (`crafty-neko.service` or `crafty-neko-beta.service`) and journal logs. |
| `sanourah storage` | Show disk usage breakdown across servers, backups, and Java runtimes. |
| `sanourah metrics [--show\|--rotate]` | Print or rotate the `/api/metrics` Prometheus endpoint & token. |
| `sanourah theme [dark\|light\|cyber\|sunset\|aurora]` | Show current theme or switch panel theme immediately (syncs automatically to open browsers). |
| `sanourah neko [off\|subtle\|cozy\|full]` | Show or switch Cat Aesthetics mode (ears, sleeping mascot, paw accents & meow toasts; syncs live to browsers). |
| `sanourah view [grid\|pictures\|list]` | Show or change the default server card browse layout. |
| `sanourah port [PORT]` | Show or update configured panel HTTP port (`1024-65535`). |
| `sanourah name ["Name"]` | Show or update displayed panel name. |
| `sanourah curseforge [<api_key> \| clear]` | Check, set, or clear the CurseForge API key. |
| `sanourah set <key> <value>` / `get <key>` | Direct shortcuts for `setting set` and `setting get`. |
| `sanourah setting list\|get\|set` | List, read, or update any global setting (secrets masked unless `--show-secrets`). |
| `sanourah shortcuts list\|add\|remove` | View, add, or remove quick console command shortcuts. |
| `sanourah panel info\|set-name\|set-version\|set-port` | Inspect or update panel branding, version, and port metadata. |
| `sanourah about get` | Display current About & Contact profile. |
| `sanourah about set [--owner N] [--email E] [--contact C] [--bio B]` | Update About & Contact fields from the local Linux console (Web UI editing stays locked). |
| `sanourah java list` | List portable Java runtimes (8, 17, 21, 25) and Minecraft compatibility ranges. |
| `sanourah java install <8\|17\|21\|25>` | Download and install an Adoptium JRE into `java/`. |
| `sanourah java remove <8\|17\|21\|25>` | Remove an unused Adoptium JRE from `java/`. |
| `sanourah users` *(or `user list`)* | List panel user accounts. |
| `sanourah user add <username> [--role admin\|user] [--password PW]` | Create a panel account. |
| `sanourah user role <username> <admin\|user>` | Promote or demote a user account. |
| `sanourah user perms <username> <server> [--start 0\|1] [--console 0\|1] [--mods 0\|1] [--files 0\|1] [--backups 0\|1] [--clear]` | Grant or clear per-server permissions for a non-admin user. |
| `sanourah user assign-role <username> <role_ids_csv>` | Assign custom RBAC roles to a user (`""` clears). |
| `sanourah user delete <username> --yes` | Delete a non-last-admin user account. |
| `sanourah 2fa status [username] \| disable <user> --yes` | View 2FA status across accounts or disable TOTP 2FA for recovery. |
| `sanourah reset-password [username] [--disable-2fa]` | Reset a user's password (and optionally disable 2FA) cleanly on Linux TTY. |
| `sanourah role list\|create\|perms\|delete` | Manage custom RBAC roles and per-server role permissions. |
