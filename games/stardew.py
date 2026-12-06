"""Stardew Valley Dedicated Host Adapter (Docker JunimoServer or Xvfb + SMAPI + Always On Server)."""

from __future__ import annotations

import json
import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Callable

import runtime_mgr
import steam_mgr
from games.base import GameAdapter, read_game_cfg, write_json_atomic

STARDEW_APP_ID = 413150
SMAPI_RELEASE_API = "https://api.github.com/repos/Pathoschild/SMAPI/releases/latest"


class StardewAdapter(GameAdapter):
    def __init__(self) -> None:
        super().__init__(
            id="stardew",
            name="Stardew Valley",
            category="Co-op",
            tagline="24/7 multiplayer host via JunimoServer (Docker) or Xvfb + SMAPI + Always On Server.",
            software_ids=("stardew",),
            variants=[
                {"id": "junimo_docker", "label": "JunimoServer (Docker)", "desc": "Containerized Xvfb + SMAPI"},
                {"id": "xvfb_smapi", "label": "Native Xvfb + SMAPI", "desc": "Direct Linux Xvfb host"},
            ],
            default_port=24642,
            port_protocol="UDP",
            default_ram_mb=2048,
            min_ram_mb=1024,
            max_ram_mb=8192,
            min_disk_mb=1500,
            disk_hint="~1–2 GB (requires Docker or Xvfb + Steam account)",
            runtime_type="docker_or_xvfb",
            requires_eula=False,
            limitations=[
                "ConcernedApe does not publish an official headless binary; Linux hosting uses Xvfb + SMAPI host-bot (or JunimoServer Docker).",
                "Requires a Steam account that owns Stardew Valley (anonymous Steam downloads are not permitted by Valve).",
                "World progress only saves when players sleep at the end of an in-game day; mid-day crashes roll back to morning.",
            ],
            capabilities={
                "console_transport": "stdin",
                "supports_addons": True,
                "supports_worlds": False,
                "supports_properties": True,
                "supports_players": False,
                "supports_updates": False,
                "supports_motd": False,
                "supports_modpack_updater": False,
            },
            extra_fields=[
                {"key": "farm_name", "label": "Farm Name", "type": "text", "default": "SanourahFarm", "placeholder": "SanourahFarm"},
                {"key": "max_cabins", "label": "Starting Cabins (1–7)", "type": "number", "default": 3, "min": 1, "max": 7},
                {"key": "steam_username", "label": "Steam Username (for game download)", "type": "text", "default": "", "placeholder": "Required if not pre-copied"},
                {"key": "steam_password", "label": "Steam Password (used only during install)", "type": "password", "default": "", "placeholder": "Never saved to disk"},
            ],
            default_shortcuts=[
                {"label": "help", "cmd": "help"},
                {"label": "world_settime 0600", "cmd": "world_settime 0600"},
            ],
        )

    def preflight_check(self, dest_dir: Path | None = None) -> dict[str, Any]:
        res = super().preflight_check(dest_dir)
        has_docker = shutil.which("docker") is not None
        has_xvfb = shutil.which("xvfb-run") is not None
        if not has_docker and not has_xvfb:
            res["missing_deps"].extend(["docker", "xvfb-run"])
            res["blockers"].append(
                "Requires either `docker` (for JunimoServer) or `xvfb-run` (for native Xvfb + SMAPI) installed on this Linux host."
            )
            res["ok"] = False
        return res

    def _cfg_file(self, sdir: Path) -> Path:
        return sdir / "sanourah-stardew.json"

    def install(
        self,
        sdir: Path,
        srv: dict[str, Any],
        game_cfg: dict[str, Any],
        log_cb: Callable[[str], None],
    ) -> dict[str, Any]:
        variant = str(game_cfg.get("variant") or "junimo_docker").lower()
        has_docker = shutil.which("docker") is not None
        has_xvfb = shutil.which("xvfb-run") is not None
        if variant == "junimo_docker" and not has_docker and has_xvfb:
            variant = "xvfb_smapi"
        elif variant == "xvfb_smapi" and not has_xvfb and has_docker:
            variant = "junimo_docker"

        if variant == "junimo_docker":
            if not has_docker:
                raise RuntimeError("Docker is not installed on this host (required for JunimoServer).")
            (sdir / "saves").mkdir(exist_ok=True)
            (sdir / "mods").mkdir(exist_ok=True)
            compose = (
                "services:\n"
                "  stardew:\n"
                "    image: sdtdserver/junimo-server:latest\n"
                f"    container_name: sanourah-{srv['id']}\n"
                "    ports:\n"
                f"      - \"{int(srv['port'])}:24642/udp\"\n"
                "    volumes:\n"
                "      - ./saves:/root/.config/StardewValley/Saves\n"
                "      - ./mods:/data/Stardew/Mods\n"
                "    restart: unless-stopped\n"
            )
            (sdir / "docker-compose.yml").write_text(compose, encoding="utf-8")
            launch_target = "docker-compose.yml"
        else:
            if not has_xvfb:
                raise RuntimeError("`xvfb-run` is not installed on this host (sudo apt install xvfb).")
            s_user = str(game_cfg.get("steam_username") or "").strip()
            s_pass = str(game_cfg.get("steam_password") or "")
            if not (sdir / "Stardew Valley").is_file() and not (sdir / "StardewModdingAPI").is_file():
                if not s_user or not s_pass:
                    raise RuntimeError(
                        "Stardew Valley requires a Steam account that owns the game (enter Steam credentials or copy game files into the server folder)."
                    )
                steam_mgr.download_steam_app(
                    STARDEW_APP_ID,
                    sdir,
                    log_cb=log_cb,
                    username=s_user,
                    password=s_pass,
                )
            (sdir / "Mods").mkdir(exist_ok=True)
            launch_target = "StardewModdingAPI"

        # Never persist Steam password into game_cfg!
        safe_cfg = {
            "variant": variant,
            "farm_name": re.sub(r"[^a-zA-Z0-9 _-]+", "", str(game_cfg.get("farm_name") or "SanourahFarm")).strip() or "SanourahFarm",
            "max_cabins": max(1, min(7, int(game_cfg.get("max_cabins") or 3))),
            "pause_when_empty": True,
            "auto_sleep_time": "2200",
        }
        write_json_atomic(self._cfg_file(sdir), safe_cfg)
        return {
            "launch_mode": "binary",
            "launch_target": launch_target,
            "version": variant,
            "game_cfg": safe_cfg,
            "extra_ports": {},
        }

    def build_launch(self, sdir: Path, srv: dict[str, Any], game_cfg: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
        variant = str(game_cfg.get("variant") or "junimo_docker").lower()
        if variant == "junimo_docker":
            docker_bin = shutil.which("docker")
            if not docker_bin:
                raise RuntimeError("Docker is not installed on this host.")
            return [docker_bin, "compose", "-f", str(sdir / "docker-compose.yml"), "up", "--abort-on-container-exit"], {}
        xvfb_bin = shutil.which("xvfb-run")
        if not xvfb_bin:
            raise RuntimeError("xvfb-run is not installed on this host.")
        smapi_bin = sdir / "StardewModdingAPI"
        if not smapi_bin.is_file():
            raise FileNotFoundError("StardewModdingAPI binary not found.")
        return [xvfb_bin, "-a", str(smapi_bin)], {}

    def stop_command(self, sdir: Path, srv: dict[str, Any]) -> str:
        return "exit"

    def read_config(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        cfg = read_game_cfg(srv)
        if self._cfg_file(sdir).is_file():
            try:
                cfg = {**cfg, **json.loads(self._cfg_file(sdir).read_text(encoding="utf-8"))}
            except Exception:
                pass
        values = {
            "farm_name": str(cfg.get("farm_name") or "SanourahFarm"),
            "max_cabins": int(cfg.get("max_cabins") or 3),
            "pause_when_empty": bool(cfg.get("pause_when_empty", True)),
            "auto_sleep_time": str(cfg.get("auto_sleep_time") or "2200"),
        }
        fields = [
            {"key": "farm_name", "label": "Farm Name", "type": "text", "cat": "Farm"},
            {"key": "max_cabins", "label": "Starting Cabins (1–7)", "type": "number", "min": 1, "max": 7, "cat": "Farm"},
            {"key": "pause_when_empty", "label": "Pause Time When Empty", "type": "bool", "cat": "Automation"},
            {"key": "auto_sleep_time", "label": "Bot Auto-Sleep Time (HHMM)", "type": "text", "cat": "Automation"},
        ]
        return {"format": "json", "file": "sanourah-stardew.json", "fields": fields, "values": values}

    def write_config(self, sdir: Path, srv: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        cur = self.read_config(sdir, srv)["values"]
        cur.update(payload)
        write_json_atomic(self._cfg_file(sdir), cur)
        return self.read_config(sdir, srv)

    def mods_dir(self, sdir: Path, srv: dict[str, Any]) -> Path | None:
        d = sdir / ("mods" if (sdir / "docker-compose.yml").is_file() else "Mods")
        d.mkdir(exist_ok=True)
        return d

    def mod_extensions(self) -> tuple[str, ...]:
        return (".zip",)


STARDEW_ADAPTER = StardewAdapter()
