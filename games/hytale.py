"""Hytale Dedicated Server adapter (Official Hytale Downloader CLI + Java 25 + config.json)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Callable

import runtime_mgr
from games.base import GameAdapter, read_game_cfg, write_json_atomic

HYTALE_DOWNLOADER_ZIP_URL = "https://downloader.hytale.com/hytale-downloader.zip"


def _extract_zip_safe(zip_path: Path, dest_dir: Path) -> None:
    dest_real = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for zi in zf.infolist():
            if zi.is_dir():
                continue
            rel = zi.filename.replace("\\", "/").lstrip("/")
            if not rel or ".." in Path(rel).parts:
                continue
            target = (dest_real / rel).resolve()
            if target != dest_real and not str(target).startswith(str(dest_real) + os.sep):
                raise RuntimeError(f"Unsafe path in archive: {zi.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(zi, "r") as sf, open(target, "wb") as df:
                shutil.copyfileobj(sf, df)
            if "hytale-downloader" in target.name:
                os.chmod(target, 0o755)


class HytaleAdapter(GameAdapter):
    def __init__(self) -> None:
        super().__init__(
            id="hytale",
            name="Hytale",
            category="Sandbox",
            tagline="Official Hytale Java 25 dedicated server (QUIC UDP 5520) with world & OAuth2 auth.",
            software_ids=("hytale",),
            variants=[
                {"id": "release", "label": "Release", "desc": "Official release patchline"},
                {"id": "pre-release", "label": "Pre-Release", "desc": "Early test builds"},
            ],
            default_port=5520,
            port_protocol="UDP",
            default_ram_mb=4096,
            min_ram_mb=2048,
            max_ram_mb=16384,
            min_disk_mb=4000,
            disk_hint="~3–5 GB (Java 25 included)",
            runtime_type="java",
            requires_eula=False,
            limitations=[
                "Requires a valid Hytale account license. First download & first server boot require completing the OAuth2 device login URL shown in the Console (`/auth login device`).",
                "Stop the server before editing config.json (Hytale overwrites config.json on shutdown).",
            ],
            capabilities={
                "console_transport": "stdin",
                "supports_addons": True,
                "supports_worlds": False,
                "supports_properties": True,
                "supports_players": False,
                "supports_updates": True,
                "supports_motd": True,
                "supports_modpack_updater": False,
            },
            extra_fields=[
                {"key": "motd", "label": "MOTD", "type": "text", "default": "Hosted on Sanourah", "placeholder": "Welcome to Hytale!"},
                {"key": "max_players", "label": "Max Players", "type": "number", "default": 50, "min": 1, "max": 500},
                {"key": "gamemode", "label": "Default GameMode", "type": "select", "default": "Adventure", "options": [{"value": "Adventure", "label": "Adventure"}, {"value": "Creative", "label": "Creative"}]},
                {"key": "password", "label": "Server Password (optional)", "type": "text", "default": "", "placeholder": "Leave blank for open"},
            ],
            default_shortcuts=[
                {"label": "auth device", "cmd": "/auth login device"},
                {"label": "stop", "cmd": "/stop"},
                {"label": "whitelist", "cmd": "/whitelist list"},
            ],
        )

    def _find_server_jar(self, sdir: Path) -> Path | None:
        for cand in (sdir / "Server" / "HytaleServer.jar", sdir / "HytaleServer.jar"):
            if cand.is_file():
                return cand
        return None

    def _downloader_bin(self, sdir: Path) -> Path | None:
        inst_dir = sdir / "installer"
        if not inst_dir.is_dir():
            return None
        for p in sorted(inst_dir.rglob("hytale-downloader*")):
            if p.is_file() and "linux" in p.name.lower() and not p.name.endswith(".zip"):
                return p
        return None

    def _seed_configs(self, sdir: Path, srv: dict[str, Any], game_cfg: dict[str, Any]) -> None:
        root_cfg_p = sdir / "config.json"
        if not root_cfg_p.is_file():
            write_json_atomic(
                root_cfg_p,
                {
                    "Version": 3,
                    "ServerName": srv["name"],
                    "MOTD": str(game_cfg.get("motd") or "Hosted on Sanourah"),
                    "Password": str(game_cfg.get("password") or ""),
                    "MaxPlayers": max(1, int(game_cfg.get("max_players") or 50)),
                    "MaxViewRadius": 32,
                    "RequireJoinPermission": False,
                    "Defaults": {
                        "World": "default",
                        "GameMode": str(game_cfg.get("gamemode") or "Adventure"),
                    },
                },
            )
        world_cfg_p = sdir / "universe" / "worlds" / "default" / "config.json"
        if not world_cfg_p.is_file():
            write_json_atomic(
                world_cfg_p,
                {
                    "GameplayConfig": "Default",
                    "IsPvpEnabled": False,
                    "IsFallDamageEnabled": True,
                    "IsGameTimePaused": False,
                    "IsSpawningNPC": True,
                    "IsSpawnMarkersEnabled": True,
                    "IsAllNPCFrozen": False,
                    "IsSavingPlayers": True,
                    "IsSavingChunks": True,
                    "HardcoreMode": "None",
                },
            )

    def install(
        self,
        sdir: Path,
        srv: dict[str, Any],
        game_cfg: dict[str, Any],
        log_cb: Callable[[str], None],
    ) -> dict[str, Any]:
        runtime_mgr.ensure_java(25, log_cb=log_cb)
        patchline = str(game_cfg.get("variant") or "release").lower()
        if patchline not in ("release", "pre-release"):
            patchline = "release"

        inst_dir = sdir / "installer"
        inst_dir.mkdir(parents=True, exist_ok=True)
        tmp_zip = sdir / ".hytale-downloader.zip"
        log_cb("[Sanourah] Downloading official Hytale Downloader CLI...")
        runtime_mgr.download_file(HYTALE_DOWNLOADER_ZIP_URL, tmp_zip)
        try:
            _extract_zip_safe(tmp_zip, inst_dir)
        finally:
            tmp_zip.unlink(missing_ok=True)

        dl_bin = self._downloader_bin(sdir)
        if dl_bin and not self._find_server_jar(sdir):
            game_zip = sdir / "hytale-game.zip"
            cmd = [str(dl_bin), "-download-path", str(game_zip)]
            if patchline == "pre-release":
                cmd.extend(["-patchline", "pre-release"])
            log_cb("[Sanourah] Running Hytale Downloader — watch below for the OAuth2 login URL if prompted...")
            proc = subprocess.Popen(
                cmd,
                cwd=str(inst_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            assert proc.stdout is not None
            try:
                for raw in proc.stdout:
                    line = raw.rstrip("\r\n")
                    if line:
                        log_cb(f"[HytaleDownloader] {line}")
                rc = proc.wait(timeout=1800)
            finally:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
            if rc != 0 or not game_zip.is_file():
                raise RuntimeError(
                    "Hytale download did not complete (OAuth2 authorization may have timed out or been cancelled). "
                    "You can also upload/copy Server/HytaleServer.jar & Assets.zip into this server folder."
                )
            try:
                _extract_zip_safe(game_zip, sdir)
            finally:
                game_zip.unlink(missing_ok=True)

        self._seed_configs(sdir, srv, game_cfg)
        jar_p = self._find_server_jar(sdir)
        launch_target = "Server/HytaleServer.jar" if (jar_p and jar_p.parent.name == "Server") else "HytaleServer.jar"
        return {
            "launch_mode": "jar",
            "launch_target": launch_target,
            "java_major": 25,
            "version": patchline,
            "game_cfg": {**game_cfg, "variant": patchline},
            "extra_ports": {},
        }

    def check_update(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        dl_bin = self._downloader_bin(sdir)
        if not dl_bin:
            return {"update_available": False, "note": "Hytale Downloader CLI not found in installer/."}
        res = subprocess.run([str(dl_bin), "-check-update"], capture_output=True, text=True, timeout=20)
        out = (res.stdout or res.stderr or "").strip()
        return {"update_available": "update available" in out.lower(), "note": out[:200]}

    def build_launch(self, sdir: Path, srv: dict[str, Any], game_cfg: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
        java_bin = runtime_mgr.ensure_java(25)
        jar_p = self._find_server_jar(sdir)
        if not jar_p:
            raise FileNotFoundError("HytaleServer.jar not found.")
        assets_p = sdir / "Assets.zip"
        mem = max(2048, int(srv.get("memory_mb") or 4096))
        cmd = [str(java_bin), f"-Xms{min(2048, mem)}M", f"-Xmx{mem}M"]
        aot_p = jar_p.parent / "HytaleServer.aot"
        if aot_p.is_file():
            cmd.append(f"-XX:AOTCache={aot_p}")
        cmd.extend(["-jar", str(jar_p)])
        if assets_p.is_file():
            cmd.extend(["--assets", str(assets_p)])
        cmd.extend(["--bind", f"0.0.0.0:{int(srv['port'])}"])
        return cmd, {}

    def stop_command(self, sdir: Path, srv: dict[str, Any]) -> str:
        return "/stop"

    def read_config(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        root_p = sdir / "config.json"
        root: dict[str, Any] = {}
        if root_p.is_file():
            try:
                root = json.loads(root_p.read_text(encoding="utf-8"))
            except Exception:
                root = {}
        defs = root.get("Defaults") if isinstance(root.get("Defaults"), dict) else {}
        world_name = str(defs.get("World") or "default")
        world_p = sdir / "universe" / "worlds" / world_name / "config.json"
        world: dict[str, Any] = {}
        if world_p.is_file():
            try:
                world = json.loads(world_p.read_text(encoding="utf-8"))
            except Exception:
                world = {}
        values = {
            "ServerName": str(root.get("ServerName") or srv["name"]),
            "MOTD": str(root.get("MOTD") or ""),
            "Password": str(root.get("Password") or ""),
            "MaxPlayers": int(root.get("MaxPlayers") or 50),
            "MaxViewRadius": int(root.get("MaxViewRadius") or 32),
            "RequireJoinPermission": bool(root.get("RequireJoinPermission", False)),
            "DefaultWorld": world_name,
            "DefaultGameMode": str(defs.get("GameMode") or "Adventure"),
            "IsPvpEnabled": bool(world.get("IsPvpEnabled", False)),
            "IsFallDamageEnabled": bool(world.get("IsFallDamageEnabled", True)),
            "IsGameTimePaused": bool(world.get("IsGameTimePaused", False)),
            "IsSpawningNPC": bool(world.get("IsSpawningNPC", True)),
            "HardcoreMode": str(world.get("HardcoreMode") or "None"),
        }
        fields = [
            {"key": "ServerName", "label": "Server Name", "type": "text", "cat": "Server"},
            {"key": "MOTD", "label": "MOTD", "type": "text", "cat": "Server"},
            {"key": "Password", "label": "Password", "type": "text", "cat": "Security"},
            {"key": "MaxPlayers", "label": "Max Players", "type": "number", "min": 1, "max": 500, "cat": "Server"},
            {"key": "MaxViewRadius", "label": "Max View Radius", "type": "number", "min": 4, "max": 64, "cat": "Server"},
            {"key": "RequireJoinPermission", "label": "Require Whitelist", "type": "bool", "cat": "Security"},
            {"key": "DefaultWorld", "label": "Default World", "type": "text", "cat": "World"},
            {"key": "DefaultGameMode", "label": "Default GameMode", "type": "select", "options": [{"value": "Adventure", "label": "Adventure"}, {"value": "Creative", "label": "Creative"}], "cat": "World"},
            {"key": "IsPvpEnabled", "label": "PvP Enabled", "type": "bool", "cat": "World"},
            {"key": "IsFallDamageEnabled", "label": "Fall Damage", "type": "bool", "cat": "World"},
            {"key": "IsGameTimePaused", "label": "Pause Day/Night Cycle", "type": "bool", "cat": "World"},
            {"key": "IsSpawningNPC", "label": "Spawn NPCs", "type": "bool", "cat": "World"},
            {"key": "HardcoreMode", "label": "Hardcore Mode", "type": "select", "options": [{"value": "None", "label": "None"}, {"value": "PerPlayer", "label": "PerPlayer"}, {"value": "Global", "label": "Global"}], "cat": "World"},
        ]
        return {"format": "json", "file": "config.json + universe/worlds/*/config.json", "fields": fields, "values": values}

    def write_config(self, sdir: Path, srv: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        root_p = sdir / "config.json"
        root = json.loads(root_p.read_text(encoding="utf-8")) if root_p.is_file() else {}
        for k in ("ServerName", "MOTD", "Password"):
            if k in payload:
                root[k] = str(payload[k])
        for k in ("MaxPlayers", "MaxViewRadius"):
            if k in payload:
                root[k] = max(1, int(payload[k]))
        if "RequireJoinPermission" in payload:
            root["RequireJoinPermission"] = bool(payload["RequireJoinPermission"])
        defs = root.get("Defaults") if isinstance(root.get("Defaults"), dict) else {}
        if "DefaultWorld" in payload:
            defs["World"] = re.sub(r"[^a-zA-Z0-9._-]+", "", str(payload["DefaultWorld"])) or "default"
        if "DefaultGameMode" in payload:
            defs["GameMode"] = str(payload["DefaultGameMode"])
        root["Defaults"] = defs
        write_json_atomic(root_p, root)

        wname = str(defs.get("World") or "default")
        world_p = sdir / "universe" / "worlds" / wname / "config.json"
        world = json.loads(world_p.read_text(encoding="utf-8")) if world_p.is_file() else {}
        for k in ("IsPvpEnabled", "IsFallDamageEnabled", "IsGameTimePaused", "IsSpawningNPC"):
            if k in payload:
                world[k] = bool(payload[k])
        if "HardcoreMode" in payload:
            world["HardcoreMode"] = str(payload["HardcoreMode"])
        write_json_atomic(world_p, world)
        return self.read_config(sdir, srv)

    def mods_dir(self, sdir: Path, srv: dict[str, Any]) -> Path | None:
        d = sdir / "mods"
        d.mkdir(exist_ok=True)
        return d

    def mod_extensions(self) -> tuple[str, ...]:
        return (".zip", ".jar")


HYTALE_ADAPTER = HytaleAdapter()
