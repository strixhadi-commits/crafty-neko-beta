"""Rust Dedicated Server adapter (Steam AppID 258550, WebRCON, A2S_INFO, Oxide/Carbon)."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import tarfile
import zipfile
from pathlib import Path
from typing import Any, Callable

import rcon_client
import runtime_mgr
import steam_mgr
from games.base import GameAdapter, read_extra_ports, read_game_cfg, write_json_atomic

RUST_APP_ID = 258550
OXIDE_RELEASE_API = "https://api.github.com/repos/OxideMod/Oxide.Rust/releases/latest"
CARBON_RELEASE_API = "https://api.github.com/repos/CarbonCommunity/Carbon/releases/latest"


def _install_mod_framework(sdir: Path, variant: str, log_cb: Callable[[str], None]) -> None:
    if variant == "oxide":
        rel = runtime_mgr.fetch_json(OXIDE_RELEASE_API, timeout=15)
        asset_url = ""
        for a in rel.get("assets") or []:
            nm = str(a.get("name") or "").lower()
            if "linux" in nm and nm.endswith(".zip"):
                asset_url = str(a.get("browser_download_url") or "")
                break
        if not asset_url:
            raise RuntimeError("Could not find Oxide.Rust Linux zip asset.")
        tmp = sdir / ".oxide.zip"
        log_cb("[Sanourah] Installing Oxide / uMod for Rust...")
        runtime_mgr.download_file(asset_url, tmp)
        try:
            with zipfile.ZipFile(tmp, "r") as zf:
                for zi in zf.infolist():
                    if zi.is_dir():
                        continue
                    rel_p = zi.filename.replace("\\", "/").lstrip("/")
                    if ".." in Path(rel_p).parts:
                        continue
                    dest = (sdir / rel_p).resolve()
                    if str(dest).startswith(str(sdir.resolve()) + os.sep):
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(zi, "r") as sf, open(dest, "wb") as df:
                            shutil.copyfileobj(sf, df)
        finally:
            tmp.unlink(missing_ok=True)
        (sdir / "oxide" / "plugins").mkdir(parents=True, exist_ok=True)
    elif variant == "carbon":
        rel = runtime_mgr.fetch_json(CARBON_RELEASE_API, timeout=15)
        asset_url = ""
        for a in rel.get("assets") or []:
            nm = str(a.get("name") or "").lower()
            if "linux" in nm and "release" in nm and nm.endswith(".tar.gz"):
                asset_url = str(a.get("browser_download_url") or "")
                break
        if not asset_url:
            raise RuntimeError("Could not find Carbon Linux release tar.gz asset.")
        tmp = sdir / ".carbon.tar.gz"
        log_cb("[Sanourah] Installing Carbon mod framework for Rust...")
        runtime_mgr.download_file(asset_url, tmp)
        try:
            with tarfile.open(tmp, "r:gz") as tf:
                for m in tf.getmembers():
                    if m.issym() or m.islnk() or not m.isfile():
                        continue
                    rel_p = m.name.replace("\\", "/").lstrip("./")
                    if ".." in Path(rel_p).parts:
                        continue
                    dest = (sdir / rel_p).resolve()
                    if str(dest).startswith(str(sdir.resolve()) + os.sep):
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        sf = tf.extractfile(m)
                        if sf is not None:
                            with sf, open(dest, "wb") as df:
                                shutil.copyfileobj(sf, df)
        finally:
            tmp.unlink(missing_ok=True)
        (sdir / "carbon" / "plugins").mkdir(parents=True, exist_ok=True)


class RustAdapter(GameAdapter):
    def __init__(self) -> None:
        super().__init__(
            id="rust",
            name="Rust",
            category="Survival",
            tagline="Steam AppID 258550 dedicated server with WebRCON, map/seed control & Oxide/Carbon.",
            software_ids=("rust",),
            variants=[
                {"id": "vanilla", "label": "Vanilla", "desc": "Official Facepunch"},
                {"id": "oxide", "label": "Oxide / uMod", "desc": "C# plugin framework"},
                {"id": "carbon", "label": "Carbon", "desc": "High-perf plugin loader"},
            ],
            default_port=28015,
            port_protocol="UDP",
            extra_ports=[
                {"key": "rcon_port", "label": "WebRCON Port", "offset": 1, "protocol": "TCP"},
                {"key": "query_port", "label": "Steam Query Port", "offset": 2, "protocol": "UDP"},
            ],
            default_ram_mb=8192,
            min_ram_mb=4096,
            max_ram_mb=32768,
            min_disk_mb=13000,
            disk_hint="~12–15 GB (8–12 GB RAM)",
            runtime_type="steam",
            requires_eula=False,
            limitations=[
                "Rust maps require 8–12 GB RAM depending on world size (3000–4500 recommended).",
            ],
            capabilities={
                "console_transport": "webrcon",
                "supports_addons": True,
                "supports_worlds": False,
                "supports_properties": True,
                "supports_players": True,
                "supports_updates": True,
                "supports_motd": False,
                "supports_modpack_updater": False,
            },
            extra_fields=[
                {"key": "hostname", "label": "Server Hostname", "type": "text", "default": "", "placeholder": "My Sanourah Rust Server"},
                {
                    "key": "level",
                    "label": "Map Type",
                    "type": "select",
                    "default": "Procedural Map",
                    "options": [
                        {"value": "Procedural Map", "label": "Procedural Map"},
                        {"value": "Barren", "label": "Barren"},
                        {"value": "HapisIsland", "label": "Hapis Island"},
                    ],
                },
                {"key": "worldsize", "label": "World Size (1000–6000)", "type": "number", "default": 3500, "min": 1000, "max": 6000},
                {"key": "seed", "label": "World Seed", "type": "number", "default": 1337, "min": 1, "max": 2147483647},
                {"key": "maxplayers", "label": "Max Players", "type": "number", "default": 50, "min": 1, "max": 500},
                {"key": "rcon_password", "label": "WebRCON Password", "type": "text", "default": "", "placeholder": "Auto-generated if blank"},
            ],
            default_shortcuts=[
                {"label": "status", "cmd": "status"},
                {"label": "players", "cmd": "playerlist"},
                {"label": "save", "cmd": "server.save"},
                {"label": "wipe check", "cmd": "env.time"},
                {"label": "quit", "cmd": "quit"},
            ],
        )

    def _cfg_file(self, sdir: Path) -> Path:
        return sdir / "sanourah-rust.json"

    def _sync_server_cfg(self, sdir: Path, cfg: dict[str, Any]) -> None:
        ident = re.sub(r"[^a-zA-Z0-9_-]+", "", str(cfg.get("identity") or "rust_server")) or "rust_server"
        cfg_dir = sdir / "server" / ident / "cfg"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        lines = [
            f'server.hostname "{str(cfg.get("hostname") or "Sanourah Rust Server").replace(chr(34), "")}"',
            f'server.description "{str(cfg.get("description") or "Hosted on Sanourah").replace(chr(34), "")}"',
            f'server.maxplayers {max(1, int(cfg.get("maxplayers") or 50))}',
            f'server.saveinterval {max(60, int(cfg.get("saveinterval") or 600))}',
            f'server.pve {"true" if cfg.get("pve") else "false"}',
        ]
        (cfg_dir / "server.cfg").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def install(
        self,
        sdir: Path,
        srv: dict[str, Any],
        game_cfg: dict[str, Any],
        log_cb: Callable[[str], None],
    ) -> dict[str, Any]:
        variant = str(game_cfg.get("variant") or "vanilla").lower()
        if variant not in ("vanilla", "oxide", "carbon"):
            variant = "vanilla"
        info = steam_mgr.download_steam_app(RUST_APP_ID, sdir, log_cb=log_cb)
        bin_p = sdir / "RustDedicated"
        if bin_p.is_file():
            os.chmod(bin_p, 0o755)
        if variant in ("oxide", "carbon"):
            _install_mod_framework(sdir, variant, log_cb)

        rcon_pw = str(game_cfg.get("rcon_password") or "").strip() or secrets.token_urlsafe(14)
        extra = read_extra_ports(srv)
        rcon_port = int(extra.get("rcon_port") or (int(srv["port"]) + 1))
        query_port = int(extra.get("query_port") or (int(srv["port"]) + 2))
        merged = {
            "variant": variant,
            "identity": "rust_server",
            "hostname": str(game_cfg.get("hostname") or srv["name"]),
            "description": "Hosted on Sanourah",
            "level": str(game_cfg.get("level") or "Procedural Map"),
            "worldsize": max(1000, min(6000, int(game_cfg.get("worldsize") or 3500))),
            "seed": int(game_cfg.get("seed") or 1337),
            "maxplayers": max(1, int(game_cfg.get("maxplayers") or 50)),
            "saveinterval": 600,
            "tickrate": 30,
            "pve": False,
            "rcon_password": rcon_pw,
        }
        write_json_atomic(self._cfg_file(sdir), merged)
        self._sync_server_cfg(sdir, merged)
        return {
            "launch_mode": "binary",
            "launch_target": "RustDedicated",
            "version": str(info.get("buildid") or "latest"),
            "game_cfg": merged,
            "extra_ports": {"rcon_port": rcon_port, "query_port": query_port},
        }

    def check_update(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        local = steam_mgr.read_steam_meta(sdir)
        remote = steam_mgr.fetch_steam_app_info(RUST_APP_ID)
        lb = str(local.get("buildid") or "")
        rb = str(remote.get("buildid") or "")
        return {"installed_buildid": lb, "latest_buildid": rb, "update_available": bool(rb and lb and rb != lb)}

    def apply_update(self, sdir: Path, srv: dict[str, Any], log_cb: Callable[[str], None]) -> dict[str, Any]:
        info = steam_mgr.download_steam_app(RUST_APP_ID, sdir, log_cb=log_cb)
        cfg = read_game_cfg(srv)
        variant = str(cfg.get("variant") or "vanilla").lower()
        if variant in ("oxide", "carbon"):
            _install_mod_framework(sdir, variant, log_cb)
        return {"updated": True, "version": str(info.get("buildid") or "latest")}

    def build_launch(self, sdir: Path, srv: dict[str, Any], game_cfg: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
        bin_p = sdir / "RustDedicated"
        if not bin_p.is_file():
            raise FileNotFoundError("RustDedicated binary not found.")
        cfg = {}
        if self._cfg_file(sdir).is_file():
            try:
                cfg = json.loads(self._cfg_file(sdir).read_text(encoding="utf-8"))
            except Exception:
                cfg = {}
        merged = {**game_cfg, **cfg}
        extra = read_extra_ports(srv)
        rcon_port = int(extra.get("rcon_port") or (int(srv["port"]) + 1))
        query_port = int(extra.get("query_port") or (int(srv["port"]) + 2))
        cmd = [
            str(bin_p),
            "-batchmode",
            "-nographics",
            "+server.ip", "0.0.0.0",
            "+server.port", str(int(srv["port"])),
            "+server.queryport", str(query_port),
            "+server.level", str(merged.get("level") or "Procedural Map"),
            "+server.seed", str(int(merged.get("seed") or 1337)),
            "+server.worldsize", str(max(1000, min(6000, int(merged.get("worldsize") or 3500)))),
            "+server.maxplayers", str(max(1, int(merged.get("maxplayers") or 50))),
            "+server.hostname", str(merged.get("hostname") or srv["name"]),
            "+server.identity", str(merged.get("identity") or "rust_server"),
            "+server.tickrate", str(max(10, min(60, int(merged.get("tickrate") or 30)))),
            "+rcon.web", "1",
            "+rcon.ip", "0.0.0.0",
            "+rcon.port", str(rcon_port),
            "+rcon.password", str(merged.get("rcon_password") or ""),
        ]
        plugins_dir = sdir / "RustDedicated_Data" / "Plugins" / "x86_64"
        ld_parts = [str(plugins_dir), str(sdir)]
        if os.environ.get("LD_LIBRARY_PATH"):
            ld_parts.append(os.environ["LD_LIBRARY_PATH"])
        return cmd, {"LD_LIBRARY_PATH": ":".join(ld_parts)}

    def stop_command(self, sdir: Path, srv: dict[str, Any]) -> str:
        return "quit"

    def send_command(self, sdir: Path, srv: dict[str, Any], rt: Any, cmd: str) -> str:
        cfg = read_game_cfg(srv)
        if self._cfg_file(sdir).is_file():
            try:
                cfg = {**cfg, **json.loads(self._cfg_file(sdir).read_text(encoding="utf-8"))}
            except Exception:
                pass
        extra = read_extra_ports(srv)
        rcon_port = int(extra.get("rcon_port") or (int(srv["port"]) + 1))
        rcon_pw = str(cfg.get("rcon_password") or "")
        if rcon_pw:
            try:
                out = rcon_client.webrcon_command("127.0.0.1", rcon_port, rcon_pw, cmd)
                if out:
                    for line in out.splitlines():
                        rt.append_line(f"[WebRCON] {line}")
                return "webrcon"
            except Exception:
                pass
        return "stdin"

    def poll_status(self, sdir: Path, srv: dict[str, Any], rt: Any) -> dict[str, Any] | None:
        extra = read_extra_ports(srv)
        qport = int(extra.get("query_port") or (int(srv["port"]) + 2))
        info = rcon_client.a2s_query_info("127.0.0.1", qport, timeout=2.0)
        if not info:
            return None
        return {
            "online": True,
            "players": [f"Player-{i+1}" for i in range(info["players"])],
            "player_count": info["players"],
            "max_players": info["max_players"],
            "map": info["map"],
        }

    def read_config(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        cfg = read_game_cfg(srv)
        if self._cfg_file(sdir).is_file():
            try:
                cfg = {**cfg, **json.loads(self._cfg_file(sdir).read_text(encoding="utf-8"))}
            except Exception:
                pass
        values = {
            "hostname": str(cfg.get("hostname") or srv["name"]),
            "description": str(cfg.get("description") or "Hosted on Sanourah"),
            "level": str(cfg.get("level") or "Procedural Map"),
            "worldsize": int(cfg.get("worldsize") or 3500),
            "seed": int(cfg.get("seed") or 1337),
            "maxplayers": int(cfg.get("maxplayers") or 50),
            "saveinterval": int(cfg.get("saveinterval") or 600),
            "tickrate": int(cfg.get("tickrate") or 30),
            "pve": bool(cfg.get("pve", False)),
            "rcon_password": str(cfg.get("rcon_password") or ""),
        }
        fields = [
            {"key": "hostname", "label": "Server Hostname", "type": "text", "cat": "Server"},
            {"key": "description", "label": "Description", "type": "text", "cat": "Server"},
            {"key": "level", "label": "Map Type", "type": "select", "options": [{"value": "Procedural Map", "label": "Procedural Map"}, {"value": "Barren", "label": "Barren"}, {"value": "HapisIsland", "label": "Hapis Island"}], "cat": "World"},
            {"key": "worldsize", "label": "World Size", "type": "number", "min": 1000, "max": 6000, "cat": "World"},
            {"key": "seed", "label": "World Seed", "type": "number", "min": 1, "max": 2147483647, "cat": "World"},
            {"key": "maxplayers", "label": "Max Players", "type": "number", "min": 1, "max": 500, "cat": "Server"},
            {"key": "saveinterval", "label": "Save Interval (sec)", "type": "number", "min": 60, "max": 3600, "cat": "World"},
            {"key": "tickrate", "label": "Server Tickrate", "type": "number", "min": 10, "max": 60, "cat": "Server"},
            {"key": "pve", "label": "PvE Mode", "type": "bool", "cat": "Gameplay"},
            {"key": "rcon_password", "label": "WebRCON Password", "type": "text", "cat": "Security"},
        ]
        return {"format": "json", "file": "sanourah-rust.json", "fields": fields, "values": values}

    def write_config(self, sdir: Path, srv: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        cur = self.read_config(sdir, srv)["values"]
        cur.update(payload)
        write_json_atomic(self._cfg_file(sdir), cur)
        self._sync_server_cfg(sdir, cur)
        return self.read_config(sdir, srv)

    def mods_dir(self, sdir: Path, srv: dict[str, Any]) -> Path | None:
        cfg = read_game_cfg(srv)
        variant = str(cfg.get("variant") or "vanilla").lower()
        if variant == "carbon" or (sdir / "carbon").is_dir():
            d = sdir / "carbon" / "plugins"
            d.mkdir(parents=True, exist_ok=True)
            return d
        if variant == "oxide" or (sdir / "oxide").is_dir():
            d = sdir / "oxide" / "plugins"
            d.mkdir(parents=True, exist_ok=True)
            return d
        return None

    def mod_extensions(self) -> tuple[str, ...]:
        return (".cs",)


RUST_ADAPTER = RustAdapter()
