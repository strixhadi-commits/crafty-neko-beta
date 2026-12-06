"""Counter-Strike 2 Dedicated Server adapter (Steam AppID 730, Source RCON, A2S_INFO, GSLT, Workshop)."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

import rcon_client
import steam_mgr
from games.base import GameAdapter, read_game_cfg, write_json_atomic

CS2_APP_ID = 730
CS2_GAME_MODES = {
    "competitive": ("0", "1", "Competitive"),
    "wingman": ("0", "2", "Wingman"),
    "casual": ("0", "0", "Casual"),
    "deathmatch": ("1", "2", "Deathmatch"),
    "arms_race": ("1", "0", "Arms Race"),
}


def _has_shared_lib(soname_substr: str) -> bool:
    try:
        res = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True, timeout=5)
        return soname_substr in (res.stdout or "")
    except Exception:
        return False


class CS2Adapter(GameAdapter):
    def __init__(self) -> None:
        super().__init__(
            id="cs2",
            name="Counter-Strike 2",
            category="FPS",
            tagline="Steam AppID 730 dedicated server with Source RCON, A2S query, GSLT & Workshop maps.",
            software_ids=("cs2",),
            variants=[
                {"id": "competitive", "label": "Competitive", "desc": "5v5 Classic"},
                {"id": "wingman", "label": "Wingman", "desc": "2v2"},
                {"id": "casual", "label": "Casual", "desc": "10v10"},
                {"id": "deathmatch", "label": "Deathmatch", "desc": "FFA / TDM"},
            ],
            default_port=27015,
            port_protocol="TCP+UDP",
            default_ram_mb=4096,
            min_ram_mb=2048,
            max_ram_mb=16384,
            min_disk_mb=65000,
            disk_hint="~65–70 GB (4+ GB RAM)",
            runtime_type="steam",
            requires_eula=False,
            limitations=[
                "Requires ~65–70 GB free disk space.",
                "Public matchmaking requires a Steam GSLT token (steamcommunity.com/dev/managegameservers).",
                "Linux host requires 32-bit/Vulkan/tcmalloc libraries: sudo apt install lib32gcc-s1 lib32stdc++6 libvulkan1 libtcmalloc-minimal4",
            ],
            capabilities={
                "console_transport": "rcon",
                "supports_addons": False,
                "supports_worlds": False,
                "supports_properties": True,
                "supports_players": True,
                "supports_updates": True,
                "supports_motd": False,
                "supports_modpack_updater": False,
            },
            extra_fields=[
                {"key": "hostname", "label": "Server Hostname", "type": "text", "default": "", "placeholder": "My Sanourah CS2 Server"},
                {
                    "key": "start_map",
                    "label": "Starting Map",
                    "type": "select",
                    "default": "de_dust2",
                    "options": [
                        {"value": "de_dust2", "label": "Dust II"},
                        {"value": "de_mirage", "label": "Mirage"},
                        {"value": "de_inferno", "label": "Inferno"},
                        {"value": "de_ancient", "label": "Ancient"},
                        {"value": "de_anubis", "label": "Anubis"},
                        {"value": "de_nuke", "label": "Nuke"},
                        {"value": "de_overpass", "label": "Overpass"},
                    ],
                },
                {"key": "maxplayers", "label": "Max Players", "type": "number", "default": 12, "min": 2, "max": 64},
                {"key": "gslt_token", "label": "Steam GSLT Token (for public play)", "type": "text", "default": "", "placeholder": "Optional for LAN"},
                {"key": "workshop_collection_id", "label": "Workshop Collection ID (optional)", "type": "text", "default": "", "placeholder": "e.g. 3070900000"},
                {"key": "rcon_password", "label": "RCON Password", "type": "text", "default": "", "placeholder": "Auto-generated if blank"},
            ],
            default_shortcuts=[
                {"label": "status", "cmd": "status"},
                {"label": "dust2", "cmd": "changelevel de_dust2"},
                {"label": "mirage", "cmd": "changelevel de_mirage"},
                {"label": "warmup end", "cmd": "mp_warmup_end"},
                {"label": "quit", "cmd": "quit"},
            ],
        )

    def preflight_check(self, dest_dir: Path | None = None) -> dict[str, Any]:
        res = super().preflight_check(dest_dir)
        if not _has_shared_lib("libtcmalloc_minimal"):
            res["missing_deps"].append("libtcmalloc-minimal4")
            res["warnings"].append("Recommended CS2 library `libtcmalloc_minimal.so.4` not detected (`sudo apt install libtcmalloc-minimal4 libvulkan1 lib32gcc-s1`).")
        return res

    def _cfg_file(self, sdir: Path) -> Path:
        return sdir / "sanourah-cs2.json"

    def _sync_server_cfg(self, sdir: Path, cfg: dict[str, Any]) -> None:
        cfg_dir = sdir / "game" / "csgo" / "cfg"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        lines = [
            f'hostname "{str(cfg.get("hostname") or "Sanourah CS2 Server").replace(chr(34), "")}"',
            f'rcon_password "{str(cfg.get("rcon_password") or "").replace(chr(34), "")}"',
            f'sv_password "{str(cfg.get("sv_password") or "").replace(chr(34), "")}"',
            f'sv_lan {1 if cfg.get("sv_lan") else 0}',
            f'sv_cheats {1 if cfg.get("sv_cheats") else 0}',
            f'mp_freezetime {max(0, int(cfg.get("mp_freezetime") if cfg.get("mp_freezetime") is not None else 5))}',
            f'mp_maxrounds {max(1, int(cfg.get("mp_maxrounds") or 24))}',
        ]
        (cfg_dir / "server.cfg").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def install(
        self,
        sdir: Path,
        srv: dict[str, Any],
        game_cfg: dict[str, Any],
        log_cb: Callable[[str], None],
    ) -> dict[str, Any]:
        pre = self.preflight_check(sdir)
        if pre["blockers"]:
            raise RuntimeError(" ".join(pre["blockers"]))
        variant = str(game_cfg.get("variant") or "competitive").lower()
        if variant not in CS2_GAME_MODES:
            variant = "competitive"
        info = steam_mgr.download_steam_app(CS2_APP_ID, sdir, log_cb=log_cb)
        bin_p = sdir / "game" / "bin" / "linuxsteamrt64" / "cs2"
        if bin_p.is_file():
            os.chmod(bin_p, 0o755)
        rcon_pw = str(game_cfg.get("rcon_password") or "").strip() or secrets.token_urlsafe(14)
        merged = {
            "variant": variant,
            "hostname": str(game_cfg.get("hostname") or srv["name"]),
            "start_map": str(game_cfg.get("start_map") or "de_dust2"),
            "maxplayers": max(2, min(64, int(game_cfg.get("maxplayers") or 12))),
            "gslt_token": str(game_cfg.get("gslt_token") or "").strip(),
            "workshop_collection_id": str(game_cfg.get("workshop_collection_id") or "").strip(),
            "rcon_password": rcon_pw,
            "sv_password": "",
            "sv_lan": False,
            "sv_cheats": False,
            "mp_freezetime": 5,
            "mp_maxrounds": 24,
        }
        write_json_atomic(self._cfg_file(sdir), merged)
        self._sync_server_cfg(sdir, merged)
        return {
            "launch_mode": "binary",
            "launch_target": "game/bin/linuxsteamrt64/cs2",
            "version": str(info.get("buildid") or "latest"),
            "game_cfg": merged,
            "extra_ports": {},
        }

    def check_update(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        local = steam_mgr.read_steam_meta(sdir)
        remote = steam_mgr.fetch_steam_app_info(CS2_APP_ID)
        lb = str(local.get("buildid") or "")
        rb = str(remote.get("buildid") or "")
        return {"installed_buildid": lb, "latest_buildid": rb, "update_available": bool(rb and lb and rb != lb)}

    def apply_update(self, sdir: Path, srv: dict[str, Any], log_cb: Callable[[str], None]) -> dict[str, Any]:
        info = steam_mgr.download_steam_app(CS2_APP_ID, sdir, log_cb=log_cb)
        return {"updated": True, "version": str(info.get("buildid") or "latest")}

    def build_launch(self, sdir: Path, srv: dict[str, Any], game_cfg: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
        bin_p = sdir / "game" / "bin" / "linuxsteamrt64" / "cs2"
        if not bin_p.is_file():
            raise FileNotFoundError("CS2 binary game/bin/linuxsteamrt64/cs2 not found.")
        cfg = {}
        if self._cfg_file(sdir).is_file():
            try:
                cfg = json.loads(self._cfg_file(sdir).read_text(encoding="utf-8"))
            except Exception:
                cfg = {}
        merged = {**game_cfg, **cfg}
        gtype, gmode, _ = CS2_GAME_MODES.get(str(merged.get("variant") or "competitive").lower(), ("0", "1", "Competitive"))
        cmd = [
            str(bin_p),
            "-dedicated",
            "-console",
            "-usercon",
            "-port", str(int(srv["port"])),
            "-maxplayers_override", str(max(2, int(merged.get("maxplayers") or 12))),
            "+game_type", gtype,
            "+game_mode", gmode,
            "+map", str(merged.get("start_map") or "de_dust2"),
        ]
        if merged.get("gslt_token"):
            cmd.extend(["+sv_setsteamaccount", str(merged["gslt_token"])])
        if merged.get("workshop_collection_id"):
            cmd.extend(["+host_workshop_collection", str(merged["workshop_collection_id"])])
        cmd.extend(["+exec", "server.cfg"])
        return cmd, {}

    def stop_command(self, sdir: Path, srv: dict[str, Any]) -> str:
        return "quit"

    def send_command(self, sdir: Path, srv: dict[str, Any], rt: Any, cmd: str) -> str:
        cfg = read_game_cfg(srv)
        if self._cfg_file(sdir).is_file():
            try:
                cfg = {**cfg, **json.loads(self._cfg_file(sdir).read_text(encoding="utf-8"))}
            except Exception:
                pass
        rcon_pw = str(cfg.get("rcon_password") or "")
        if rcon_pw:
            try:
                out = rcon_client.source_rcon_command("127.0.0.1", int(srv["port"]), rcon_pw, cmd)
                if out:
                    for line in out.splitlines():
                        rt.append_line(f"[RCON] {line}")
                return "rcon"
            except Exception:
                pass
        return "stdin"

    def poll_status(self, sdir: Path, srv: dict[str, Any], rt: Any) -> dict[str, Any] | None:
        info = rcon_client.a2s_query_info("127.0.0.1", int(srv["port"]), timeout=2.0)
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
            "start_map": str(cfg.get("start_map") or "de_dust2"),
            "maxplayers": int(cfg.get("maxplayers") or 12),
            "gslt_token": str(cfg.get("gslt_token") or ""),
            "workshop_collection_id": str(cfg.get("workshop_collection_id") or ""),
            "rcon_password": str(cfg.get("rcon_password") or ""),
            "sv_password": str(cfg.get("sv_password") or ""),
            "sv_lan": bool(cfg.get("sv_lan", False)),
            "sv_cheats": bool(cfg.get("sv_cheats", False)),
            "mp_freezetime": int(cfg.get("mp_freezetime") if cfg.get("mp_freezetime") is not None else 5),
            "mp_maxrounds": int(cfg.get("mp_maxrounds") or 24),
        }
        fields = [
            {"key": "hostname", "label": "Hostname", "type": "text", "cat": "Server"},
            {"key": "start_map", "label": "Starting Map", "type": "text", "cat": "Server"},
            {"key": "maxplayers", "label": "Max Players", "type": "number", "min": 2, "max": 64, "cat": "Server"},
            {"key": "gslt_token", "label": "Steam GSLT Token", "type": "text", "cat": "Security"},
            {"key": "workshop_collection_id", "label": "Workshop Collection ID", "type": "text", "cat": "Workshop"},
            {"key": "rcon_password", "label": "RCON Password", "type": "text", "cat": "Security"},
            {"key": "sv_password", "label": "Join Password", "type": "text", "cat": "Security"},
            {"key": "sv_lan", "label": "LAN Only (sv_lan)", "type": "bool", "cat": "Server"},
            {"key": "sv_cheats", "label": "Allow Cheats (sv_cheats)", "type": "bool", "cat": "Gameplay"},
            {"key": "mp_freezetime", "label": "Freeze Time (sec)", "type": "number", "min": 0, "max": 60, "cat": "Gameplay"},
            {"key": "mp_maxrounds", "label": "Max Rounds", "type": "number", "min": 1, "max": 100, "cat": "Gameplay"},
        ]
        return {"format": "json", "file": "sanourah-cs2.json + game/csgo/cfg/server.cfg", "fields": fields, "values": values}

    def write_config(self, sdir: Path, srv: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        cur = self.read_config(sdir, srv)["values"]
        cur.update(payload)
        write_json_atomic(self._cfg_file(sdir), cur)
        self._sync_server_cfg(sdir, cur)
        return self.read_config(sdir, srv)


CS2_ADAPTER = CS2Adapter()
