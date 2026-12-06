"""Unified Steam dedicated server downloader (DepotDownloader / steamcmd) & update tracker."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

import runtime_mgr

STEAM_META_FILENAME = ".sanourah-steam.json"
LEGACY_STEAM_META_FILENAME = ".crafty-neko-steam.json"


def read_steam_meta(sdir: Path) -> dict[str, Any]:
    """Read Steam metadata from .sanourah-steam.json, falling back to legacy .crafty-neko-steam.json."""
    for fn in (STEAM_META_FILENAME, LEGACY_STEAM_META_FILENAME):
        p = sdir / fn
        if p.is_file() and not p.is_symlink():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    return {}


def write_steam_meta(sdir: Path, meta: dict[str, Any]) -> None:
    """Persist Steam build/manifest metadata atomically."""
    p = sdir / STEAM_META_FILENAME
    tmp = sdir / f".{STEAM_META_FILENAME}.part"
    tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def fetch_steam_app_info(app_id: int) -> dict[str, Any]:
    """Query SteamCMD public API for latest public branch buildid, timeupdated, and depot manifests."""
    data = runtime_mgr.fetch_json(f"https://api.steamcmd.net/v1/info/{int(app_id)}", timeout=20)
    app_data = (data.get("data") or {}).get(str(int(app_id))) or {}
    depots = app_data.get("depots") or {}
    branches = depots.get("branches") or {}
    pub = branches.get("public") or {}
    manifests: dict[str, str] = {}
    for did, dinfo in depots.items():
        if not isinstance(dinfo, dict) or not str(did).isdigit():
            continue
        gid = ((dinfo.get("manifests") or {}).get("public") or {}).get("gid")
        if gid:
            manifests[str(did)] = str(gid)
    return {
        "app_id": int(app_id),
        "buildid": str(pub.get("buildid") or ""),
        "timeupdated": str(pub.get("timeupdated") or ""),
        "manifests": manifests,
    }


def download_steam_app(
    app_id: int,
    dest_dir: Path,
    log_cb: Callable[[str], None] | None = None,
    *,
    depots: list[int] | None = None,
    os_name: str = "linux",
    username: str = "",
    password: str = "",
    beta: str = "",
) -> dict[str, Any]:
    """Download or update a Steam AppID into dest_dir using DepotDownloader (or steamcmd fallback)."""
    def _log(msg: str) -> None:
        if log_cb:
            log_cb(msg)

    dest_dir.mkdir(parents=True, exist_ok=True)
    dd_bin = runtime_mgr.ensure_depotdownloader(log_cb=log_cb)
    cmd = [
        str(dd_bin),
        "-app",
        str(int(app_id)),
        "-os",
        os_name,
        "-dir",
        str(dest_dir),
        "-validate",
        "-max-downloads",
        "8",
    ]
    if depots:
        for d in depots:
            cmd.extend(["-depot", str(int(d))])
    if beta:
        cmd.extend(["-beta", beta])
    if username and password:
        cmd.extend(["-username", username, "-password", password])

    _log(f"[Sanourah] Downloading Steam AppID {int(app_id)} via DepotDownloader...")
    env = os.environ.copy()
    env.setdefault("DOTNET_CLI_TELEMETRY_OPTOUT", "1")
    proc = subprocess.Popen(
        cmd,
        cwd=str(dest_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )
    assert proc.stdout is not None
    tail: list[str] = []
    manifest_seen = ""
    try:
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            if line:
                tail.append(line)
                if len(tail) > 40:
                    tail = tail[-40:]
                m = re.search(r"Got depot manifest\s+(\d+)", line)
                if m:
                    manifest_seen = m.group(1)
                if "%" in line or "Got depot" in line or "Validating" in line or "Downloading" in line or "Error" in line:
                    _log(f"[DepotDownloader] {line}")
        rc = proc.wait(timeout=1800)
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass

    if rc != 0:
        err_snip = " | ".join(tail[-4:]) if tail else f"exit code {rc}"
        raise RuntimeError(f"Steam AppID {app_id} download failed: {err_snip}")

    info: dict[str, Any] = {}
    try:
        info = fetch_steam_app_info(app_id)
    except Exception:
        info = {"app_id": int(app_id), "buildid": "", "timeupdated": "", "manifests": {}}
    if manifest_seen and not info.get("manifest_seen"):
        info["manifest_seen"] = manifest_seen
    write_steam_meta(dest_dir, info)
    return info
