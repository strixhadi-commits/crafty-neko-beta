"""Terraria & TShock Dedicated Server adapter (official Linux ZIP + TShock GitHub release)."""

from __future__ import annotations

import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Callable

import runtime_mgr
from games.base import GameAdapter, read_game_cfg

TERRARIA_OFFICIAL_FALLBACK_URL = "https://terraria.org/api/download/pc-dedicated-server/terraria-server-1449.zip"
TERRARIA_DOWNLOAD_PAGE_API = "https://terraria.org/api/get/dedicated-servers-names"
TSHOCK_RELEASES_API = "https://api.github.com/repos/Pryaxis/TShock/releases/latest"


def _discover_official_terraria_url() -> tuple[str, str]:
    try:
        names = runtime_mgr.fetch_json(TERRARIA_DOWNLOAD_PAGE_API, timeout=12)
        if isinstance(names, list) and names:
            fname = str(names[0]).strip()
            if fname.endswith(".zip") and "/" not in fname:
                ver_m = re.search(r"(\d+)", fname)
                ver = ver_m.group(1) if ver_m else "latest"
                return f"https://terraria.org/api/download/pc-dedicated-server/{fname}", ver
    except Exception:
        pass
    return TERRARIA_OFFICIAL_FALLBACK_URL, "1449"


def _discover_tshock_linux_url() -> tuple[str, str]:
    rel = runtime_mgr.fetch_json(TSHOCK_RELEASES_API, timeout=15)
    tag = str(rel.get("tag_name") or "latest")
    for asset in rel.get("assets") or []:
        name = str(asset.get("name") or "")
        low = name.lower()
        if "linux" in low and ("x64" in low or "amd64" in low) and low.endswith(".zip"):
            url = str(asset.get("browser_download_url") or "")
            if url:
                return url, tag
    raise RuntimeError("Could not find a TShock Linux x64 release asset on GitHub.")


def _extract_terraria_linux_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_real = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > 25000:
            raise RuntimeError("Terraria archive has too many entries.")
        # Official Terraria ZIP nests Linux files under '<ver>/Linux/...'
        linux_prefix = ""
        for zi in infos:
            norm = zi.filename.replace("\\", "/")
            m = re.match(r"^([^/]+/Linux/)(.+)$", norm)
            if m:
                linux_prefix = m.group(1)
                break
        for zi in infos:
            if zi.is_dir():
                continue
            norm = zi.filename.replace("\\", "/").lstrip("/")
            if linux_prefix:
                if not norm.startswith(linux_prefix):
                    continue
                rel = norm[len(linux_prefix):]
            else:
                rel = norm
            if not rel or ".." in Path(rel).parts:
                continue
            target = (dest_real / rel).resolve()
            if target != dest_real and not str(target).startswith(str(dest_real) + os.sep):
                raise RuntimeError(f"Unsafe Terraria archive path: {zi.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(zi, "r") as src_f, open(target, "wb") as out_f:
                shutil.copyfileobj(src_f, out_f)
            if target.name in ("TerrariaServer", "TerrariaServer.bin.x86_64", "TShock.Server"):
                os.chmod(target, 0o755)


class TerrariaAdapter(GameAdapter):
    def __init__(self) -> None:
        super().__init__(
            id="terraria",
            name="Terraria",
            category="Sandbox",
            tagline="Official Linux dedicated server or TShock (plugins/permissions) with world gen.",
            software_ids=("terraria",),
            variants=[
                {"id": "vanilla", "label": "Vanilla Official", "desc": "Official Terraria Linux"},
                {"id": "tshock", "label": "TShock", "desc": "Plugin & permission API"},
            ],
            default_port=7777,
            port_protocol="TCP+UDP",
            default_ram_mb=1024,
            min_ram_mb=512,
            max_ram_mb=8192,
            min_disk_mb=150,
            disk_hint="~60–150 MB (no Steam needed)",
            runtime_type="native",
            requires_eula=False,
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
                {"key": "worldname", "label": "World Name", "type": "text", "default": "SanourahWorld", "placeholder": "SanourahWorld"},
                {
                    "key": "autocreate",
                    "label": "World Size",
                    "type": "select",
                    "default": "2",
                    "options": [{"value": "1", "label": "Small"}, {"value": "2", "label": "Medium"}, {"value": "3", "label": "Large"}],
                },
                {
                    "key": "difficulty",
                    "label": "Difficulty",
                    "type": "select",
                    "default": "0",
                    "options": [
                        {"value": "0", "label": "Classic"},
                        {"value": "1", "label": "Expert"},
                        {"value": "2", "label": "Master"},
                        {"value": "3", "label": "Journey"},
                    ],
                },
                {"key": "maxplayers", "label": "Max Players", "type": "number", "default": 16, "min": 1, "max": 255},
                {"key": "password", "label": "Server Password (optional)", "type": "text", "default": "", "placeholder": "Leave blank for open"},
            ],
            default_shortcuts=[
                {"label": "playing", "cmd": "playing"},
                {"label": "save", "cmd": "save"},
                {"label": "noon", "cmd": "noon"},
                {"label": "dawn", "cmd": "dawn"},
                {"label": "exit", "cmd": "exit"},
            ],
        )

    def _find_binary(self, sdir: Path, variant: str) -> Path | None:
        candidates = (
            ("TShock.Server", "TerrariaServer.bin.x86_64", "TerrariaServer")
            if variant == "tshock"
            else ("TerrariaServer.bin.x86_64", "TerrariaServer", "TShock.Server")
        )
        for name in candidates:
            p = sdir / name
            if p.is_file():
                return p
        return None

    def _write_serverconfig(self, sdir: Path, values: dict[str, Any]) -> None:
        worlds_dir = sdir / "worlds"
        worlds_dir.mkdir(exist_ok=True)
        wname = re.sub(r"[^a-zA-Z0-9._ -]+", "", str(values.get("worldname") or "SanourahWorld")).strip() or "SanourahWorld"
        lines = [
            f"port={int(values.get('port') or 7777)}",
            f"maxplayers={max(1, min(255, int(values.get('maxplayers') or 16)))}",
            f"password={str(values.get('password') or '').replace(chr(10), '')}",
            f"motd={str(values.get('motd') or 'Hosted on Sanourah').replace(chr(10), '')}",
            f"worldpath={worlds_dir}",
            f"worldname={wname}",
            f"world={worlds_dir / (wname + '.wld')}",
            f"autocreate={str(values.get('autocreate') or '2')}",
            f"difficulty={str(values.get('difficulty') or '0')}",
            f"seed={str(values.get('seed') or '').replace(chr(10), '')}",
            f"npcstream={int(values.get('npcstream') or 60)}",
            f"upnp={1 if values.get('upnp') else 0}",
            f"secure={1 if values.get('secure', True) else 0}",
            f"language={str(values.get('language') or 'en-US')}",
        ]
        (sdir / "serverconfig.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def install(
        self,
        sdir: Path,
        srv: dict[str, Any],
        game_cfg: dict[str, Any],
        log_cb: Callable[[str], None],
    ) -> dict[str, Any]:
        variant = str(game_cfg.get("variant") or "vanilla").lower()
        if variant == "tshock":
            url, ver = _discover_tshock_linux_url()
        else:
            variant = "vanilla"
            url, ver = _discover_official_terraria_url()

        tmp_zip = sdir / ".terraria-dl.zip"
        log_cb(f"[Sanourah] Downloading Terraria ({variant} {ver}) Linux dedicated server...")
        runtime_mgr.download_file(url, tmp_zip)
        try:
            _extract_terraria_linux_zip(tmp_zip, sdir)
        finally:
            tmp_zip.unlink(missing_ok=True)

        bin_p = self._find_binary(sdir, variant)
        if not bin_p:
            raise RuntimeError("Terraria server binary not found after extraction.")
        os.chmod(bin_p, 0o755)
        if variant == "tshock":
            (sdir / "ServerPlugins").mkdir(exist_ok=True)

        self._write_serverconfig(
            sdir,
            {
                "port": int(srv["port"]),
                "maxplayers": int(game_cfg.get("maxplayers") or 16),
                "password": game_cfg.get("password") or "",
                "motd": game_cfg.get("motd") or "Hosted on Sanourah",
                "worldname": game_cfg.get("worldname") or "SanourahWorld",
                "autocreate": game_cfg.get("autocreate") or "2",
                "difficulty": game_cfg.get("difficulty") or "0",
            },
        )
        return {
            "launch_mode": "binary",
            "launch_target": bin_p.name,
            "version": ver,
            "game_cfg": {**game_cfg, "variant": variant},
            "extra_ports": {},
        }

    def check_update(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        cfg = read_game_cfg(srv)
        variant = str(cfg.get("variant") or "vanilla").lower()
        installed = str(srv.get("mc_version") or "")
        if variant == "tshock":
            _, latest = _discover_tshock_linux_url()
        else:
            _, latest = _discover_official_terraria_url()
        return {
            "installed_version": installed,
            "latest_version": latest,
            "update_available": bool(latest and installed and latest != installed),
        }

    def apply_update(self, sdir: Path, srv: dict[str, Any], log_cb: Callable[[str], None]) -> dict[str, Any]:
        cfg = read_game_cfg(srv)
        variant = str(cfg.get("variant") or "vanilla").lower()
        url, ver = _discover_tshock_linux_url() if variant == "tshock" else _discover_official_terraria_url()
        tmp_zip = sdir / ".terraria-upd.zip"
        log_cb(f"[Sanourah] Updating Terraria ({variant}) to {ver}...")
        runtime_mgr.download_file(url, tmp_zip)
        try:
            _extract_terraria_linux_zip(tmp_zip, sdir)
        finally:
            tmp_zip.unlink(missing_ok=True)
        return {"updated": True, "version": ver}

    def build_launch(self, sdir: Path, srv: dict[str, Any], game_cfg: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
        variant = str(game_cfg.get("variant") or "vanilla").lower()
        bin_p = self._find_binary(sdir, variant)
        if not bin_p:
            raise FileNotFoundError("Terraria server binary not found.")
        return [str(bin_p), "-config", str(sdir / "serverconfig.txt")], {}

    def stop_command(self, sdir: Path, srv: dict[str, Any]) -> str:
        return "exit"

    def read_config(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        cfg_p = sdir / "serverconfig.txt"
        raw_vals: dict[str, str] = {}
        if cfg_p.is_file():
            for line in cfg_p.read_text(encoding="utf-8", errors="replace").splitlines():
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                raw_vals[k.strip()] = v.strip()
        values = {
            "worldname": raw_vals.get("worldname", "SanourahWorld"),
            "autocreate": raw_vals.get("autocreate", "2"),
            "difficulty": raw_vals.get("difficulty", "0"),
            "maxplayers": int(raw_vals.get("maxplayers") or 16),
            "password": raw_vals.get("password", ""),
            "motd": raw_vals.get("motd", "Hosted on Sanourah"),
            "seed": raw_vals.get("seed", ""),
            "secure": raw_vals.get("secure", "1") == "1",
        }
        fields = [
            {"key": "worldname", "label": "World Name", "type": "text", "cat": "World"},
            {"key": "autocreate", "label": "Auto-Create Size (1=S, 2=M, 3=L)", "type": "select", "options": [{"value": "1", "label": "Small"}, {"value": "2", "label": "Medium"}, {"value": "3", "label": "Large"}], "cat": "World"},
            {"key": "difficulty", "label": "Difficulty", "type": "select", "options": [{"value": "0", "label": "Classic"}, {"value": "1", "label": "Expert"}, {"value": "2", "label": "Master"}, {"value": "3", "label": "Journey"}], "cat": "Gameplay"},
            {"key": "seed", "label": "World Seed", "type": "text", "cat": "World"},
            {"key": "maxplayers", "label": "Max Players", "type": "number", "min": 1, "max": 255, "cat": "Server"},
            {"key": "password", "label": "Password", "type": "text", "cat": "Security"},
            {"key": "motd", "label": "MOTD", "type": "text", "cat": "Server"},
            {"key": "secure", "label": "Cheat Protection (secure=1)", "type": "bool", "cat": "Security"},
        ]
        return {"format": "kv", "file": "serverconfig.txt", "fields": fields, "values": values}

    def write_config(self, sdir: Path, srv: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        cur = self.read_config(sdir, srv)["values"]
        cur.update(payload)
        cur["port"] = int(srv["port"])
        self._write_serverconfig(sdir, cur)
        return self.read_config(sdir, srv)

    def mods_dir(self, sdir: Path, srv: dict[str, Any]) -> Path | None:
        cfg = read_game_cfg(srv)
        if str(cfg.get("variant") or "").lower() == "tshock" or (sdir / "ServerPlugins").is_dir():
            d = sdir / "ServerPlugins"
            d.mkdir(exist_ok=True)
            return d
        return None

    def mod_extensions(self) -> tuple[str, ...]:
        return (".dll",)


TERRARIA_ADAPTER = TerrariaAdapter()
