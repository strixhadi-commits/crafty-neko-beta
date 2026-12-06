"""Factorio Headless Dedicated Server adapter (official tarball, RCON, saves, mods)."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import urllib.parse
from pathlib import Path
from typing import Any, Callable

import rcon_client
import runtime_mgr
from games.base import GameAdapter, read_extra_ports, read_game_cfg, write_json_atomic

FACTORIO_DOWNLOAD_URL = "https://www.factorio.com/get-download/{channel}/headless/linux64"
FACTORIO_RELEASES_URL = "https://factorio.com/api/latest-releases"


def _settings_path(sdir: Path) -> Path:
    return sdir / "data" / "server-settings.json"


def _sanitize_save_name(raw: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9._-]+", "-", (raw or "main").strip()).strip("-.")
    if clean.endswith(".zip"):
        clean = clean[:-4]
    return (clean[:40] or "main")


def _extract_tar_xz_safe(archive_path: Path, dest_dir: Path) -> None:
    """Safely extract Factorio headless .tar.xz stripping the leading 'factorio/' folder."""
    dest_real = dest_dir.resolve()
    with tarfile.open(archive_path, "r:xz") as tf:
        members = tf.getmembers()
        if len(members) > 50000:
            raise RuntimeError("Factorio archive has too many entries.")
        for m in members:
            if m.issym() or m.islnk() or m.isdev() or m.isfifo():
                continue
            parts = Path(m.name).parts
            if not parts or ".." in parts:
                continue
            rel_parts = parts[1:] if parts[0] == "factorio" else parts
            if not rel_parts:
                continue
            target = (dest_real / Path(*rel_parts)).resolve()
            if target != dest_real and not str(target).startswith(str(dest_real) + os.sep):
                raise RuntimeError(f"Unsafe path in Factorio archive: {m.name}")
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src_f = tf.extractfile(m)
                if src_f is not None:
                    with src_f, open(target, "wb") as out_f:
                        shutil.copyfileobj(src_f, out_f)
                    os.chmod(target, 0o755 if (m.mode & 0o111) else 0o644)


class FactorioAdapter(GameAdapter):
    def __init__(self) -> None:
        super().__init__(
            id="factorio",
            name="Factorio",
            category="Automation",
            tagline="Official Linux headless dedicated server with Source RCON, saves & Mod Portal.",
            software_ids=("factorio",),
            variants=[
                {"id": "stable", "label": "Factorio Stable", "desc": "Official headless Linux64"},
                {"id": "experimental", "label": "Experimental", "desc": "Latest beta branch"},
            ],
            default_port=34197,
            port_protocol="UDP",
            extra_ports=[
                {"key": "rcon_port", "label": "RCON Port", "offset": 1, "protocol": "TCP"},
            ],
            default_ram_mb=2048,
            min_ram_mb=512,
            max_ram_mb=16384,
            min_disk_mb=400,
            disk_hint="~150 MB (no Steam needed)",
            runtime_type="native",
            requires_eula=False,
            limitations=[
                "Public server browser visibility requires your Factorio.com username & token in server-settings.json (LAN play works without credentials).",
            ],
            capabilities={
                "console_transport": "rcon",
                "supports_addons": True,
                "supports_worlds": False,
                "supports_properties": True,
                "supports_players": True,
                "supports_updates": True,
                "supports_motd": False,
                "supports_modpack_updater": False,
            },
            extra_fields=[
                {"key": "save_name", "label": "Save File Name", "type": "text", "default": "main", "placeholder": "main"},
                {"key": "max_players", "label": "Max Players (0 = unlimited)", "type": "number", "default": 10, "min": 0, "max": 255},
                {"key": "game_password", "label": "Server Password (optional)", "type": "text", "default": "", "placeholder": "Leave blank for open"},
                {"key": "rcon_password", "label": "RCON Password", "type": "text", "default": "", "placeholder": "Auto-generated if blank"},
            ],
            default_shortcuts=[
                {"label": "players", "cmd": "/players online"},
                {"label": "save", "cmd": "/save"},
                {"label": "time", "cmd": "/time"},
                {"label": "evolution", "cmd": "/evolution"},
                {"label": "quit", "cmd": "/quit"},
            ],
        )

    def _binary(self, sdir: Path) -> Path:
        return sdir / "bin" / "x64" / "factorio"

    def _detect_version(self, sdir: Path) -> str:
        bin_p = self._binary(sdir)
        if not bin_p.is_file():
            return ""
        try:
            res = subprocess.run([str(bin_p), "--version"], capture_output=True, text=True, timeout=10)
            m = re.search(r"Version:\s*([0-9]+\.[0-9]+\.[0-9]+)", res.stdout or "")
            return m.group(1) if m else ""
        except Exception:
            return ""

    def install(
        self,
        sdir: Path,
        srv: dict[str, Any],
        game_cfg: dict[str, Any],
        log_cb: Callable[[str], None],
    ) -> dict[str, Any]:
        channel = str(game_cfg.get("variant") or "stable").lower()
        if channel not in ("stable", "experimental"):
            channel = "stable"
        url = FACTORIO_DOWNLOAD_URL.format(channel=channel)
        tmp_txz = sdir / ".factorio-headless.tar.xz"
        log_cb(f"[Sanourah] Downloading Factorio ({channel}) Linux64 headless server...")
        runtime_mgr.download_file(url, tmp_txz)
        try:
            log_cb("[Sanourah] Extracting Factorio headless archive...")
            _extract_tar_xz_safe(tmp_txz, sdir)
        finally:
            tmp_txz.unlink(missing_ok=True)

        bin_p = self._binary(sdir)
        if not bin_p.is_file():
            raise RuntimeError("Factorio binary bin/x64/factorio not found after extraction.")
        os.chmod(bin_p, 0o755)
        (sdir / "saves").mkdir(exist_ok=True)
        (sdir / "mods").mkdir(exist_ok=True)

        save_name = _sanitize_save_name(str(game_cfg.get("save_name") or "main"))
        save_path = sdir / "saves" / f"{save_name}.zip"
        if not save_path.is_file():
            log_cb(f"[Sanourah] Generating initial Factorio save '{save_name}.zip'...")
            res = subprocess.run(
                [str(bin_p), "--create", str(save_path)],
                cwd=str(sdir),
                capture_output=True,
                text=True,
                timeout=120,
            )
            if res.returncode != 0 or not save_path.is_file():
                raise RuntimeError(f"Failed to create Factorio save: {(res.stderr or res.stdout)[-240:]}")

        rcon_pw = str(game_cfg.get("rcon_password") or "").strip() or secrets.token_urlsafe(14)
        extra_ports = read_extra_ports(srv)
        rcon_port = int(extra_ports.get("rcon_port") or (int(srv["port"]) + 1))

        # Seed server-settings.json from official example if present
        ex_path = sdir / "data" / "server-settings.example.json"
        settings: dict[str, Any] = {}
        if ex_path.is_file():
            try:
                settings = json.loads(ex_path.read_text(encoding="utf-8"))
            except Exception:
                settings = {}
        settings["name"] = srv["name"]
        settings["description"] = f"Hosted on Sanourah"
        settings["max_players"] = max(0, int(game_cfg.get("max_players") or 10))
        settings["visibility"] = {"public": False, "lan": True}
        settings["game_password"] = str(game_cfg.get("game_password") or "")
        settings["require_user_verification"] = False
        settings["rcon_port"] = rcon_port
        settings["rcon_password"] = rcon_pw
        write_json_atomic(_settings_path(sdir), settings)

        ver = self._detect_version(sdir) or channel
        return {
            "launch_mode": "binary",
            "launch_target": "bin/x64/factorio",
            "version": ver,
            "game_cfg": {
                **game_cfg,
                "variant": channel,
                "save_name": save_name,
                "rcon_password": rcon_pw,
            },
            "extra_ports": {"rcon_port": rcon_port},
        }

    def check_update(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        installed = self._detect_version(sdir)
        cfg = read_game_cfg(srv)
        channel = str(cfg.get("variant") or "stable").lower()
        if channel not in ("stable", "experimental"):
            channel = "stable"
        data = runtime_mgr.fetch_json(FACTORIO_RELEASES_URL, timeout=15)
        latest = str(((data.get(channel) or {}).get("headless")) or "")
        return {
            "installed_version": installed,
            "latest_version": latest,
            "channel": channel,
            "update_available": bool(latest and installed and latest != installed),
        }

    def apply_update(self, sdir: Path, srv: dict[str, Any], log_cb: Callable[[str], None]) -> dict[str, Any]:
        cfg = read_game_cfg(srv)
        channel = str(cfg.get("variant") or "stable").lower()
        if channel not in ("stable", "experimental"):
            channel = "stable"
        url = FACTORIO_DOWNLOAD_URL.format(channel=channel)
        tmp_txz = sdir / ".factorio-update.tar.xz"
        log_cb(f"[Sanourah] Downloading Factorio ({channel}) update...")
        runtime_mgr.download_file(url, tmp_txz)
        try:
            _extract_tar_xz_safe(tmp_txz, sdir)
        finally:
            tmp_txz.unlink(missing_ok=True)
        bin_p = self._binary(sdir)
        if bin_p.is_file():
            os.chmod(bin_p, 0o755)
        ver = self._detect_version(sdir) or channel
        return {"updated": True, "version": ver}

    def build_launch(self, sdir: Path, srv: dict[str, Any], game_cfg: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
        bin_p = self._binary(sdir)
        if not bin_p.is_file():
            raise FileNotFoundError("Factorio binary bin/x64/factorio not found.")
        save_name = _sanitize_save_name(str(game_cfg.get("save_name") or "main"))
        save_path = sdir / "saves" / f"{save_name}.zip"
        if not save_path.is_file():
            zips = sorted((sdir / "saves").glob("*.zip")) if (sdir / "saves").is_dir() else []
            if zips:
                save_path = zips[0]
            else:
                raise FileNotFoundError(f"Factorio save file 'saves/{save_name}.zip' not found.")
        extra_ports = read_extra_ports(srv)
        rcon_port = int(extra_ports.get("rcon_port") or (int(srv["port"]) + 1))
        rcon_pw = str(game_cfg.get("rcon_password") or "")
        cmd = [
            str(bin_p),
            "--start-server",
            str(save_path),
            "--server-settings",
            str(_settings_path(sdir)),
            "--port",
            str(int(srv["port"])),
        ]
        if rcon_port > 0 and rcon_pw:
            cmd.extend(["--rcon-port", str(rcon_port), "--rcon-password", rcon_pw])
        return cmd, {}

    def stop_command(self, sdir: Path, srv: dict[str, Any]) -> str:
        return "/quit"

    def send_command(self, sdir: Path, srv: dict[str, Any], rt: Any, cmd: str) -> str:
        cfg = read_game_cfg(srv)
        extra_ports = read_extra_ports(srv)
        rcon_port = int(extra_ports.get("rcon_port") or (int(srv["port"]) + 1))
        rcon_pw = str(cfg.get("rcon_password") or "")
        if rcon_port > 0 and rcon_pw:
            try:
                out = rcon_client.source_rcon_command("127.0.0.1", rcon_port, rcon_pw, cmd)
                if out:
                    for line in out.splitlines():
                        rt.append_line(f"[RCON] {line}")
                return "rcon"
            except Exception:
                pass
        return "stdin"

    def poll_status(self, sdir: Path, srv: dict[str, Any], rt: Any) -> dict[str, Any] | None:
        cfg = read_game_cfg(srv)
        extra_ports = read_extra_ports(srv)
        rcon_port = int(extra_ports.get("rcon_port") or (int(srv["port"]) + 1))
        rcon_pw = str(cfg.get("rcon_password") or "")
        if not rcon_pw:
            return None
        try:
            out = rcon_client.source_rcon_command("127.0.0.1", rcon_port, rcon_pw, "/players online", timeout=2.0)
            players: list[str] = []
            for line in out.splitlines():
                s = line.strip()
                if s and not s.lower().startswith("online players"):
                    players.append(s.split("(", 1)[0].strip())
            return {"online": True, "players": players, "player_count": len(players)}
        except Exception:
            return None

    def read_config(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        p = _settings_path(sdir)
        data: dict[str, Any] = {}
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        vis = data.get("visibility") if isinstance(data.get("visibility"), dict) else {}
        values = {
            "name": str(data.get("name") or srv["name"]),
            "description": str(data.get("description") or ""),
            "max_players": int(data.get("max_players") or 0),
            "game_password": str(data.get("game_password") or ""),
            "visibility_public": bool(vis.get("public", False)),
            "visibility_lan": bool(vis.get("lan", True)),
            "require_user_verification": bool(data.get("require_user_verification", False)),
            "autosave_interval": int(data.get("autosave_interval") or 10),
            "autosave_slots": int(data.get("autosave_slots") or 5),
            "auto_pause": bool(data.get("auto_pause", True)),
            "non_blocking_saving": bool(data.get("non_blocking_saving", False)),
        }
        fields = [
            {"key": "name", "label": "Server Name", "type": "text", "cat": "Server"},
            {"key": "description", "label": "Description", "type": "text", "cat": "Server"},
            {"key": "max_players", "label": "Max Players (0 = unlimited)", "type": "number", "min": 0, "max": 255, "cat": "Server"},
            {"key": "game_password", "label": "Game Password", "type": "text", "cat": "Security"},
            {"key": "visibility_public", "label": "Public Server List", "type": "bool", "cat": "Network"},
            {"key": "visibility_lan", "label": "LAN Visibility", "type": "bool", "cat": "Network"},
            {"key": "require_user_verification", "label": "Verify Factorio Account", "type": "bool", "cat": "Security"},
            {"key": "autosave_interval", "label": "Autosave Interval (min)", "type": "number", "min": 1, "max": 120, "cat": "World"},
            {"key": "autosave_slots", "label": "Autosave Slots", "type": "number", "min": 1, "max": 30, "cat": "World"},
            {"key": "auto_pause", "label": "Auto-Pause When Empty", "type": "bool", "cat": "World"},
            {"key": "non_blocking_saving", "label": "Non-Blocking Saving (Linux)", "type": "bool", "cat": "World"},
        ]
        return {"format": "json", "file": "data/server-settings.json", "fields": fields, "values": values}

    def write_config(self, sdir: Path, srv: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        p = _settings_path(sdir)
        data: dict[str, Any] = {}
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        for k in ("name", "description", "game_password"):
            if k in payload:
                data[k] = str(payload[k])
        for k in ("max_players", "autosave_interval", "autosave_slots"):
            if k in payload:
                data[k] = max(0, int(payload[k]))
        for k in ("require_user_verification", "auto_pause", "non_blocking_saving"):
            if k in payload:
                data[k] = bool(payload[k])
        vis = data.get("visibility") if isinstance(data.get("visibility"), dict) else {}
        if "visibility_public" in payload:
            vis["public"] = bool(payload["visibility_public"])
        if "visibility_lan" in payload:
            vis["lan"] = bool(payload["visibility_lan"])
        data["visibility"] = vis
        write_json_atomic(p, data)
        return self.read_config(sdir, srv)

    def mods_dir(self, sdir: Path, srv: dict[str, Any]) -> Path | None:
        d = sdir / "mods"
        d.mkdir(exist_ok=True)
        return d

    def mod_extensions(self) -> tuple[str, ...]:
        return (".zip",)

    def log_files(self, sdir: Path, srv: dict[str, Any]) -> list[Path]:
        p = sdir / "factorio-current.log"
        return [p] if p.is_file() else []


FACTORIO_ADAPTER = FactorioAdapter()


def search_factorio_mod_portal(query: str, page_size: int = 20) -> list[dict[str, Any]]:
    """Query the public Factorio Mod Portal API."""
    q = urllib.parse.urlencode({"page_size": max(1, min(40, int(page_size))), "namelist": ""})
    # Official Factorio mod portal list endpoint
    data = runtime_mgr.fetch_json(f"https://mods.factorio.com/api/mods?page_size={max(1, min(40, int(page_size)))}", timeout=15)
    results = data.get("results") or []
    needle = (query or "").strip().lower()
    out: list[dict[str, Any]] = []
    for item in results:
        title = str(item.get("title") or item.get("name") or "")
        summary = str(item.get("summary") or "")
        if needle and needle not in title.lower() and needle not in summary.lower():
            continue
        out.append({
            "name": str(item.get("name") or ""),
            "title": title,
            "summary": summary,
            "owner": str(item.get("owner") or ""),
            "downloads_count": int(item.get("downloads_count") or 0),
            "latest_release": item.get("latest_release") or {},
        })
    return out[:page_size]
