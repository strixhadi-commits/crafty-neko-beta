"""Multi-game server lifecycle, adapters, Modrinth/CurseForge packs, imports, safe backups, and files."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import queue
import re
import secrets
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import tarfile
import threading
import time
import urllib.parse
import zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cloud_backup
import db
import games
from games.base import read_extra_ports, read_game_cfg
from games.palworld import poll_palworld_rest_status
import mc_api
import rcon_client
import runtime_mgr
import steam_mgr
import version
import webhooks

BASE_DIR = Path(__file__).resolve().parent
SERVERS_DIR = BASE_DIR / "servers"
BACKUPS_DIR = BASE_DIR / "backups"
TMP_DIR = BASE_DIR / "data" / "tmp"

MAX_CONSOLE_LINES = 800
MAX_EDIT_BYTES = 512 * 1024
MAX_ZIP_EXTRACT_FILES = 30000
MAX_ZIP_EXTRACT_BYTES = 10 * 1024 * 1024 * 1024
ALLOWED_SOFTWARE = games.ALL_SOFTWARE_IDS
ALLOWED_LAUNCH_MODES = ("jar", "args_file", "script", "binary", "custom")
IS_WINDOWS = os.name == "nt"

_PROTECTED_EXTS = (".sh", ".bat", ".cmd", ".jar", ".so", ".dll", ".exe", ".aot")
_PROTECTED_NAMES = frozenset({
    "server.jar", "bedrock_server", "bedrock_server.exe", "palserver-linux-shipping",
    "palserver.exe", "rustdedicated", "terrariaserver", "terrariaserver.bin.x86_64",
    "tshock.server", "factorio", "cs2", "hytaleserver.jar", "stardewmoddingapi",
    "user_jvm_args.txt", "steamclient.so", "docker-compose.yml",
})
_PROTECTED_PREFIXES = ("libraries/", "linux64/", "pal/binaries/", "game/bin/", "bin/x64/")


def _terminate_process_tree(proc: subprocess.Popen[str], force: bool = False) -> None:
    """Terminate or force-kill a server process along with its child process tree."""
    pid = getattr(proc, "pid", None)
    if not pid:
        return
    if not IS_WINDOWS:
        sig = signal.SIGKILL if force else signal.SIGTERM
        try:
            os.killpg(pid, sig)
            return
        except (ProcessLookupError, PermissionError, OSError):
            pass
    else:
        try:
            args = ["taskkill", "/PID", str(pid), "/T"]
            if force:
                args.append("/F")
            res = subprocess.run(args, capture_output=True, timeout=5)
            if res.returncode == 0:
                return
        except Exception:
            pass
    try:
        if force:
            proc.kill()
        else:
            proc.terminate()
    except OSError:
        pass


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:24] or "server"


def _read_json_list(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _infer_java_from_loader_str(ver: str) -> int:
    clean = ver.strip()
    m_nf = re.match(r"^(\d+)\.(\d+)", clean)
    if m_nf:
        maj = int(m_nf.group(1))
        min_v = int(m_nf.group(2))
        if maj >= 26:
            return 25
        if maj == 21:
            return 21
        if maj == 20:
            return 21 if min_v >= 5 else 17
    if clean.startswith(("1.21", "1.20.5", "1.20.6")):
        return 21
    if clean.startswith(("1.20", "1.19", "1.18", "1.17")):
        return 17
    if clean.startswith("1."):
        return 8
    return 21


def _is_port_listening_locally(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.35)
            return s.connect_ex(("127.0.0.1", int(port))) == 0
    except Exception:
        return False


def _is_udp_port_in_use_locally(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as usock:
            usock.bind(("0.0.0.0", int(port)))
        return False
    except OSError:
        return True


def detect_launch_config(sdir: Path) -> tuple[str, str, str | None, int | None]:
    """Inspect server_dir and return (launch_mode, launch_target, detected_sw, detected_java)."""
    args_name = "win_args.txt" if IS_WINDOWS else "unix_args.txt"
    alt_args_name = "unix_args.txt" if IS_WINDOWS else "win_args.txt"

    for pat_base, sw_name in (
        ("libraries/net/neoforged/neoforge/*", "neoforge"),
        ("libraries/net/minecraftforge/forge/*", "forge"),
    ):
        found = sorted(sdir.glob(f"{pat_base}/{args_name}")) or sorted(
            sdir.glob(f"{pat_base}/{alt_args_name}")
        )
        if found:
            rel = found[-1].relative_to(sdir).as_posix()
            ver = found[-1].parent.name
            return "args_file", rel, sw_name, _infer_java_from_loader_str(ver)

    script_candidates = (
        ("startserver.bat", "run.bat", "start.bat", "ServerStart.bat")
        if IS_WINDOWS
        else ("startserver.sh", "run.sh", "start.sh", "ServerStart.sh")
    )
    for script_name in script_candidates:
        cand = sdir / script_name
        if cand.is_file():
            return "script", script_name, None, None

    if (sdir / ("bedrock_server.exe" if IS_WINDOWS else "bedrock_server")).is_file():
        bname = "bedrock_server.exe" if IS_WINDOWS else "bedrock_server"
        return "binary", bname, "bedrock", 0

    pal_bin_rel = "PalServer.exe" if IS_WINDOWS else "Pal/Binaries/Linux/PalServer-Linux-Shipping"
    if (sdir / pal_bin_rel).is_file():
        return "binary", pal_bin_rel, "palworld", 0

    if (sdir / "velocity.toml").is_file() and (sdir / "server.jar").is_file():
        return "jar", "server.jar", "velocity", 21

    if (sdir / "server.jar").is_file():
        return "jar", "server.jar", None, None

    for jar in sorted(sdir.glob("*.jar")):
        low = jar.name.lower()
        if "installer" in low:
            continue
        return "jar", jar.name, None, None

    return "jar", "server.jar", None, None


def _safe_extract_zip(
    zip_path: Path,
    dest_dir: Path,
    flatten_single_root: bool = True,
    subpath_prefix: str = "",
) -> int:
    """Safely extract zip contents to dest_dir, blocking Zip Slip, symlinks, and zip bombs."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    extracted = 0
    total_bytes = 0
    next_disk_check = 128 * 1024 * 1024

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = [
            n
            for n in zf.namelist()
            if n and not n.startswith("__MACOSX/") and not n.endswith("/.DS_Store")
        ]
        if len(names) > MAX_ZIP_EXTRACT_FILES:
            raise RuntimeError(f"Archive contains too many entries ({len(names)} > {MAX_ZIP_EXTRACT_FILES}).")

        if subpath_prefix:
            pref = subpath_prefix.rstrip("/") + "/"
            members = [(n, n[len(pref):]) for n in names if n.startswith(pref)]
        else:
            strip_prefix = ""
            if flatten_single_root:
                top_parts = {n.split("/", 1)[0] for n in names if "/" in n or n.rstrip("/")}
                has_root_files = any("/" not in n.rstrip("/") and not n.endswith("/") for n in names)
                if len(top_parts) == 1 and not has_root_files:
                    only_root = next(iter(top_parts)).rstrip("/")
                    if only_root:
                        strip_prefix = only_root + "/"
            members = [
                (n, n[len(strip_prefix):] if strip_prefix and n.startswith(strip_prefix) else n)
                for n in names
            ]

        for orig_name, rel_name in members:
            if "\x00" in orig_name:
                raise RuntimeError("Unsafe NUL byte in zip entry path.")
            rel_clean = rel_name.lstrip("/")
            if not rel_clean:
                continue
            info = zf.getinfo(orig_name)
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue

            target = (dest_resolved / rel_clean).resolve()
            if target != dest_resolved and not str(target).startswith(str(dest_resolved) + os.sep):
                raise RuntimeError(f"Unsafe zip entry path detected: {orig_name}")

            if orig_name.endswith("/"):
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(256 * 1024)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        if total_bytes > MAX_ZIP_EXTRACT_BYTES:
                            raise RuntimeError("Archive exceeds maximum uncompressed size limit.")
                        if total_bytes >= next_disk_check:
                            runtime_mgr.require_free_disk_mb(300)
                            next_disk_check = total_bytes + 128 * 1024 * 1024
                        dst.write(chunk)
                extracted += 1

    return extracted


def _safe_extract_tar(
    tar_path: Path,
    dest_dir: Path,
    flatten_single_root: bool = True,
) -> int:
    """Safely extract .tar / .tar.gz / .tgz archives, blocking traversal, links, and devices."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    extracted = 0
    total_bytes = 0
    next_disk_check = 128 * 1024 * 1024

    with tarfile.open(tar_path, "r:*") as tf:
        members = tf.getmembers()
        if len(members) > MAX_ZIP_EXTRACT_FILES:
            raise RuntimeError(f"Archive contains too many entries ({len(members)} > {MAX_ZIP_EXTRACT_FILES}).")

        clean_names = [
            m.name.lstrip("./")
            for m in members
            if m.name and m.name.strip("./") and not m.name.startswith("__MACOSX/") and not m.name.endswith("/.DS_Store")
        ]
        strip_prefix = ""
        if flatten_single_root and clean_names:
            dir_set = {m.name.lstrip("./").rstrip("/") for m in members if m.isdir()}
            top_parts = {n.split("/", 1)[0] for n in clean_names if "/" in n or n.rstrip("/") in dir_set}
            has_root_files = any("/" not in n.rstrip("/") and n.rstrip("/") not in dir_set for n in clean_names)
            if len(top_parts) == 1 and not has_root_files:
                only_root = next(iter(top_parts)).rstrip("/")
                if only_root:
                    strip_prefix = only_root + "/"

        for member in members:
            orig_name = member.name.lstrip("./")
            if not orig_name or orig_name.startswith("__MACOSX/") or orig_name.endswith("/.DS_Store"):
                continue
            if "\x00" in orig_name:
                raise RuntimeError("Unsafe NUL byte in tar entry path.")
            if member.issym() or member.islnk() or member.isdev() or member.isfifo() or member.ischr() or member.isblk():
                continue
            if hasattr(member, "issparse") and member.issparse():
                raise RuntimeError("Unsafe sparse file entry in tar archive.")
            rel_name = orig_name[len(strip_prefix):] if strip_prefix and orig_name.startswith(strip_prefix) else orig_name
            rel_clean = rel_name.lstrip("/")
            if not rel_clean:
                continue
            target = (dest_resolved / rel_clean).resolve()
            if target != dest_resolved and not str(target).startswith(str(dest_resolved) + os.sep):
                raise RuntimeError(f"Unsafe tar entry path detected: {member.name}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isreg():
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(256 * 1024)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        if total_bytes > MAX_ZIP_EXTRACT_BYTES:
                            raise RuntimeError("Archive exceeds maximum uncompressed size limit.")
                        if total_bytes >= next_disk_check:
                            runtime_mgr.require_free_disk_mb(300)
                            next_disk_check = total_bytes + 128 * 1024 * 1024
                        dst.write(chunk)
                try:
                    target.chmod(member.mode & 0o777)
                except OSError:
                    pass
                extracted += 1

    return extracted


def _sync_user_jvm_args(sdir: Path, xms_mb: int, xmx_mb: int, extra_jvm_args: str) -> None:
    """Update user_jvm_args.txt cleanly while preserving pack-specific JVM flags."""
    ufile = sdir / "user_jvm_args.txt"
    kept: list[str] = []
    if ufile.is_file():
        for line in ufile.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s.startswith("-Xms") or s.startswith("-Xmx"):
                continue
            kept.append(line)
    header = [f"-Xms{xms_mb}M", f"-Xmx{xmx_mb}M"]
    extra_tokens = shlex.split(extra_jvm_args) if extra_jvm_args.strip() else []
    for tok in extra_tokens:
        if tok not in kept and not tok.startswith("-Xms") and not tok.startswith("-Xmx"):
            header.append(tok)
    content = "\n".join(header + kept).strip() + "\n"
    ufile.write_text(content, encoding="utf-8")


def _update_velocity_toml_port(sdir: Path, port: int) -> None:
    vcfg = sdir / "velocity.toml"
    if not vcfg.is_file() or vcfg.is_symlink():
        return
    raw = vcfg.read_text(encoding="utf-8", errors="replace")
    new_line = f'bind = "0.0.0.0:{int(port)}"'
    updated, count = re.subn(r'(?m)^bind\s*=\s*"[^"]*"', new_line, raw, count=1)
    if count == 0:
        updated = new_line + "\n" + raw
    vcfg.write_text(updated, encoding="utf-8")


def _update_server_properties_port(
    sdir: Path,
    port: int,
    motd: str | None = None,
    online_mode: bool | None = None,
    software: str = "",
) -> None:
    pfile = sdir / "server.properties"
    if pfile.is_symlink():
        raise PermissionError("server.properties cannot be a symlink.")
    lines = (
        pfile.read_text(encoding="utf-8", errors="replace").splitlines()
        if pfile.is_file()
        else [
            "#Minecraft server properties",
            "max-players=20",
            "gamemode=survival",
            "difficulty=normal",
            "white-list=false",
            "pvp=true",
            "view-distance=8",
            "simulation-distance=6",
        ]
    )
    updates: dict[str, str] = {"server-port": str(port)}
    has_v6 = any(ln.strip().startswith("server-portv6=") for ln in lines)
    if software.lower() == "bedrock" or has_v6:
        updates["server-portv6"] = str(int(port) + 1)
    if motd is not None:
        updates["motd"] = motd
    if online_mode is not None:
        updates["online-mode"] = "true" if online_mode else "false"

    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        st = line.strip()
        if st and not st.startswith("#") and "=" in st:
            k, _ = st.split("=", 1)
            k = k.strip()
            if k in updates:
                out.append(f"{k}={updates[k]}")
                seen.add(k)
                continue
        out.append(line)
    for k, v in updates.items():
        if k not in seen:
            out.append(f"{k}={v}")
    pfile.write_text("\n".join(out) + "\n", encoding="utf-8")


# ---- Palworld Configuration (PalWorldSettings.ini) Helpers ----

_PALWORLD_STRING_KEYS = frozenset(
    {
        "ServerName",
        "ServerDescription",
        "AdminPassword",
        "ServerPassword",
        "PublicIP",
        "Region",
        "BanListURL",
        "RandomizerSeed",
    }
)

_PALWORLD_DEFAULT_OPTIONS = (
    'Difficulty=None,RandomizerType=None,RandomizerSeed="",bIsRandomizerPalLevelRandom=False,'
    'DayTimeSpeedRate=1.000000,NightTimeSpeedRate=1.000000,'
    'ExpRate=1.000000,PalCaptureRate=1.000000,PalSpawnNumRate=1.000000,'
    'PalDamageRateAttack=1.000000,PalDamageRateDefense=1.000000,'
    'PlayerDamageRateAttack=1.000000,PlayerDamageRateDefense=1.000000,'
    'PlayerStomachDecreaceRate=1.000000,PlayerStaminaDecreaceRate=1.000000,'
    'PlayerAutoHPRegeneRate=1.000000,PlayerAutoHpRegeneRateInSleep=1.000000,'
    'PalStomachDecreaceRate=1.000000,PalStaminaDecreaceRate=1.000000,'
    'PalAutoHPRegeneRate=1.000000,PalAutoHpRegeneRateInSleep=1.000000,'
    'BuildObjectHpRate=1.000000,BuildObjectDamageRate=1.000000,BuildObjectDeteriorationDamageRate=1.000000,'
    'CollectionDropRate=1.000000,CollectionObjectHpRate=1.000000,CollectionObjectRespawnSpeedRate=1.000000,'
    'EnemyDropItemRate=1.000000,ItemWeightMultiplier=1.000000,EquipmentDurabilityDamageRate=1.000000,'
    'DeathPenalty=All,bEnablePlayerToPlayerDamage=False,bEnableFriendlyFire=False,'
    'bEnableInvaderEnemy=True,bActiveUNKO=False,bEnableAimAssistPad=True,bEnableAimAssistKeyboard=False,'
    'DropItemMaxNum=3000,DropItemMaxNum_UNKO=100,DropItemAliveMaxHours=1.000000,'
    'BaseCampMaxNum=128,BaseCampWorkerMaxNum=15,BaseCampMaxNumInGuild=4,GuildPlayerMaxNum=20,'
    'bAutoResetGuildNoOnlinePlayers=False,AutoResetGuildTimeNoOnlinePlayers=72.000000,'
    'PalEggDefaultHatchingTime=72.000000,WorkSpeedRate=1.000000,autoSaveSpan=30.000000,'
    'SupplyDropSpan=180,EnablePredatorBossPal=True,MaxBuildingLimitNum=0,'
    'bIsMultiplay=False,bIsPvP=False,bCanPickupOtherGuildDeathPenaltyDrop=False,'
    'bEnableNonLoginPenalty=True,bEnableFastTravel=True,bIsStartLocationSelectByMap=True,'
    'bExistPlayerAfterLogout=False,bEnableDefenseOtherGuildPlayer=False,'
    'bInvisibleOtherGuildBaseCampAreaFX=False,bBuildAreaLimit=False,'
    'bAllowGlobalPalboxExport=True,bAllowGlobalPalboxImport=False,'
    'ServerPlayerMaxNum=32,ServerName="Crafty Neko Palworld",ServerDescription="",'
    'AdminPassword="",ServerPassword="",PublicPort=8211,PublicIP="",'
    'RCONEnabled=False,RCONPort=25575,Region="",bUseAuth=True,'
    'BanListURL="https://api.palworldgame.com/api/banlist.txt",'
    'RESTAPIEnabled=True,RESTAPIPort=8212,bShowPlayerList=False,'
    'ChatPostLimitPerMinute=10,AllowConnectPlatform=Steam,'
    'bIsUseBackupSaveData=True,LogFormatType=Text,'
    'CrossplayPlatforms=(Steam,Xbox,PS5,Mac)'
)


def _palworld_ini_path(sdir: Path) -> Path:
    plat = "WindowsServer" if IS_WINDOWS else "LinuxServer"
    return sdir / "Pal" / "Saved" / "Config" / plat / "PalWorldSettings.ini"


def _extract_palworld_option_body(raw: str) -> str:
    idx = raw.find("OptionSettings=(")
    if idx < 0:
        return ""
    start = idx + len("OptionSettings=(")
    in_quotes = False
    depth = 1
    i = start
    while i < len(raw):
        ch = raw[i]
        if ch == '"':
            in_quotes = not in_quotes
        elif not in_quotes:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return raw[start:i]
        i += 1
    return raw[start:].strip()


def _parse_palworld_settings(raw: str) -> tuple[dict[str, str], set[str]]:
    body = _extract_palworld_option_body(raw)
    if not body:
        body = _PALWORLD_DEFAULT_OPTIONS
    items: list[str] = []
    cur: list[str] = []
    in_quotes = False
    depth = 0
    for ch in body:
        if ch == '"':
            in_quotes = not in_quotes
            cur.append(ch)
        elif not in_quotes:
            if ch == "(":
                depth += 1
                cur.append(ch)
            elif ch == ")":
                depth = max(0, depth - 1)
                cur.append(ch)
            elif ch == "," and depth == 0:
                items.append("".join(cur).strip())
                cur = []
            else:
                cur.append(ch)
        else:
            cur.append(ch)
    if cur:
        items.append("".join(cur).strip())

    props: dict[str, str] = {}
    quoted: set[str] = set()
    for entry in items:
        if not entry or "=" not in entry:
            continue
        k, v = entry.split("=", 1)
        k = k.strip()
        v = v.strip()
        if not k:
            continue
        if len(v) >= 2 and v.startswith('"') and v.endswith('"'):
            quoted.add(k)
            v = v[1:-1]
        props[k] = v
    return props, quoted


def _serialize_palworld_settings(
    props: dict[str, str], quoted_keys: set[str] | None = None
) -> str:
    qset = set(_PALWORLD_STRING_KEYS) | (quoted_keys or set())
    parts: list[str] = []
    for raw_k, raw_v in props.items():
        k = str(raw_k).strip()
        if not re.fullmatch(r"[A-Za-z0-9_]{1,80}", k):
            continue
        v = re.sub(r"[\r\n]+", " ", str(raw_v if raw_v is not None else "")).strip()
        if v.startswith("(") and v.endswith(")"):
            parts.append(f"{k}={v}")
        elif k in qset:
            clean_v = v.replace('"', "'")
            parts.append(f'{k}="{clean_v}"')
        else:
            clean_v = v.replace(",", "")
            parts.append(f"{k}={clean_v}")
    return "[/Script/Pal.PalGameWorldSettings]\nOptionSettings=(" + ",".join(parts) + ")\n"


def _pick_palworld_rest_port(game_port: int, exclude_server_id: str = "") -> int:
    panel_port = int(db.get_setting("panel_port", "8080") or 8080)
    used = {panel_port, int(game_port)}
    for other in db.list_servers():
        used.add(int(other["port"]))
        if other["id"] != exclude_server_id and (other.get("software") or "").lower() == "palworld":
            ini = _palworld_ini_path(SERVERS_DIR / other["id"])
            if ini.is_file() and not ini.is_symlink():
                try:
                    op, _ = _parse_palworld_settings(ini.read_text(encoding="utf-8", errors="replace"))
                    if op.get("RESTAPIPort", "").isdigit():
                        used.add(int(op["RESTAPIPort"]))
                except Exception:
                    pass
    cand = max(1024, int(game_port) + 1)
    while cand <= 65535 and (cand in used or _is_port_listening_locally(cand)):
        cand += 1
    return cand if cand <= 65535 else 8212


def _ensure_palworld_settings(
    sdir: Path,
    port: int,
    server_name: str = "",
    description: str = "",
    server_id: str = "",
) -> dict[str, str]:
    ini_path = _palworld_ini_path(sdir)
    if ini_path.is_symlink():
        raise PermissionError("PalWorldSettings.ini cannot be a symlink.")
    ini_path.parent.mkdir(parents=True, exist_ok=True)

    raw = ini_path.read_text(encoding="utf-8", errors="replace") if ini_path.is_file() else ""
    if "OptionSettings=(" not in raw:
        default_ini = sdir / "DefaultPalWorldSettings.ini"
        if default_ini.is_file() and not default_ini.is_symlink():
            raw = default_ini.read_text(encoding="utf-8", errors="replace")
    props, quoted = _parse_palworld_settings(raw)

    props["PublicPort"] = str(int(port))
    props["RESTAPIEnabled"] = "True"
    cur_rest = props.get("RESTAPIPort", "").strip()
    panel_port = int(db.get_setting("panel_port", "8080") or 8080)
    if not cur_rest.isdigit() or int(cur_rest) in (int(port), panel_port) or not (1024 <= int(cur_rest) <= 65535):
        props["RESTAPIPort"] = str(_pick_palworld_rest_port(int(port), exclude_server_id=server_id))
    if not (props.get("AdminPassword") or "").strip():
        alpha = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
        props["AdminPassword"] = "".join(secrets.choice(alpha) for _ in range(20))
    if server_name and props.get("ServerName", "") in ("", "Default Palworld Server", "Crafty Neko Palworld"):
        props["ServerName"] = server_name
    if description and not props.get("ServerDescription"):
        props["ServerDescription"] = description

    ini_path.write_text(_serialize_palworld_settings(props, quoted), encoding="utf-8")
    return props


def _get_palworld_rest_credentials(sdir: Path) -> tuple[int, str]:
    ini_path = _palworld_ini_path(sdir)
    if not ini_path.is_file() or ini_path.is_symlink():
        return 0, ""
    try:
        props, _ = _parse_palworld_settings(ini_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return 0, ""
    if props.get("RESTAPIEnabled", "").strip().lower() not in ("true", "1", "yes"):
        return 0, ""
    rp_str = props.get("RESTAPIPort", "").strip()
    pw = props.get("AdminPassword", "").strip()
    if not rp_str.isdigit() or not pw:
        return 0, ""
    return int(rp_str), pw


_PALWORLD_MOD_EXTS = (".pak", ".utoc", ".ucas")


def _palworld_depot_id() -> str:
    return "2394011" if IS_WINDOWS else "2394012"


def _read_local_palworld_steam_meta(sdir: Path) -> dict[str, Any]:
    depot_id = _palworld_depot_id()
    meta: dict[str, Any] = {
        "depot_id": depot_id,
        "installed_manifest": "",
        "installed_buildid": "",
        "updated_at": "",
        "manifest_source": "",
    }
    meta_file = sdir / ".crafty-neko-steam.json"
    if meta_file.is_file() and not meta_file.is_symlink():
        try:
            saved = json.loads(meta_file.read_text(encoding="utf-8", errors="replace"))
            if isinstance(saved, dict):
                meta["installed_manifest"] = str(saved.get("manifest_gid") or "")
                meta["installed_buildid"] = str(saved.get("buildid") or "")
                meta["updated_at"] = str(saved.get("updated_at") or "")
                if meta["installed_manifest"] or meta["installed_buildid"]:
                    meta["manifest_source"] = "panel_meta"
        except Exception:
            pass

    dd_dir = sdir / ".DepotDownloader"
    if dd_dir.is_dir() and not dd_dir.is_symlink():
        manifests = sorted(
            (p for p in dd_dir.glob(f"{depot_id}_*.manifest") if p.is_file() and not p.is_symlink()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if manifests:
            stem = manifests[0].stem
            if "_" in stem:
                gid = stem.split("_", 1)[1].strip()
                if gid:
                    meta["installed_manifest"] = gid
                    meta["manifest_source"] = "depotdownloader"
                    if not meta["updated_at"]:
                        meta["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(manifests[0].stat().st_mtime))

    acf = sdir / "steamapps" / f"appmanifest_{mc_api.PALWORLD_APP_ID}.acf"
    if acf.is_file() and not acf.is_symlink():
        try:
            raw_acf = acf.read_text(encoding="utf-8", errors="replace")
            m_bid = re.search(r'"buildid"\s+"(\d+)"', raw_acf)
            if m_bid and not meta["installed_buildid"]:
                meta["installed_buildid"] = m_bid.group(1)
                meta["manifest_source"] = meta["manifest_source"] or "steamcmd_acf"
            m_dep = re.search(rf'"{depot_id}"\s*\{{[^}}]*?"manifest"\s+"(\d+)"', raw_acf, re.S)
            if m_dep and not meta["installed_manifest"]:
                meta["installed_manifest"] = m_dep.group(1)
                meta["manifest_source"] = meta["manifest_source"] or "steamcmd_acf"
        except Exception:
            pass

    return meta


def _record_palworld_steam_meta(sdir: Path, steam_info: dict[str, Any] | None = None) -> dict[str, Any]:
    local = _read_local_palworld_steam_meta(sdir)
    info = steam_info
    if info is None:
        try:
            info = mc_api.get_palworld_steam_info(timeout=4.0)
        except Exception:
            info = {}
    manifest_gid = local.get("installed_manifest") or str((info or {}).get("latest_manifest") or "")
    buildid = str((info or {}).get("buildid") or local.get("installed_buildid") or "")
    if info and info.get("latest_manifest") and local.get("installed_manifest") and local["installed_manifest"] != info["latest_manifest"]:
        buildid = ""
    data = {
        "app_id": mc_api.PALWORLD_APP_ID,
        "depot_id": _palworld_depot_id(),
        "manifest_gid": manifest_gid,
        "buildid": buildid,
        "updated_at": db.utc_now_iso(),
    }
    try:
        (sdir / ".crafty-neko-steam.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass
    return data


def _resolve_palworld_mod_path(sdir: Path, filename: str) -> tuple[Path, Path, str]:
    """Validate and resolve a Palworld .pak/.utoc/.ucas mod file under ~mods/ or LogicMods/."""
    paks_root = sdir / "Pal" / "Content" / "Paks"
    clean = (filename or "").replace("\\", "/").strip("/")
    if clean.startswith("LogicMods/"):
        base_dir = paks_root / "LogicMods"
        safe = os.path.basename(clean[len("LogicMods/"):])
        rel_name = f"LogicMods/{safe}"
    else:
        base_dir = paks_root / "~mods"
        safe = os.path.basename(clean)
        rel_name = safe
    valid_exts = _PALWORLD_MOD_EXTS + tuple(ext + ".disabled" for ext in _PALWORLD_MOD_EXTS)
    if not safe or not safe.lower().endswith(valid_exts):
        raise ValueError("Palworld mod files must end with .pak, .utoc, or .ucas (or .disabled).")
    if paks_root.is_symlink() or base_dir.is_symlink():
        raise PermissionError("Palworld Paks directory cannot be a symlink.")
    target = base_dir / safe
    if target.is_symlink() or (base_dir.exists() and target.resolve().parent != base_dir.resolve()):
        raise PermissionError("Mod path escapes Palworld Paks folder.")
    return base_dir, target, rel_name


def _palworld_saves_root(sdir: Path) -> Path:
    return sdir / "Pal" / "Saved" / "SaveGames" / "0"


def _read_palworld_banlist(sdir: Path) -> list[dict[str, str]]:
    ban_path = sdir / "Pal" / "Saved" / "SaveGames" / "banlist.txt"
    if not ban_path.is_file() or ban_path.is_symlink():
        return []
    out: list[dict[str, str]] = []
    for line in ban_path.read_text(encoding="utf-8", errors="replace").splitlines():
        uid = line.strip()
        if uid and not uid.startswith("#"):
            out.append({"name": uid, "uuid": uid})
    return out


class ServerRuntime:
    """In-memory runtime state for a single Minecraft server."""

    def __init__(self, server_id: str) -> None:
        self.server_id = server_id
        self.lock = threading.RLock()
        self.backup_lock = threading.Lock()
        self.proc: subprocess.Popen[str] | None = None
        self.state: str = "offline"  # offline | starting | online | stopping
        self.starting_in_progress: bool = False
        self.maintenance_in_progress: bool = False
        self.started_at: float | None = None
        self.manual_stop: bool = False
        self.crash_timestamps: list[float] = []
        self.online_players: set[str] = set()
        self.empty_since: float | None = None
        self._seq: int = 0
        self.console: deque[tuple[int, str]] = deque(maxlen=MAX_CONSOLE_LINES)
        self.subscribers: list[queue.Queue[tuple[int, str]]] = []
        self._slp_cache: tuple[float, dict[str, Any] | None] = (0.0, None)
        self.metrics_history: deque[dict[str, Any]] = deque(maxlen=72)

    def append_line(self, line: str) -> None:
        text = line.rstrip("\r\n")
        with self.lock:
            self._seq += 1
            item = (self._seq, text)
            self.console.append(item)
            dead: list[queue.Queue[tuple[int, str]]] = []
            for q in self.subscribers:
                try:
                    q.put_nowait(item)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(item)
                    except Exception:
                        dead.append(q)
            for q in dead:
                if q in self.subscribers:
                    self.subscribers.remove(q)

    def clear_console(self) -> None:
        with self.lock:
            self.console.clear()


class ServerManager:
    def __init__(self, start_workers: bool = True) -> None:
        SERVERS_DIR.mkdir(parents=True, exist_ok=True)
        BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
        if not IS_WINDOWS:
            for dpath in (SERVERS_DIR, BACKUPS_DIR):
                try:
                    os.chmod(dpath, 0o700)
                except OSError:
                    pass
        self._guard = threading.RLock()
        self._runtimes: dict[str, ServerRuntime] = {}
        self._stop_scheduler = threading.Event()
        self._global_backup_lock = threading.Lock()
        if start_workers:
            threading.Thread(target=self._backup_scheduler_loop, daemon=True).start()
            threading.Thread(target=self._metrics_sampler_loop, daemon=True).start()
            threading.Thread(target=self._auto_start_boot_servers, daemon=True).start()

    def _auto_start_boot_servers(self) -> None:
        """Auto-start servers marked with auto_start=1 after Crafty Neko starts."""
        if self._stop_scheduler.wait(3.0):
            return
        for srv in db.list_servers():
            if self._stop_scheduler.is_set():
                break
            if srv.get("auto_start") and srv.get("install_state") == "ready":
                try:
                    self.start_server(srv["id"], actor="auto-start")
                except Exception as exc:
                    db.add_audit_log("auto-start", "server", f"Auto-start skipped for '{srv['name']}': {exc}")
                if self._stop_scheduler.wait(2.5):
                    break

    def _metrics_sampler_loop(self) -> None:
        """Collect per-server CPU, RAM, live player counts, and poll non-stdout games every 10 seconds."""
        while not self._stop_scheduler.wait(10):
            now_ts = int(time.time())
            with self._guard:
                items = list(self._runtimes.items())
            for sid, rt in items:
                with rt.lock:
                    proc = rt.proc
                    running = proc is not None and proc.poll() is None
                    pid = proc.pid if running and proc else None
                    cur_state = rt.state
                if not running or not pid:
                    continue

                srv = db.get_server(sid)
                if srv:
                    sw = (srv.get("software") or "").lower()
                    sdir = self.server_dir(sid)
                    status_info: dict[str, Any] | None = None
                    if sw == "palworld":
                        status_info = poll_palworld_rest_status(sdir)
                    elif games.is_standalone_game(sw):
                        ad = games.get_adapter(sw)
                        if ad:
                            status_info = ad.poll_status(sdir, srv, rt)
                    if status_info and status_info.get("online"):
                        became_online = False
                        with rt.lock:
                            if isinstance(status_info.get("players"), list):
                                rt.online_players = set(status_info["players"])
                            if rt.proc is proc and rt.state == "starting":
                                rt.state = "online"
                                became_online = True
                        if became_online:
                            rt.append_line(f"[Sanourah] {srv['name']} responded — server is now online!")
                            db.add_audit_log("system", "server", f"Server '{sid}' finished booting (online)")
                            webhooks.dispatch_event(
                                "start",
                                sid,
                                srv["name"],
                                f"Server is now **online** ({srv['software']} {srv['mc_version']}).",
                                {"Port": str(srv["port"]), "RAM": f"{srv['memory_mb']} MB"},
                            )

                with rt.lock:
                    pcount = len(rt.online_players)
                ram_mb, cpu_pct = runtime_mgr.read_process_stats(pid)
                with rt.lock:
                    rt.metrics_history.append(
                        {
                            "ts": now_ts,
                            "cpu": cpu_pct,
                            "ram_mb": ram_mb,
                            "players": pcount,
                        }
                    )

    def get_server_metrics(self, server_id: str) -> dict[str, Any]:
        srv = self.get_server(server_id)
        rt = self._rt(server_id)
        with rt.lock:
            hist = list(rt.metrics_history)
        return {
            "server_id": server_id,
            "memory_mb": srv["memory_mb"],
            "state": srv["state"],
            "history": hist,
        }

    def execute_schedule(self, sched: dict[str, Any], actor: str = "scheduler") -> str:
        """Execute a single scheduled task (command, restart, backup, start, stop)."""
        sid = sched["server_id"]
        act = (sched.get("action") or "").lower()
        payload = (sched.get("payload") or "").strip()
        status_msg = "OK"
        try:
            if act == "command":
                self.send_command(sid, payload)
                status_msg = f"Sent: {payload[:60]}"
            elif act == "restart":
                rt = self._rt(sid)
                with rt.lock:
                    running = rt.proc is not None and rt.proc.poll() is None
                if running:
                    try:
                        srv_sw = (self._require_server(sid).get("software") or "").lower()
                        ann_cmd = "broadcast" if srv_sw == "palworld" else "say"
                        self.send_command(sid, f"{ann_cmd} [Sanourah] Scheduled restart in 15 seconds...")
                        time.sleep(15)
                    except Exception:
                        pass
                    with rt.lock:
                        if rt.manual_stop:
                            return "Aborted (server stopped)"
                self.restart_server(sid, actor=actor)
                status_msg = "Restart triggered"
            elif act == "backup":
                res = self.create_backup(sid, actor=actor)
                status_msg = f"Backed up ({res['size_mb']} MB)"
            elif act == "start":
                self.start_server(sid, actor=actor)
                status_msg = "Started"
            elif act == "stop":
                self.stop_server(sid, actor=actor)
                status_msg = "Stop requested"
            else:
                raise ValueError(f"Unknown schedule action: {act}")
            db.update_schedule(
                int(sched["id"]),
                {"last_run_at": db.utc_now_iso(), "last_status": status_msg},
            )
            db.add_audit_log(actor, "scheduler", f"Ran task '{sched['name']}' on '{sid}': {status_msg}")
            return status_msg
        except Exception as exc:
            err_msg = f"Error: {exc}"[:160]
            try:
                db.update_schedule(
                    int(sched["id"]),
                    {"last_run_at": db.utc_now_iso(), "last_status": err_msg},
                )
            except Exception:
                pass
            raise

    def run_schedule_now(self, server_id: str, schedule_id: int, actor: str = "panel") -> dict[str, Any]:
        sched = db.get_schedule(schedule_id)
        if not sched or sched["server_id"] != server_id:
            raise FileNotFoundError("Scheduled task not found.")
        msg = self.execute_schedule(sched, actor=actor)
        return {"ok": True, "status": msg, "schedule": db.get_schedule(schedule_id)}

    def _backup_scheduler_loop(self) -> None:
        tick = 0
        while not self._stop_scheduler.wait(30):
            tick += 1
            now = datetime.now(timezone.utc)
            local_now = datetime.now()

            # Prune old logs every ~10 minutes
            if tick % 20 == 1:
                try:
                    retention_days = max(1, int(db.get_setting("log_retention_days", "60") or 60))
                    db.prune_audit_logs(days=retention_days)
                    cutoff_ts = time.time() - retention_days * 86400
                    for srv_dir in SERVERS_DIR.iterdir():
                        if not srv_dir.is_dir():
                            continue
                        for sub_name, glob_pat in (
                            ("logs", "*.log.gz"),
                            ("crash-reports", "*.txt"),
                            ("Pal/Saved/Logs", "*.log.gz"),
                            ("Pal/Saved/Logs", "*-backup-*.log"),
                        ):
                            d = srv_dir / sub_name
                            if d.is_dir() and not d.is_symlink():
                                for f in d.glob(glob_pat):
                                    try:
                                        if not f.is_symlink() and f.stat().st_mtime < cutoff_ts:
                                            f.unlink(missing_ok=True)
                                    except OSError:
                                        pass
                        pal_crashes = srv_dir / "Pal" / "Saved" / "Crashes"
                        if pal_crashes.is_dir() and not pal_crashes.is_symlink():
                            for entry in pal_crashes.iterdir():
                                try:
                                    if not entry.is_symlink() and entry.stat().st_mtime < cutoff_ts:
                                        if entry.is_dir():
                                            shutil.rmtree(entry, ignore_errors=True)
                                        elif entry.is_file():
                                            entry.unlink(missing_ok=True)
                                except OSError:
                                    pass
                except Exception:
                    pass

            # Evaluate Custom Scheduled Tasks (Crafty / Apex style)
            try:
                cur_hhmm = local_now.strftime("%H:%M")
                today_local = local_now.strftime("%Y-%m-%d")
                for sched in db.list_schedules():
                    if not sched.get("enabled"):
                        continue
                    stype = sched.get("schedule_type", "interval")
                    last_str = sched.get("last_run_at") or ""
                    due = False
                    if stype == "daily":
                        ran_today_local = False
                        if last_str:
                            try:
                                last_dt = datetime.strptime(last_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                                ran_today_local = last_dt.astimezone().strftime("%Y-%m-%d") == today_local
                            except ValueError:
                                ran_today_local = last_str.startswith(today_local)
                        if sched.get("run_time") == cur_hhmm and not ran_today_local:
                            due = True
                    else:
                        imin = max(1, int(sched.get("interval_minutes") or 60))
                        if not last_str:
                            due = True
                        else:
                            try:
                                last_dt = datetime.strptime(last_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                                due = (now - last_dt).total_seconds() >= imin * 60
                            except ValueError:
                                due = True
                    if due:
                        # Mark last_run_at immediately to avoid double firing in 30s tick
                        db.update_schedule(int(sched["id"]), {"last_run_at": db.utc_now_iso(), "last_status": "Running..."})
                        threading.Thread(
                            target=lambda s=sched: self._safe_exec_schedule(s),
                            daemon=True,
                        ).start()
            except Exception:
                pass

            # Whole-App Global Scheduled Backups (for ready servers without a custom per-server schedule)
            if db.get_setting("global_backup_enabled", "0") == "1":
                g_interval_h = max(1, int(db.get_setting("global_backup_interval_hours", "24") or 24))
                g_keep = max(1, int(db.get_setting("global_backup_keep_count", "3") or 3))
                g_only_online = db.get_setting("global_backup_only_online", "0") == "1"
                g_last = db.get_setting("global_last_backup_at", "")
                g_due = True
                if g_last:
                    try:
                        g_ldt = datetime.strptime(g_last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                        g_due = (now - g_ldt).total_seconds() >= g_interval_h * 3600
                    except ValueError:
                        g_due = True
                if g_due and not self._global_backup_lock.locked():
                    db.set_setting("global_last_backup_at", db.utc_now_iso())
                    threading.Thread(
                        target=self._run_global_scheduled_backups,
                        args=(g_keep, g_only_online),
                        daemon=True,
                    ).start()

            for srv in db.list_servers():
                sid = srv["id"]
                # Auto-stop when empty
                idle_min = int(srv.get("idle_stop_minutes") or 0)
                if idle_min > 0:
                    rt = self._rt(sid)
                    with rt.lock:
                        is_on = rt.proc is not None and rt.proc.poll() is None and rt.state == "online"
                        empty = len(rt.online_players) == 0
                    if is_on and empty:
                        slp = self._get_slp_cached(rt, int(srv["port"]), srv.get("software", ""), sdir=self.server_dir(sid))
                        if slp is not None and int(slp.get("online", 0) or 0) > 0:
                            empty = False
                    with rt.lock:
                        is_on = rt.proc is not None and rt.proc.poll() is None and rt.state == "online"
                        if is_on and empty:
                            if rt.empty_since is None:
                                rt.empty_since = time.time()
                            elif (time.time() - rt.empty_since) >= idle_min * 60:
                                rt.append_line(f"[Sanourah] Idle for {idle_min} min with 0 players — auto-stopping...")
                                db.add_audit_log("scheduler", "server", f"Auto-stopped idle server '{srv['name']}' after {idle_min} min")
                                rt.empty_since = None
                                threading.Thread(
                                    target=self.stop_server,
                                    args=(sid,),
                                    kwargs={"actor": "scheduler"},
                                    daemon=True,
                                ).start()
                        else:
                            rt.empty_since = None

                # Scheduled Restarts with graceful in-game announcement
                restart_h = int(srv.get("restart_interval_hours") or 0)
                if restart_h > 0 and srv.get("install_state") == "ready":
                    rt = self._rt(sid)
                    with rt.lock:
                        is_on = rt.proc is not None and rt.proc.poll() is None and rt.state == "online"
                        uptime_ok = rt.started_at is not None and (time.time() - rt.started_at) >= restart_h * 3600
                    if is_on and uptime_ok:
                        last_rst = srv.get("last_restart_at") or ""
                        rst_due = True
                        if last_rst:
                            try:
                                ldt = datetime.strptime(last_rst, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                                rst_due = (now - ldt).total_seconds() >= max(1800, restart_h * 3600)
                            except ValueError:
                                rst_due = True
                        if rst_due:
                            try:
                                db.update_server_fields(sid, last_restart_at=db.utc_now_iso())
                                rt.append_line(f"[Sanourah] Scheduled {restart_h}h restart triggered...")
                                db.add_audit_log("scheduler", "server", f"Scheduled restart ({restart_h}h) for '{srv['name']}'")

                                def _announce_and_restart(target_id: str) -> None:
                                    tgt_rt = self._rt(target_id)
                                    try:
                                        tgt_sw = (self._require_server(target_id).get("software") or "").lower()
                                        ann_cmd = "broadcast" if tgt_sw == "palworld" else "say"
                                        self.send_command(target_id, f"{ann_cmd} [Sanourah] Scheduled server restart in 30 seconds...")
                                        time.sleep(20)
                                        with tgt_rt.lock:
                                            if tgt_rt.manual_stop:
                                                return
                                        self.send_command(target_id, f"{ann_cmd} [Sanourah] Server restarting in 10 seconds!")
                                        time.sleep(10)
                                    except Exception:
                                        pass
                                    with tgt_rt.lock:
                                        if tgt_rt.manual_stop:
                                            return
                                    try:
                                        self.restart_server(target_id, actor="scheduler")
                                    except Exception:
                                        pass

                                threading.Thread(target=_announce_and_restart, args=(sid,), daemon=True).start()
                            except Exception:
                                pass

                # Scheduled Backups (non-blocking thread guarded by backup_lock)
                if not srv.get("backup_enabled") or srv.get("install_state") != "ready":
                    continue
                interval_h = max(1, int(srv.get("backup_interval_hours") or 24))
                last_str = srv.get("last_backup_at") or ""
                due = True
                if last_str:
                    try:
                        last_dt = datetime.strptime(last_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                        due = (now - last_dt).total_seconds() >= interval_h * 3600
                    except ValueError:
                        due = True
                if due:
                    rt = self._rt(sid)
                    if not rt.backup_lock.locked():
                        def _run_sched_backup(target_id: str, target_name: str) -> None:
                            try:
                                self.create_backup(target_id, actor="scheduler")
                                db.add_audit_log("scheduler", "backup", f"Scheduled backup completed for '{target_name}'")
                            except Exception:
                                pass

                        threading.Thread(
                            target=_run_sched_backup, args=(sid, srv["name"]), daemon=True
                        ).start()

    def _safe_exec_schedule(self, sched: dict[str, Any]) -> None:
        try:
            self.execute_schedule(sched, actor="scheduler")
        except Exception:
            pass

    def should_sync_backup_to_nas(self, srv: dict[str, Any]) -> bool:
        if db.get_setting("cloud_backup_provider", "none") == "none":
            return False
        mode = str(srv.get("backup_nas_mode") or "default").strip().lower()
        if mode == "local_only":
            return False
        if mode == "always":
            return True
        return db.get_setting("cloud_backup_auto_sync", "0") == "1"

    def _run_global_scheduled_backups(self, keep_count: int, only_online: bool) -> None:
        if not self._global_backup_lock.acquire(blocking=False):
            return
        try:
            done_count = 0
            for srv in db.list_servers():
                if srv.get("install_state") != "ready" or srv.get("backup_enabled"):
                    continue
                sid = srv["id"]
                if only_online:
                    rt = self._rt(sid)
                    with rt.lock:
                        is_on = rt.proc is not None and rt.proc.poll() is None and rt.state == "online"
                    if not is_on:
                        continue
                try:
                    self.create_backup(sid, actor="global-scheduler", keep_override=keep_count)
                    done_count += 1
                except Exception:
                    pass
            if done_count > 0:
                db.add_audit_log("global-scheduler", "backup", f"Whole-app scheduled backup completed for {done_count} server(s)")
        finally:
            self._global_backup_lock.release()

    def backup_all_servers(self, actor: str = "panel", only_online: bool = False) -> dict[str, Any]:
        completed: list[dict[str, Any]] = []
        failed: list[dict[str, str]] = []
        for srv in db.list_servers():
            if srv.get("install_state") != "ready":
                continue
            sid = srv["id"]
            if only_online:
                rt = self._rt(sid)
                with rt.lock:
                    is_on = rt.proc is not None and rt.proc.poll() is None and rt.state == "online"
                if not is_on:
                    continue
            try:
                res = self.create_backup(sid, actor=actor)
                completed.append({"server_id": sid, "name": srv["name"], "filename": res["filename"]})
            except Exception as exc:
                failed.append({"server_id": sid, "name": srv["name"], "error": str(exc)})
        db.set_setting("global_last_backup_at", db.utc_now_iso())
        return {"ok": True, "completed": completed, "failed": failed}

    def sync_all_latest_backups(self, actor: str = "panel") -> dict[str, Any]:
        if db.get_setting("cloud_backup_provider", "none") == "none":
            raise ValueError("Configure and save a NAS or Cloud backup provider first.")
        synced: list[dict[str, str]] = []
        skipped: list[dict[str, str]] = []
        failed: list[dict[str, str]] = []
        for srv in db.list_servers():
            sid = srv["id"]
            if str(srv.get("backup_nas_mode") or "default").strip().lower() == "local_only":
                skipped.append({"server_id": sid, "name": srv["name"], "reason": "local_only"})
                continue
            bdir = self._backup_dir(sid)
            archives = sorted(
                [p for p in bdir.glob("*.tar.gz") if p.is_file() and not p.is_symlink()],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if not archives:
                skipped.append({"server_id": sid, "name": srv["name"], "reason": "no_backups"})
                continue
            newest = archives[0]
            try:
                res = cloud_backup.upload_backup(sid, newest, actor=actor)
                synced.append({"server_id": sid, "name": srv["name"], "filename": newest.name, "destination": res["destination"]})
            except Exception as exc:
                failed.append({"server_id": sid, "name": srv["name"], "error": str(exc)})
        return {"ok": True, "synced": synced, "skipped": skipped, "failed": failed}

    def _rt(self, server_id: str) -> ServerRuntime:
        with self._guard:
            rt = self._runtimes.get(server_id)
            if rt is None:
                rt = ServerRuntime(server_id)
                self._runtimes[server_id] = rt
            return rt

    def server_dir(self, server_id: str) -> Path:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", server_id):
            raise ValueError("Invalid server ID.")
        return SERVERS_DIR / server_id

    def _require_server(self, server_id: str) -> dict[str, Any]:
        srv = db.get_server(server_id)
        if not srv:
            raise FileNotFoundError(f"Server '{server_id}' not found.")
        return srv

    def _addons_dir(self, srv: dict[str, Any]) -> tuple[Path, str]:
        sdir = self.server_dir(srv["id"])
        sw = srv["software"].lower()
        if sw == "palworld":
            return sdir / "Pal" / "Content" / "Paks" / "~mods", "palworld_mods"
        if games.is_standalone_game(sw):
            ad = games.get_adapter(sw)
            mdir = ad.mods_dir(sdir, srv) if ad else None
            if mdir is not None:
                return mdir, f"{sw}_mods"
        if sw in ("paper", "purpur", "velocity"):
            return sdir / "plugins", "plugins"
        if sw in ("fabric", "neoforge", "forge"):
            return sdir / "mods", "mods"
        if (sdir / "mods").is_dir():
            return sdir / "mods", "mods"
        if (sdir / "plugins").is_dir():
            return sdir / "plugins", "plugins"
        if sw in ("modpack", "custom"):
            return sdir / "mods", "mods"
        raise ValueError(f"{sw.title()} servers do not support mods or plugins.")

    def _supports_addons(self, srv: dict[str, Any]) -> tuple[bool, str | None]:
        sdir = self.server_dir(srv["id"])
        sw = srv["software"].lower()
        if sw == "palworld":
            return True, "palworld_mods"
        if games.is_standalone_game(sw):
            ad = games.get_adapter(sw)
            if ad and ad.capabilities.get("supports_addons") and ad.mods_dir(sdir, srv) is not None:
                return True, f"{sw}_mods"
            return False, None
        if sw in ("bedrock", "vanilla"):
            return False, None
        if sw in ("paper", "purpur", "velocity"):
            return True, "plugins"
        if sw in ("fabric", "neoforge", "forge", "modpack"):
            return True, "mods"
        if (sdir / "mods").is_dir():
            return True, "mods"
        if (sdir / "plugins").is_dir():
            return True, "plugins"
        return False, None

    def _get_slp_cached(
        self, rt: ServerRuntime, port: int, software: str = "", sdir: Path | None = None
    ) -> dict[str, Any] | None:
        now = time.time()
        with rt.lock:
            ts, cached = rt._slp_cache
            if (now - ts) < 4.0:
                return cached
        sw = (software or "").lower()
        if sw == "bedrock":
            slp = mc_api.ping_bedrock_server("127.0.0.1", port, timeout=0.6)
        elif sw == "palworld" and sdir is not None:
            rest_port, admin_pw = _get_palworld_rest_credentials(sdir)
            slp = mc_api.ping_palworld_server(rest_port, admin_pw, timeout=0.9)
        else:
            slp = mc_api.ping_mc_server("127.0.0.1", port, timeout=0.6)
        with rt.lock:
            rt._slp_cache = (time.time(), slp)
        return slp

    def _enrich(self, srv: dict[str, Any]) -> dict[str, Any]:
        rt = self._rt(srv["id"])
        sdir = self.server_dir(srv["id"])
        sw = (srv.get("software") or "").lower()
        with rt.lock:
            proc = rt.proc
            running = proc is not None and proc.poll() is None
            if not running and not rt.starting_in_progress and rt.state in ("starting", "online", "stopping"):
                rt.state = "offline"
                rt.proc = None
                rt.started_at = None
            state = rt.state
            if srv["install_state"] == "installing":
                state = "installing"
            elif srv["install_state"] == "error" and not running:
                state = "error"
            pid = proc.pid if running and proc else None
            uptime_sec = int(time.time() - rt.started_at) if running and rt.started_at else 0
            online_players = sorted(rt.online_players) if running else []

        ram_mb, cpu_pct = runtime_mgr.read_process_stats(pid) if pid else (0.0, 0.0)
        max_players = 32 if sw == "palworld" else 20
        ping_ms = None
        palworld_fps = None
        palworld_days = None
        palworld_version = ""
        palworld_rest_port = None
        if sw == "palworld":
            rp, _ = _get_palworld_rest_credentials(sdir)
            palworld_rest_port = rp or None
        if running and (state == "online" or (state == "starting" and sw == "palworld")):
            slp = self._get_slp_cached(rt, int(srv["port"]), sw, sdir=sdir)
            if slp:
                if sw == "palworld" and state == "starting":
                    became_online = False
                    with rt.lock:
                        if rt.proc is not None and rt.proc.poll() is None and rt.state == "starting":
                            rt.state = "online"
                            state = "online"
                            became_online = True
                    if became_online:
                        rt.append_line("[Sanourah] Palworld REST API responded — server is now online!")
                        db.add_audit_log("system", "server", f"Server '{srv['id']}' finished booting (online)")
                        webhooks.dispatch_event(
                            "start",
                            srv["id"],
                            srv["name"],
                            f"Server is now **online** ({srv['software']} {srv['mc_version']}).",
                            {"Port": str(srv["port"]), "RAM": f"{srv['memory_mb']} MB"},
                        )
                max_players = slp.get("max") or max_players
                ping_ms = slp.get("latency_ms")
                if sw == "palworld":
                    online_players = sorted(set(slp.get("sample") or []))
                    palworld_fps = slp.get("server_fps")
                    palworld_days = slp.get("days")
                    palworld_version = str(slp.get("version") or "")
                elif slp.get("sample") and not online_players:
                    online_players = sorted(set(slp["sample"]))

        disk_mb = round(runtime_mgr.get_dir_size_bytes_cached(sdir, ttl_sec=45.0) / (1024 * 1024), 1)
        addons_ok, addons_kind = self._supports_addons(srv)
        icon_file = sdir / "server-icon.png"
        has_icon = icon_file.is_file()
        icon_mtime = int(icon_file.stat().st_mtime) if has_icon else 0
        return {
            **srv,
            "auto_restart": bool(srv.get("auto_restart", 0)),
            "auto_start": bool(srv.get("auto_start", 0)),
            "backup_enabled": bool(srv.get("backup_enabled", 0)),
            "backup_interval_hours": int(srv.get("backup_interval_hours") or 24),
            "backup_keep_count": int(srv.get("backup_keep_count") or 3),
            "last_backup_at": srv.get("last_backup_at") or "",
            "idle_stop_minutes": int(srv.get("idle_stop_minutes") or 0),
            "restart_interval_hours": int(srv.get("restart_interval_hours") or 0),
            "last_restart_at": srv.get("last_restart_at") or "",
            "has_icon": has_icon,
            "icon_mtime": icon_mtime,
            "state": state,
            "pid": pid,
            "ram_mb": ram_mb,
            "cpu_percent": cpu_pct,
            "ping_ms": ping_ms,
            "uptime_sec": uptime_sec,
            "online_players": online_players,
            "online_count": len(online_players),
            "max_players": max_players,
            "palworld_fps": palworld_fps,
            "palworld_days": palworld_days,
            "palworld_version": palworld_version,
            "palworld_rest_port": palworld_rest_port,
            "disk_mb": disk_mb,
            "addons_supported": addons_ok,
            "addons_kind": addons_kind,
        }

    def list_servers(self) -> list[dict[str, Any]]:
        return [self._enrich(s) for s in db.list_servers()]

    def get_server(self, server_id: str) -> dict[str, Any]:
        return self._enrich(self._require_server(server_id))

    def is_java_in_use(self, major: int) -> bool:
        for srv in db.list_servers():
            rt = self._rt(srv["id"])
            with rt.lock:
                running = (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress
            if running and srv["java_major"] == major:
                return True
        return False

    def _validate_common_create(self, payload: dict[str, Any]) -> tuple[str, int, int, str, bool]:
        name = str(payload.get("name", "")).strip()
        if not name or len(name) > 48:
            raise ValueError("Server name must be 1 to 48 characters.")

        panel_port = int(db.get_setting("panel_port", "8080") or 8080)
        try:
            port = int(payload.get("port", 25565))
        except (TypeError, ValueError) as exc:
            raise ValueError("Port must be a number.") from exc
        if port < 1024 or port > 65535 or port == panel_port:
            raise ValueError(f"Port must be between 1024 and 65535 (and not panel port {panel_port}).")

        for existing in db.list_servers():
            used_ports = {int(existing["port"])} | set(read_extra_ports(existing).values())
            if port in used_ports:
                raise ValueError(f"Port {port} is already assigned to '{existing['name']}'.")

        try:
            memory_mb = int(payload.get("memory_mb", 4096))
        except (TypeError, ValueError) as exc:
            raise ValueError("Memory must be a number in MB.") from exc
        max_ram = runtime_mgr.get_recommended_max_ram_mb()
        if memory_mb < 512 or memory_mb > max_ram:
            raise ValueError(f"Memory must be between 512 MB and {max_ram} MB.")

        sw_hint = str(payload.get("software", "")).lower().strip()
        ad_hint = games.get_adapter(sw_hint)
        req_eula = ad_hint.requires_eula if ad_hint else (sw_hint not in ("palworld", "auto"))
        if req_eula and not bool(payload.get("eula_accepted", False)):
            raise ValueError("You must accept the Minecraft EULA to create a server.")

        motd = re.sub(r"[\r\n]+", " ", str(payload.get("motd", f"{name} - Hosted on Sanourah"))).strip() or name
        online_mode = bool(payload.get("online_mode", True))
        return name, port, memory_mb, motd, online_mode

    def _run_installer_jar(
        self,
        rt: ServerRuntime,
        sdir: Path,
        java_bin: Path,
        installer_url: str,
        installer_name: str = "installer.jar",
    ) -> None:
        inst_path = sdir / installer_name
        rt.append_line(f"[Sanourah] Downloading {installer_name}...")
        runtime_mgr.download_file(installer_url, inst_path, min_free_after_mb=300)
        rt.append_line(f"[Sanourah] Running {installer_name} --installServer (this takes 20–90s)...")
        popen_kw: dict[str, Any] = {}
        if not IS_WINDOWS:
            popen_kw["start_new_session"] = True
        else:
            popen_kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = subprocess.Popen(
            [str(java_bin), "-jar", installer_name, "--installServer"],
            cwd=str(sdir),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            **popen_kw,
        )
        timed_out = threading.Event()

        def _abort_installer() -> None:
            timed_out.set()
            _terminate_process_tree(proc, force=True)

        timer = threading.Timer(300.0, _abort_installer)
        timer.daemon = True
        timer.start()
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                rt.append_line(line)
            rc = proc.wait()
        finally:
            timer.cancel()
            inst_path.unlink(missing_ok=True)
            (sdir / f"{installer_name}.log").unlink(missing_ok=True)
        if timed_out.is_set():
            raise RuntimeError("Loader installer timed out after 300s.")
        if rc != 0:
            raise RuntimeError(f"Loader installer failed with exit code {rc}.")

    def _install_loader_in_dir(
        self,
        rt: ServerRuntime,
        sdir: Path,
        software: str,
        mc_version: str,
        exact_loader_ver: str = "",
        port: int = 25565,
        motd: str = "Hosted on Sanourah",
        online_mode: bool = True,
        server_name: str = "",
        server_id: str = "",
    ) -> tuple[str, str, str, int]:
        """Install Paper/Purpur/Velocity/Bedrock/Palworld/Fabric/NeoForge/Forge/Vanilla into sdir."""
        sw = software.lower().strip()
        if sw == "palworld":
            runtime_mgr.require_free_disk_mb(4500)
            dd_bin = runtime_mgr.ensure_depotdownloader(log_cb=rt.append_line)
            sdk_so = runtime_mgr.ensure_steam_sdk64(log_cb=rt.append_line) if not IS_WINDOWS else None
            os_flag = "windows" if IS_WINDOWS else "linux"
            rt.append_line(
                "[Sanourah] Downloading Palworld Dedicated Server via DepotDownloader (Steam AppID 2394010, ~3.5 GB — please wait)..."
            )
            env = os.environ.copy()
            env.setdefault("DOTNET_BUNDLE_EXTRACT_BASE_DIR", str(runtime_mgr.TMP_DIR / "dotnet_bundle"))
            runtime_mgr.TMP_DIR.mkdir(parents=True, exist_ok=True)
            popen_kw: dict[str, Any] = {}
            if not IS_WINDOWS:
                popen_kw["start_new_session"] = True
            else:
                popen_kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            proc = subprocess.Popen(
                [str(dd_bin), "-app", "2394010", "-os", os_flag, "-dir", str(sdir), "-validate"],
                cwd=str(sdir),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **popen_kw,
            )
            timed_out = threading.Event()

            def _abort_dd() -> None:
                timed_out.set()
                _terminate_process_tree(proc, force=True)

            timer = threading.Timer(1800.0, _abort_dd)
            timer.daemon = True
            timer.start()
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    clean = line.rstrip("\r\n")
                    if clean.strip():
                        rt.append_line(clean)
                rc = proc.wait()
            finally:
                timer.cancel()
            if timed_out.is_set():
                raise RuntimeError("Palworld DepotDownloader timed out after 1800s.")
            if rc != 0:
                raise RuntimeError(f"Palworld DepotDownloader failed with exit code {rc}.")

            bin_rel = "PalServer.exe" if IS_WINDOWS else "Pal/Binaries/Linux/PalServer-Linux-Shipping"
            bin_path = sdir / bin_rel
            if not bin_path.is_file():
                raise RuntimeError(f"Palworld server binary missing after download: {bin_rel}")
            if not IS_WINDOWS:
                bin_path.chmod(bin_path.stat().st_mode | 0o755)
                sh_path = sdir / "PalServer.sh"
                if sh_path.is_file():
                    sh_path.chmod(sh_path.stat().st_mode | 0o755)
                if sdk_so and sdk_so.is_file():
                    local_sdk = sdir / "linux64" / "steamclient.so"
                    local_sdk.parent.mkdir(parents=True, exist_ok=True)
                    if not local_sdk.is_file():
                        shutil.copy2(str(sdk_so), str(local_sdk))

            _ensure_palworld_settings(
                sdir,
                port,
                server_name=server_name or motd or "Crafty Neko Palworld",
                description=motd if server_name else "",
                server_id=server_id,
            )
            _record_palworld_steam_meta(sdir)
            return "binary", bin_rel, "steam-2394010", 0

        if sw == "bedrock":
            url, jv = mc_api.resolve_server_download("bedrock", mc_version)
            TMP_DIR.mkdir(parents=True, exist_ok=True)
            bzip = TMP_DIR / f"bds-{secrets.token_hex(4)}.zip"
            rt.append_line(f"[Sanourah] Downloading official Bedrock Dedicated Server ({mc_version})...")
            try:
                runtime_mgr.download_file(url, bzip, min_free_after_mb=400)
                rt.append_line("[Sanourah] Extracting Bedrock server files...")
                _safe_extract_zip(bzip, sdir, flatten_single_root=False)
            finally:
                bzip.unlink(missing_ok=True)
            bin_name = "bedrock_server.exe" if IS_WINDOWS else "bedrock_server"
            bin_path = sdir / bin_name
            if not bin_path.is_file():
                raise RuntimeError(f"Bedrock binary '{bin_name}' missing after archive extraction.")
            if not IS_WINDOWS:
                bin_path.chmod(bin_path.stat().st_mode | 0o755)
            pfile = sdir / "server.properties"
            if not pfile.is_file():
                pfile.write_text(
                    f"server-name={motd or 'Sanourah Bedrock'}\n"
                    "gamemode=survival\ndifficulty=normal\nallow-cheats=false\n"
                    f"max-players=10\nonline-mode={'true' if online_mode else 'false'}\nview-distance=16\n"
                    f"server-port={port}\nserver-portv6={port + 1}\n"
                    "level-name=Bedrock level\n",
                    encoding="utf-8",
                )
            else:
                _update_server_properties_port(sdir, port, motd=motd, online_mode=online_mode, software="bedrock")
            return "binary", bin_name, "", 0

        if sw == "velocity":
            url, jv = mc_api.resolve_server_download("velocity", mc_version)
            runtime_mgr.ensure_java(jv)
            rt.append_line(f"[Sanourah] Downloading Velocity proxy {mc_version} server.jar...")
            runtime_mgr.download_file(url, sdir / "server.jar", min_free_after_mb=250)
            (sdir / "plugins").mkdir(exist_ok=True)
            vcfg = sdir / "velocity.toml"
            if not vcfg.is_file():
                safe_motd = (motd or "Sanourah Velocity Network").replace('"', "'")
                vcfg.write_text(
                    'config-version = "2.7"\n'
                    f'bind = "0.0.0.0:{port}"\n'
                    f'motd = "<green>{safe_motd}</green>"\n'
                    "show-max-players = 100\n"
                    f'online-mode = {"true" if online_mode else "false"}\n'
                    'player-info-forwarding-mode = "none"\n'
                    'forwarding-secret-file = "forwarding.secret"\n\n'
                    "[servers]\n"
                    'lobby = "127.0.0.1:25565"\n'
                    'try = ["lobby"]\n\n'
                    "[forced-hosts]\n",
                    encoding="utf-8",
                )
            else:
                _update_velocity_toml_port(sdir, port)
            fsec = sdir / "forwarding.secret"
            if not fsec.is_file():
                fsec.write_text(secrets.token_hex(12), encoding="utf-8")
            return "jar", "server.jar", "", jv

        if sw == "neoforge":
            url, nf_ver, jv = mc_api.resolve_neoforge_installer(
                mc_version, exact_loader_ver or None
            )
            java_bin = runtime_mgr.ensure_java(jv)
            self._run_installer_jar(rt, sdir, java_bin, url, "neoforge-installer.jar")
            lmode, ltarget, _, _ = detect_launch_config(sdir)
            return lmode, ltarget, nf_ver, jv

        if sw == "forge":
            url, f_ver, jv = mc_api.resolve_forge_installer(
                mc_version, exact_loader_ver or None
            )
            java_bin = runtime_mgr.ensure_java(jv)
            self._run_installer_jar(rt, sdir, java_bin, url, "forge-installer.jar")
            lmode, ltarget, _, _ = detect_launch_config(sdir)
            return lmode, ltarget, f_ver, jv

        if sw == "fabric":
            url, l_ver, jv = mc_api.resolve_fabric_jar_url(
                mc_version, exact_loader_ver or None
            )
            runtime_mgr.ensure_java(jv)
            rt.append_line(f"[Sanourah] Downloading Fabric server JAR ({l_ver})...")
            runtime_mgr.download_file(url, sdir / "server.jar", min_free_after_mb=250)
            return "jar", "server.jar", l_ver, jv

        # paper, purpur, or vanilla
        url, jv = mc_api.resolve_server_download(sw, mc_version)
        runtime_mgr.ensure_java(jv)
        rt.append_line(f"[Sanourah] Downloading {sw} {mc_version} server.jar...")
        runtime_mgr.download_file(url, sdir / "server.jar", min_free_after_mb=250)
        return "jar", "server.jar", "", jv

    def create_server(self, payload: dict[str, Any], actor: str = "panel") -> dict[str, Any]:
        name, port, memory_mb, motd, online_mode = self._validate_common_create(payload)
        software = str(payload.get("software", "")).lower().strip()
        if software not in ALLOWED_SOFTWARE:
            raise ValueError(f"Software must be one of: {', '.join(ALLOWED_SOFTWARE)}.")

        if games.is_standalone_game(software):
            ad = games.get_adapter(software)
            assert ad is not None
            pre = ad.preflight_check()
            if pre["blockers"]:
                raise ValueError(" ".join(pre["blockers"]))
            runtime_mgr.require_free_disk_mb(max(450, ad.min_disk_mb))
            game_cfg = dict(payload.get("game_config") or {})
            if payload.get("variant") and "variant" not in game_cfg:
                game_cfg["variant"] = str(payload["variant"])
            for f in ad.extra_fields:
                fk = f["key"]
                if fk in payload and fk not in game_cfg:
                    game_cfg[fk] = payload[fk]
            extra_ports: dict[str, int] = {}
            used_all = {int(s["port"]) for s in db.list_servers()} | {port}
            for ep in ad.extra_ports:
                cand = port + int(ep.get("offset") or 1)
                while cand in used_all or cand > 65535:
                    cand = cand + 1 if cand < 65535 else 1025
                extra_ports[ep["key"]] = cand
                used_all.add(cand)

            mc_version = str(payload.get("mc_version") or game_cfg.get("variant") or "latest").strip()
            java_major = 25 if software == "hytale" else 0
            server_id = f"{_slugify(name)}-{secrets.token_hex(3)}"
            sdir = self.server_dir(server_id)
            sdir.mkdir(parents=True, exist_ok=True)
            safe_persist_cfg = {k: v for k, v in game_cfg.items() if "password" not in k.lower() or k == "rcon_password"}
            record = {
                "id": server_id,
                "name": name,
                "game_id": ad.id,
                "software": software,
                "mc_version": mc_version,
                "port": port,
                "extra_ports_json": json.dumps(extra_ports),
                "game_config_json": json.dumps(safe_persist_cfg),
                "memory_mb": memory_mb,
                "java_major": java_major,
                "install_state": "installing",
                "install_error": None,
                "created_at": db.utc_now_iso(),
                "loader_version": "",
                "launch_mode": "binary",
                "launch_target": software,
                "jvm_args": "",
                "auto_restart": 0,
            }
            db.insert_server(record)
            db.add_audit_log(actor, "server", f"Created {ad.name} server '{name}' on :{port}")
            rt = self._rt(server_id)
            rt.append_line(f"[Sanourah] Installing {ad.name} ({mc_version})...")

            def _standalone_worker() -> None:
                try:
                    res = ad.install(sdir, record, game_cfg, rt.append_line)
                    upd: dict[str, Any] = {
                        "launch_mode": res.get("launch_mode", "binary"),
                        "launch_target": res.get("launch_target", software),
                        "mc_version": str(res.get("version") or mc_version),
                        "install_state": "ready",
                        "install_error": None,
                    }
                    if "java_major" in res:
                        upd["java_major"] = int(res["java_major"])
                    if isinstance(res.get("game_cfg"), dict):
                        upd["game_config_json"] = json.dumps(res["game_cfg"])
                    if isinstance(res.get("extra_ports"), dict):
                        upd["extra_ports_json"] = json.dumps(res["extra_ports"])
                    db.update_server_fields(server_id, **upd)
                    runtime_mgr.invalidate_size_cache(sdir)
                    rt.append_line(f"[Sanourah] {ad.name} server files installed and ready!")
                except Exception as exc:
                    db.update_server_install(server_id, "error", str(exc))
                    rt.append_line(f"[Sanourah] Install failed: {exc}")

            threading.Thread(target=_standalone_worker, daemon=True).start()
            return self.get_server(server_id)

        mc_version = str(payload.get("mc_version", "")).strip()
        if software == "palworld" and not mc_version:
            mc_version = "latest"
        if not mc_version:
            raise ValueError("Minecraft version is required.")

        runtime_mgr.require_free_disk_mb(4500 if software == "palworld" else 450)
        java_major = mc_api.get_required_java_major(mc_version, software)
        server_id = f"{_slugify(name)}-{secrets.token_hex(3)}"
        sdir = self.server_dir(server_id)
        sdir.mkdir(parents=True, exist_ok=True)
        if software not in ("bedrock", "velocity", "palworld"):
            (sdir / "eula.txt").write_text("eula=true\n", encoding="utf-8")
            _update_server_properties_port(sdir, port, motd=motd, online_mode=online_mode)
        elif software == "palworld":
            _ensure_palworld_settings(
                sdir, port, server_name=name, description=motd, server_id=server_id
            )

        if software in ("fabric", "neoforge", "forge"):
            (sdir / "mods").mkdir(exist_ok=True)
        elif software in ("paper", "purpur", "velocity"):
            (sdir / "plugins").mkdir(exist_ok=True)
        elif software == "bedrock":
            (sdir / "worlds").mkdir(exist_ok=True)

        if software == "bedrock":
            launch_mode = "binary"
            launch_target = "bedrock_server.exe" if IS_WINDOWS else "bedrock_server"
        elif software == "palworld":
            launch_mode = "binary"
            launch_target = "PalServer.exe" if IS_WINDOWS else "Pal/Binaries/Linux/PalServer-Linux-Shipping"
        elif software in ("neoforge", "forge"):
            launch_mode = "args_file"
            launch_target = "server.jar"
        else:
            launch_mode = "jar"
            launch_target = "server.jar"
        record = {
            "id": server_id,
            "name": name,
            "game_id": "palworld" if software == "palworld" else "minecraft",
            "software": software,
            "mc_version": mc_version,
            "port": port,
            "memory_mb": memory_mb,
            "java_major": java_major,
            "install_state": "installing",
            "install_error": None,
            "created_at": db.utc_now_iso(),
            "loader_version": "",
            "launch_mode": launch_mode,
            "launch_target": launch_target,
            "jvm_args": "",
            "auto_restart": 0,
        }
        db.insert_server(record)
        db.add_audit_log(
            actor,
            "server",
            f"Created server '{record['name']}' ({record['software']} {record['mc_version']}) on :{record['port']}",
        )
        rt = self._rt(server_id)
        rt.append_line(
            f"[Sanourah] Creating {software} {mc_version} server "
            f"({'Native Binary' if java_major == 0 else f'Java {java_major}'})..."
        )

        def _worker() -> None:
            try:
                lmode, ltarget, lver, jv = self._install_loader_in_dir(
                    rt,
                    sdir,
                    software,
                    mc_version,
                    port=port,
                    motd=motd,
                    online_mode=online_mode,
                    server_name=name,
                    server_id=server_id,
                )
                db.update_server_fields(
                    server_id,
                    launch_mode=lmode,
                    launch_target=ltarget,
                    loader_version=lver,
                    java_major=jv,
                    install_state="ready",
                    install_error=None,
                )
                runtime_mgr.invalidate_size_cache(sdir)
                rt.append_line("[Sanourah] Server files installed and ready!")
            except Exception as exc:
                db.update_server_install(server_id, "error", str(exc))
                rt.append_line(f"[Sanourah] Install failed: {exc}")

        threading.Thread(target=_worker, daemon=True).start()
        return self.get_server(server_id)

    def reinstall_server(
        self,
        server_id: str,
        software: str | None = None,
        mc_version: str | None = None,
        actor: str = "panel",
    ) -> dict[str, Any]:
        """Repair a failed install or switch/upgrade server software & MC version in-place (worlds preserved)."""
        srv = self._require_server(server_id)
        rt = self._rt(server_id)
        with rt.lock:
            if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress or rt.maintenance_in_progress:
                raise RuntimeError("Stop the server (and wait for pending maintenance) before reinstalling or changing its version.")
            rt.maintenance_in_progress = True

        sw = (software or srv["software"]).lower().strip()
        if sw not in ALLOWED_SOFTWARE:
            with rt.lock:
                rt.maintenance_in_progress = False
            raise ValueError(f"Software must be one of: {', '.join(ALLOWED_SOFTWARE)}.")
        ver = (mc_version or srv["mc_version"]).strip()
        if sw == "palworld" and (not ver or ver == "custom"):
            ver = "latest"
        if not ver or ver == "custom":
            with rt.lock:
                rt.maintenance_in_progress = False
            raise ValueError("Choose a specific Minecraft version to install.")

        try:
            runtime_mgr.require_free_disk_mb(4500 if sw == "palworld" else 400)
            sdir = self.server_dir(server_id)
            sdir.mkdir(parents=True, exist_ok=True)
            if sw in ("fabric", "neoforge", "forge"):
                (sdir / "mods").mkdir(exist_ok=True)
            elif sw in ("paper", "purpur", "velocity"):
                (sdir / "plugins").mkdir(exist_ok=True)

            db.update_server_fields(
                server_id,
                software=sw,
                mc_version=ver,
                install_state="installing",
                install_error=None,
            )
            db.add_audit_log(actor, "server", f"Reinstalling '{srv['name']}' as {sw} {ver}")
            rt.append_line(f"[Sanourah] Installing/updating server software to {sw} {ver} (worlds preserved)...")

            def _worker() -> None:
                try:
                    lmode, ltarget, lver, jv = self._install_loader_in_dir(
                        rt,
                        sdir,
                        sw,
                        ver,
                        port=int(srv["port"]),
                        motd="",
                        server_name=srv["name"],
                        server_id=server_id,
                    )
                    db.update_server_fields(
                        server_id,
                        software=sw,
                        mc_version=ver,
                        launch_mode=lmode,
                        launch_target=ltarget,
                        loader_version=lver,
                        java_major=jv,
                        install_state="ready",
                        install_error=None,
                    )
                    runtime_mgr.invalidate_size_cache(sdir)
                    rt_lbl = "Native Binary" if jv == 0 else f"Java {jv}"
                    rt.append_line(f"[Sanourah] Updated to {sw} {ver} ({rt_lbl}) and ready!")
                except Exception as exc:
                    db.update_server_install(server_id, "error", str(exc))
                    rt.append_line(f"[Sanourah] Update/reinstall failed: {exc}")
                finally:
                    with rt.lock:
                        rt.maintenance_in_progress = False

            threading.Thread(target=_worker, daemon=True).start()
            return self.get_server(server_id)
        except Exception:
            with rt.lock:
                rt.maintenance_in_progress = False
            raise

    def check_palworld_updates(self, server_id: str) -> dict[str, Any]:
        """Manually query Steam AppID 2394010 manifest metadata and compare without auto-updating."""
        srv = self._require_server(server_id)
        if (srv.get("software") or "").lower() != "palworld":
            raise ValueError("Steam update checks are only available for Palworld servers.")
        sdir = self.server_dir(server_id)
        local = _read_local_palworld_steam_meta(sdir)
        steam = mc_api.get_palworld_steam_info(timeout=6.0)
        inst_man = local.get("installed_manifest", "")
        lat_man = steam.get("latest_manifest", "")
        inst_bid = local.get("installed_buildid", "")
        lat_bid = steam.get("buildid", "")

        update_available: bool | None
        if inst_man and lat_man:
            update_available = inst_man != lat_man
        elif inst_bid and lat_bid:
            update_available = inst_bid != lat_bid
        else:
            update_available = None

        status = (
            "unknown"
            if update_available is None
            else ("update_available" if update_available else "up_to_date")
        )
        return {
            "software": "palworld",
            "auto_update": False,
            "status": status,
            "update_available": update_available,
            "depot_id": steam.get("depot_id", local.get("depot_id", "")),
            "installed_manifest": inst_man,
            "latest_manifest": lat_man,
            "installed_buildid": inst_bid,
            "latest_buildid": lat_bid,
            "latest_updated_at": steam.get("timeupdated", 0),
            "updated_at": local.get("updated_at", ""),
            "manifest_source": local.get("manifest_source", ""),
        }

    def request_palworld_update(self, server_id: str, actor: str = "panel") -> dict[str, Any]:
        """Explicit user-requested manual Palworld server update via DepotDownloader (never automatic)."""
        srv = self._require_server(server_id)
        if (srv.get("software") or "").lower() != "palworld":
            raise ValueError("This update trigger is only for Palworld servers.")
        db.add_audit_log(actor, "server", f"Requested manual Palworld update for '{srv['name']}'")
        return self.reinstall_server(server_id, software="palworld", mc_version="latest", actor=actor)

    def _install_mrpack_from_file(
        self,
        server_id: str,
        rt: ServerRuntime,
        sdir: Path,
        mrpack_path: Path,
        port: int,
        motd: str,
        online_mode: bool,
        mark_ready: bool = True,
    ) -> None:
        with zipfile.ZipFile(mrpack_path, "r") as zf:
            try:
                idx_info = zf.getinfo("modrinth.index.json")
            except KeyError as exc:
                raise ValueError("Invalid .mrpack archive: modrinth.index.json is missing.") from exc
            if idx_info.file_size > 16 * 1024 * 1024:
                raise RuntimeError("modrinth.index.json exceeds maximum allowed size (16 MB).")
            index = json.loads(zf.read(idx_info).decode("utf-8"))

        deps = index.get("dependencies") or {}
        mc_version = deps.get("minecraft", "")
        if not mc_version:
            raise ValueError("modrinth.index.json does not specify minecraft version.")

        software = "vanilla"
        loader_ver = ""
        if "neoforge" in deps:
            software = "neoforge"
            loader_ver = deps["neoforge"]
        elif "forge" in deps:
            software = "forge"
            loader_ver = deps["forge"]
        elif "fabric-loader" in deps:
            software = "fabric"
            loader_ver = deps["fabric-loader"]

        rt.append_line(
            f"[Sanourah] Installing Modrinth pack ({software} {loader_ver} on MC {mc_version})..."
        )
        lmode, ltarget, resolved_lver, jv = self._install_loader_in_dir(
            rt, sdir, software, mc_version, exact_loader_ver=loader_ver
        )
        db.update_server_fields(
            server_id,
            software=software,
            mc_version=mc_version,
            loader_version=resolved_lver,
            launch_mode=lmode,
            launch_target=ltarget,
            java_major=jv,
        )

        files = [
            f
            for f in index.get("files", [])
            if (f.get("env") or {}).get("server") != "unsupported" and f.get("downloads")
        ]
        if len(files) > 2500:
            raise RuntimeError("Modrinth modpack exceeds maximum allowed file count (2500).")
        total = len(files)
        rt.append_line(f"[Sanourah] Downloading {total} modpack files...")
        sdir_resolved = sdir.resolve()

        def _dl_one(entry: dict[str, Any]) -> None:
            rel = str(entry.get("path", "")).lstrip("/")
            if not rel:
                return
            dest = (sdir_resolved / rel).resolve()
            if not str(dest).startswith(str(sdir_resolved) + os.sep):
                raise RuntimeError(f"Unsafe .mrpack file path: {rel}")
            url = entry["downloads"][0]
            runtime_mgr.download_file(
                url, dest, min_free_after_mb=300, allow_private=False, require_https=True, max_bytes=250 * 1024 * 1024
            )
            expected_sha1 = str((entry.get("hashes") or {}).get("sha1") or "").strip().lower()
            if len(expected_sha1) == 40:
                h = hashlib.sha1()
                with open(dest, "rb") as fh:
                    while True:
                        blk = fh.read(256 * 1024)
                        if not blk:
                            break
                        h.update(blk)
                if h.hexdigest().lower() != expected_sha1:
                    dest.unlink(missing_ok=True)
                    raise RuntimeError(f"SHA-1 mismatch for .mrpack file '{rel}'.")

        done_count = 0
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_dl_one, item) for item in files]
            for fut in as_completed(futs):
                fut.result()
                done_count += 1
                if done_count % 15 == 0 or done_count == total:
                    rt.append_line(f"[Sanourah] Downloaded {done_count}/{total} files...")

        rt.append_line("[Sanourah] Extracting pack overrides...")
        _safe_extract_zip(mrpack_path, sdir, flatten_single_root=False, subpath_prefix="overrides")
        _safe_extract_zip(mrpack_path, sdir, flatten_single_root=False, subpath_prefix="server-overrides")
        (sdir / "eula.txt").write_text("eula=true\n", encoding="utf-8")
        _update_server_properties_port(sdir, port, motd=motd, online_mode=online_mode)

        lmode, ltarget, _, _ = detect_launch_config(sdir)
        upd_fields: dict[str, Any] = {"launch_mode": lmode, "launch_target": ltarget}
        if mark_ready:
            upd_fields["install_state"] = "ready"
            upd_fields["install_error"] = None
        db.update_server_fields(server_id, **upd_fields)
        runtime_mgr.invalidate_size_cache(sdir)
        if mark_ready:
            rt.append_line("[Sanourah] Modrinth modpack installed and ready!")

    def _install_cf_manifest_from_zip(
        self,
        server_id: str,
        rt: ServerRuntime,
        sdir: Path,
        zip_path: Path,
        api_key: str,
        port: int,
        motd: str,
        online_mode: bool,
        mark_ready: bool = True,
    ) -> None:
        with zipfile.ZipFile(zip_path, "r") as zf:
            try:
                man_info = zf.getinfo("manifest.json")
            except KeyError as exc:
                raise ValueError("Invalid CurseForge zip: manifest.json is missing.") from exc
            if man_info.file_size > 16 * 1024 * 1024:
                raise RuntimeError("manifest.json exceeds maximum allowed size (16 MB).")
            manifest = json.loads(zf.read(man_info).decode("utf-8"))

        mc_obj = manifest.get("minecraft") or {}
        mc_version = mc_obj.get("version", "")
        mod_loaders = mc_obj.get("modLoaders") or []
        primary_loader = next(
            (m.get("id", "") for m in mod_loaders if m.get("primary")),
            mod_loaders[0].get("id", "") if mod_loaders else "",
        )
        software = "vanilla"
        loader_ver = ""
        if primary_loader.startswith("neoforge-"):
            software = "neoforge"
            loader_ver = primary_loader[len("neoforge-"):]
        elif primary_loader.startswith("forge-"):
            software = "forge"
            loader_ver = primary_loader[len("forge-"):]
        elif primary_loader.startswith("fabric-"):
            software = "fabric"
            loader_ver = primary_loader[len("fabric-"):]

        rt.append_line(
            f"[Sanourah] Installing CurseForge manifest ({software} {loader_ver} on MC {mc_version})..."
        )
        lmode, ltarget, resolved_lver, jv = self._install_loader_in_dir(
            rt, sdir, software, mc_version, exact_loader_ver=loader_ver
        )
        db.update_server_fields(
            server_id,
            software=software,
            mc_version=mc_version,
            loader_version=resolved_lver,
            launch_mode=lmode,
            launch_target=ltarget,
            java_major=jv,
        )

        mods_dir = sdir / "mods"
        mods_dir.mkdir(exist_ok=True)
        overrides_dir = manifest.get("overrides") or "overrides"
        _safe_extract_zip(zip_path, sdir, flatten_single_root=False, subpath_prefix=overrides_dir)

        cf_files = manifest.get("files") or []
        if len(cf_files) > 2500:
            raise RuntimeError("CurseForge modpack exceeds maximum allowed file count (2500).")
        total = len(cf_files)
        rt.append_line(f"[Sanourah] Resolving and downloading {total} CurseForge mods...")
        restricted: list[str] = []
        restricted_lock = threading.Lock()

        def _dl_cf(entry: dict[str, Any]) -> None:
            pid = int(entry["projectID"])
            fid = int(entry["fileID"])
            info = mc_api.get_curseforge_file_info(api_key, pid, fid)
            url = info.get("downloadUrl")
            fname = info.get("fileName") or f"mod-{pid}-{fid}.jar"
            if not url:
                with restricted_lock:
                    restricted.append(f"{fname} (project {pid})")
                return
            runtime_mgr.download_file(url, mods_dir / os.path.basename(fname), min_free_after_mb=250)

        done_count = 0
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_dl_cf, item) for item in cf_files]
            for fut in as_completed(futs):
                fut.result()
                done_count += 1
                if done_count % 15 == 0 or done_count == total:
                    rt.append_line(f"[Sanourah] Processed {done_count}/{total} mods...")

        if restricted:
            rt.append_line(
                "[Sanourah] Note: These mods blocked third-party API downloads on CurseForge; upload them manually to mods/ if needed: "
                + ", ".join(restricted[:10])
                + ("..." if len(restricted) > 10 else "")
            )

        (sdir / "eula.txt").write_text("eula=true\n", encoding="utf-8")
        _update_server_properties_port(sdir, port, motd=motd, online_mode=online_mode)
        lmode, ltarget, _, _ = detect_launch_config(sdir)
        upd_fields: dict[str, Any] = {"launch_mode": lmode, "launch_target": ltarget}
        if mark_ready:
            upd_fields["install_state"] = "ready"
            upd_fields["install_error"] = None
        db.update_server_fields(server_id, **upd_fields)
        runtime_mgr.invalidate_size_cache(sdir)
        if mark_ready:
            rt.append_line("[Sanourah] CurseForge modpack installed and ready!")

    def create_from_modrinth_pack(
        self, payload: dict[str, Any], actor: str = "panel"
    ) -> dict[str, Any]:
        name, port, memory_mb, motd, online_mode = self._validate_common_create(payload)
        project_id = str(payload.get("project_id", "")).strip()
        if not project_id:
            raise ValueError("Modrinth project_id is required.")
        version_id = str(payload.get("version_id", "")).strip()

        versions = mc_api.get_modrinth_pack_versions(project_id)
        if not versions:
            raise ValueError("This Modrinth project has no downloadable .mrpack versions.")
        chosen = next((v for v in versions if v["id"] == version_id), versions[0]) if version_id else versions[0]
        mrpack_url = chosen["url"]
        mc_ver = (chosen.get("game_versions") or ["1.21.1"])[0]

        runtime_mgr.require_free_disk_mb(600)
        server_id = f"{_slugify(name)}-{secrets.token_hex(3)}"
        sdir = self.server_dir(server_id)
        sdir.mkdir(parents=True, exist_ok=True)
        TMP_DIR.mkdir(parents=True, exist_ok=True)

        record = {
            "id": server_id,
            "name": name,
            "software": "modpack",
            "mc_version": mc_ver,
            "port": port,
            "memory_mb": memory_mb,
            "java_major": mc_api.get_required_java_major(mc_ver),
            "install_state": "installing",
            "install_error": None,
            "created_at": db.utc_now_iso(),
            "loader_version": "",
            "launch_mode": "jar",
            "launch_target": "server.jar",
            "jvm_args": "",
            "auto_restart": 0,
            "pack_source": "modrinth",
            "pack_id": project_id,
            "pack_version_id": str(chosen.get("id") or version_id),
            "pack_version_name": str(chosen.get("version_number") or chosen.get("name") or chosen.get("filename") or ""),
        }
        db.insert_server(record)
        db.add_audit_log(actor, "server", f"Imported Modrinth pack '{record['name']}' on :{record['port']}")
        rt = self._rt(server_id)
        rt.append_line(f"[Sanourah] Downloading Modrinth modpack ({chosen['filename']})...")

        def _worker() -> None:
            tmp_pack = TMP_DIR / f"{server_id}.mrpack"
            try:
                runtime_mgr.download_file(mrpack_url, tmp_pack, min_free_after_mb=350)
                self._install_mrpack_from_file(
                    server_id, rt, sdir, tmp_pack, port, motd, online_mode
                )
            except Exception as exc:
                db.update_server_install(server_id, "error", str(exc))
                rt.append_line(f"[Sanourah] Modpack install failed: {exc}")
            finally:
                tmp_pack.unlink(missing_ok=True)

        threading.Thread(target=_worker, daemon=True).start()
        return self.get_server(server_id)

    def create_from_curseforge_pack(
        self, payload: dict[str, Any], actor: str = "panel"
    ) -> dict[str, Any]:
        name, port, memory_mb, motd, online_mode = self._validate_common_create(payload)
        api_key = db.get_setting("curseforge_api_key", "").strip()
        if not api_key:
            raise ValueError("Configure your CurseForge API key in Settings first.")
        mod_id = int(payload.get("mod_id", 0))
        file_id = int(payload.get("file_id", 0))
        if not mod_id:
            raise ValueError("CurseForge mod_id is required.")
        if not file_id:
            files = mc_api.get_curseforge_files(api_key, mod_id, limit=5)
            if not files:
                raise ValueError("No downloadable CurseForge files found for this modpack.")
            file_id = int(files[0]["id"])

        runtime_mgr.require_free_disk_mb(800)
        finfo = mc_api.get_curseforge_file_info(api_key, mod_id, file_id)
        sp_id = finfo.get("serverPackFileId")
        is_server_pack = bool(finfo.get("isServerPack"))
        target_info = finfo
        if sp_id and not is_server_pack:
            sp_info = mc_api.get_curseforge_file_info(api_key, mod_id, int(sp_id))
            if sp_info.get("downloadUrl"):
                target_info = sp_info
                is_server_pack = True

        dl_url = target_info.get("downloadUrl")
        if not dl_url:
            raise RuntimeError(
                "This CurseForge file blocks API downloads. Download the Server Pack ZIP in your browser and upload it under Discover & Import -> Upload / Direct URL."
            )

        game_vers = target_info.get("gameVersions") or finfo.get("gameVersions") or []
        mc_ver = next((v for v in game_vers if re.match(r"^(\d+\.\d+)", v)), "1.21.1")
        java_major = mc_api.get_required_java_major(mc_ver)

        server_id = f"{_slugify(name)}-{secrets.token_hex(3)}"
        sdir = self.server_dir(server_id)
        sdir.mkdir(parents=True, exist_ok=True)
        TMP_DIR.mkdir(parents=True, exist_ok=True)

        record = {
            "id": server_id,
            "name": name,
            "software": "modpack",
            "mc_version": mc_ver,
            "port": port,
            "memory_mb": memory_mb,
            "java_major": java_major,
            "install_state": "installing",
            "install_error": None,
            "created_at": db.utc_now_iso(),
            "loader_version": "",
            "launch_mode": "jar",
            "launch_target": "server.jar",
            "jvm_args": "",
            "auto_restart": 0,
            "pack_source": "curseforge",
            "pack_id": str(mod_id),
            "pack_version_id": str(file_id),
            "pack_version_name": str(finfo.get("displayName") or finfo.get("fileName") or file_id),
        }
        db.insert_server(record)
        db.add_audit_log(actor, "server", f"Imported CurseForge pack '{record['name']}' on :{record['port']}")
        rt = self._rt(server_id)
        rt.append_line(
            f"[Sanourah] Downloading CurseForge {'Server Pack' if is_server_pack else 'Modpack'} ({target_info.get('fileName')})..."
        )

        def _worker() -> None:
            tmp_zip = TMP_DIR / f"{server_id}.zip"
            try:
                runtime_mgr.download_file(dl_url, tmp_zip, min_free_after_mb=400)
                if is_server_pack:
                    self._finish_server_pack_zip(
                        server_id, rt, sdir, tmp_zip, mc_ver, java_major, port, motd, online_mode
                    )
                else:
                    with zipfile.ZipFile(tmp_zip, "r") as zf:
                        has_manifest = "manifest.json" in zf.namelist()
                    if has_manifest:
                        self._install_cf_manifest_from_zip(
                            server_id, rt, sdir, tmp_zip, api_key, port, motd, online_mode
                        )
                    else:
                        self._finish_server_pack_zip(
                            server_id, rt, sdir, tmp_zip, mc_ver, java_major, port, motd, online_mode
                        )
            except Exception as exc:
                db.update_server_install(server_id, "error", str(exc))
                rt.append_line(f"[Sanourah] CurseForge install failed: {exc}")
            finally:
                tmp_zip.unlink(missing_ok=True)

        threading.Thread(target=_worker, daemon=True).start()
        return self.get_server(server_id)

    def _normalize_palworld_import_layout(self, sdir: Path) -> None:
        """Promote nested save-only backup trees (Saved/ or SaveGames/) into Pal/Saved/."""
        if (sdir / "Pal").is_dir():
            return
        if (sdir / "Saved" / "SaveGames").is_dir() or (sdir / "Saved" / "Config").is_dir():
            (sdir / "Pal").mkdir(exist_ok=True)
            shutil.move(str(sdir / "Saved"), str(sdir / "Pal" / "Saved"))
            return
        if (sdir / "SaveGames").is_dir() or (sdir / "Config" / "LinuxServer" / "PalWorldSettings.ini").is_file() or (sdir / "Config" / "WindowsServer" / "PalWorldSettings.ini").is_file():
            pal_saved = sdir / "Pal" / "Saved"
            pal_saved.mkdir(parents=True, exist_ok=True)
            for sub in ("SaveGames", "Config", "Logs", "Crashes"):
                src = sdir / sub
                if src.is_dir() and not src.is_symlink() and not (pal_saved / sub).exists():
                    shutil.move(str(src), str(pal_saved / sub))

    def _finalize_imported_server(
        self,
        server_id: str,
        rt: ServerRuntime,
        sdir: Path,
        mc_ver: str,
        java_major: int,
        port: int,
        motd: str,
        online_mode: bool,
        name: str = "",
        software_hint: str = "auto",
        mark_ready: bool = True,
    ) -> None:
        for sh_file in list(sdir.glob("*.sh")) + list(sdir.glob("Pal/*.sh")):
            try:
                raw_sh = sh_file.read_bytes().replace(b"\r\n", b"\n")
                sh_file.write_bytes(raw_sh)
                if not IS_WINDOWS:
                    sh_file.chmod(sh_file.stat().st_mode | 0o111)
            except Exception:
                pass

        self._normalize_palworld_import_layout(sdir)
        lmode, ltarget, det_sw, det_jv = detect_launch_config(sdir)
        has_pal_tree = (
            det_sw == "palworld"
            or (sdir / "PalServer.sh").is_file()
            or (sdir / "PalServer.exe").is_file()
            or (sdir / "Pal" / "Saved").is_dir()
            or software_hint == "palworld"
        )
        pal_bin_rel = "PalServer.exe" if IS_WINDOWS else "Pal/Binaries/Linux/PalServer-Linux-Shipping"

        if has_pal_tree and det_sw in (None, "palworld"):
            if not (sdir / pal_bin_rel).is_file():
                rt.append_line("[Sanourah] Palworld binaries missing from imported save — installing dedicated server files via DepotDownloader...")
                runtime_mgr.require_free_disk_mb(4500)
                lmode, ltarget, lver, _ = self._install_loader_in_dir(
                    rt,
                    sdir,
                    "palworld",
                    "latest",
                    port=port,
                    motd=motd,
                    server_name=name,
                    server_id=server_id,
                )
            else:
                bin_path = sdir / pal_bin_rel
                if not IS_WINDOWS:
                    bin_path.chmod(bin_path.stat().st_mode | 0o755)
                    sh_path = sdir / "PalServer.sh"
                    if sh_path.is_file():
                        sh_path.chmod(sh_path.stat().st_mode | 0o755)
                    sdk_so = runtime_mgr.ensure_steam_sdk64(log_cb=rt.append_line)
                    if sdk_so and sdk_so.is_file():
                        local_sdk = sdir / "linux64" / "steamclient.so"
                        local_sdk.parent.mkdir(parents=True, exist_ok=True)
                        if not local_sdk.is_file():
                            shutil.copy2(str(sdk_so), str(local_sdk))
                _ensure_palworld_settings(
                    sdir,
                    port,
                    server_name=name or motd or "Crafty Neko Palworld",
                    description=motd if name else "",
                    server_id=server_id,
                )
                _record_palworld_steam_meta(sdir)
                lmode, ltarget, lver = "binary", pal_bin_rel, "steam-2394010"

            upd_fields: dict[str, Any] = {
                "software": "palworld",
                "mc_version": "latest",
                "java_major": 0,
                "launch_mode": lmode,
                "launch_target": ltarget,
                "loader_version": lver,
            }
            if mark_ready:
                upd_fields["install_state"] = "ready"
                upd_fields["install_error"] = None
            db.update_server_fields(server_id, **upd_fields)
            runtime_mgr.invalidate_size_cache(sdir)
            if mark_ready:
                rt.append_line(f"[Sanourah] Palworld imported and ready! Launch target: {lmode} -> {ltarget}")
            return

        if det_sw != "bedrock":
            (sdir / "eula.txt").write_text("eula=true\n", encoding="utf-8")
        _update_server_properties_port(sdir, port, motd=motd, online_mode=online_mode, software=det_sw or "")

        final_jv = det_jv if det_jv is not None else java_major
        if final_jv > 0:
            runtime_mgr.ensure_java(final_jv)
        upd_fields = {
            "software": det_sw or ("neoforge" if (sdir / "mods").is_dir() else "custom"),
            "mc_version": mc_ver,
            "java_major": final_jv,
            "launch_mode": lmode,
            "launch_target": ltarget,
        }
        if mark_ready:
            upd_fields["install_state"] = "ready"
            upd_fields["install_error"] = None
        db.update_server_fields(server_id, **upd_fields)
        runtime_mgr.invalidate_size_cache(sdir)
        if mark_ready:
            rt_lbl = "Native Binary" if final_jv == 0 else f"Java {final_jv}"
            rt.append_line(
                f"[Sanourah] Ready! Launch target: {lmode} -> {ltarget} ({rt_lbl})"
            )

    def _finish_server_pack_zip(
        self,
        server_id: str,
        rt: ServerRuntime,
        sdir: Path,
        zip_path: Path,
        mc_ver: str,
        java_major: int,
        port: int,
        motd: str,
        online_mode: bool,
        mark_ready: bool = True,
        name: str = "",
        software_hint: str = "auto",
    ) -> None:
        rt.append_line("[Sanourah] Extracting server pack archive...")
        count = _safe_extract_zip(zip_path, sdir, flatten_single_root=True)
        rt.append_line(f"[Sanourah] Extracted {count} files.")
        self._finalize_imported_server(
            server_id,
            rt,
            sdir,
            mc_ver,
            java_major,
            port,
            motd,
            online_mode,
            name=name,
            software_hint=software_hint,
            mark_ready=mark_ready,
        )

    def import_server_archive(
        self,
        payload: dict[str, Any],
        local_file_path: Path | None = None,
        source_url: str = "",
        filename: str = "",
        actor: str = "panel",
        delete_local_file: bool = True,
    ) -> dict[str, Any]:
        """Server import from an uploaded .zip / .tar.gz / .mrpack / .jar or direct http(s) URL."""
        name, port, memory_mb, motd, online_mode = self._validate_common_create(payload)
        if not local_file_path and not source_url.strip():
            raise ValueError("Provide either an uploaded archive or a direct download URL.")
        if source_url.strip():
            source_url = runtime_mgr.validate_http_url(source_url)
        software_hint = str(payload.get("software", "auto")).lower().strip() or "auto"
        java_major = 0 if software_hint == "palworld" else int(payload.get("java_major") or 21)
        if java_major != 0 and java_major not in runtime_mgr.SUPPORTED_JAVA_MAJORS:
            java_major = 21

        runtime_mgr.require_free_disk_mb(600)
        server_id = f"{_slugify(name)}-{secrets.token_hex(3)}"
        sdir = self.server_dir(server_id)
        sdir.mkdir(parents=True, exist_ok=True)
        TMP_DIR.mkdir(parents=True, exist_ok=True)

        raw_name = filename or (source_url.split("?")[0].rsplit("/", 1)[-1] if source_url else "import.zip")
        low_name = raw_name.lower()

        record = {
            "id": server_id,
            "name": name,
            "software": "palworld" if software_hint == "palworld" else "custom",
            "mc_version": "latest" if software_hint == "palworld" else "custom",
            "port": port,
            "memory_mb": memory_mb,
            "java_major": java_major,
            "install_state": "installing",
            "install_error": None,
            "created_at": db.utc_now_iso(),
            "loader_version": "",
            "launch_mode": "binary" if software_hint == "palworld" else "jar",
            "launch_target": ("PalServer.exe" if IS_WINDOWS else "Pal/Binaries/Linux/PalServer-Linux-Shipping") if software_hint == "palworld" else "server.jar",
            "jvm_args": "",
            "auto_restart": 0,
        }
        db.insert_server(record)
        db.add_audit_log(actor, "server", f"Imported server '{record['name']}' from '{raw_name}' on :{record['port']}")
        rt = self._rt(server_id)
        rt.append_line(f"[Sanourah] Importing '{raw_name}'...")

        def _worker() -> None:
            work_file = local_file_path
            cleanup_work = local_file_path is not None and delete_local_file
            try:
                if not work_file:
                    if low_name.endswith(".mrpack"):
                        ext = ".mrpack"
                    elif low_name.endswith(".jar"):
                        ext = ".jar"
                    elif low_name.endswith((".tar.gz", ".tgz")):
                        ext = ".tar.gz"
                    else:
                        ext = ".zip"
                    work_file = TMP_DIR / f"import-{server_id}{ext}"
                    cleanup_work = True
                    rt.append_line(f"[Sanourah] Downloading from {source_url}...")
                    runtime_mgr.download_file(source_url.strip(), work_file, min_free_after_mb=350)

                is_tar = low_name.endswith((".tar.gz", ".tgz")) or tarfile.is_tarfile(str(work_file))
                if low_name.endswith(".mrpack"):
                    self._install_mrpack_from_file(
                        server_id, rt, sdir, work_file, port, motd, online_mode
                    )
                elif low_name.endswith(".jar"):
                    runtime_mgr.ensure_java(java_major or 21)
                    shutil.copy2(work_file, sdir / "server.jar")
                    (sdir / "eula.txt").write_text("eula=true\n", encoding="utf-8")
                    _update_server_properties_port(sdir, port, motd=motd, online_mode=online_mode)
                    db.update_server_fields(
                        server_id,
                        software="custom",
                        java_major=java_major or 21,
                        launch_mode="jar",
                        launch_target="server.jar",
                        install_state="ready",
                        install_error=None,
                    )
                    runtime_mgr.invalidate_size_cache(sdir)
                    rt.append_line("[Sanourah] Imported server.jar and ready!")
                elif is_tar:
                    rt.append_line("[Sanourah] Extracting .tar.gz/.tgz server archive...")
                    count = _safe_extract_tar(work_file, sdir, flatten_single_root=True)
                    rt.append_line(f"[Sanourah] Extracted {count} files.")
                    self._finalize_imported_server(
                        server_id, rt, sdir, "custom", java_major, port, motd, online_mode,
                        name=name, software_hint=software_hint,
                    )
                else:
                    with zipfile.ZipFile(work_file, "r") as zf:
                        names = zf.namelist()
                        has_manifest = "manifest.json" in names
                        has_server_files = any(
                            n.endswith(("server.jar", "unix_args.txt", "win_args.txt", "startserver.sh", "run.sh", "start.sh", "run.bat", "PalServer-Linux-Shipping", "PalServer.exe", "PalServer.sh", "Level.sav", "PalWorldSettings.ini"))
                            for n in names
                        )
                    if has_manifest and not has_server_files:
                        api_key = db.get_setting("curseforge_api_key", "").strip()
                        if not api_key:
                            raise RuntimeError(
                                "This ZIP is a CurseForge client manifest. Add your CurseForge API key in Settings (or upload the Server Pack ZIP instead)."
                            )
                        self._install_cf_manifest_from_zip(
                            server_id, rt, sdir, work_file, api_key, port, motd, online_mode
                        )
                    else:
                        self._finish_server_pack_zip(
                            server_id, rt, sdir, work_file, "custom", java_major, port, motd, online_mode,
                            name=name, software_hint=software_hint,
                        )
            except Exception as exc:
                db.update_server_install(server_id, "error", str(exc))
                rt.append_line(f"[Sanourah] Import failed: {exc}")
            finally:
                if cleanup_work and work_file and work_file.exists():
                    work_file.unlink(missing_ok=True)

        threading.Thread(target=_worker, daemon=True).start()
        return self.get_server(server_id)

    def import_local_folder(
        self, payload: dict[str, Any], actor: str = "panel"
    ) -> dict[str, Any]:
        """Import an existing Palworld or Minecraft server directory on the host into SERVERS_DIR."""
        raw_src = str(payload.get("source_path", "")).strip()
        if not raw_src:
            raise ValueError("Provide the local folder path to import.")
        src_raw_path = Path(raw_src).expanduser()
        if src_raw_path.is_symlink():
            raise PermissionError("Source folder path cannot be a symlink.")
        src = src_raw_path.resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Directory not found: {raw_src}")

        blocked_prefixes = (
            Path("/bin"), Path("/boot"), Path("/dev"), Path("/etc"),
            Path("/lib"), Path("/lib64"), Path("/proc"), Path("/run"), Path("/sbin"),
            Path("/sys"), Path("/usr"), Path("/var"),
            (Path.home() / ".ssh").resolve(),
            BASE_DIR.resolve(),
            SERVERS_DIR.resolve(),
            BACKUPS_DIR.resolve(),
        )
        if src == Path("/"):
            raise PermissionError("Refusing to import filesystem root.")
        for bp in blocked_prefixes:
            if src == bp or str(src).startswith(str(bp).rstrip("/") + os.sep) or bp in src.parents or src in bp.parents:
                raise PermissionError("Refusing to import a protected system or panel directory.")

        # Validate common fields; default eula_accepted=True when importing Palworld or local folders
        local_payload = {**payload}
        sw_hint = str(local_payload.get("software", "auto")).lower().strip() or "auto"
        local_payload["software"] = sw_hint
        name, port, memory_mb, motd, online_mode = self._validate_common_create(local_payload)
        java_major = 0 if sw_hint == "palworld" else int(local_payload.get("java_major") or 21)
        if java_major != 0 and java_major not in runtime_mgr.SUPPORTED_JAVA_MAJORS:
            java_major = 21

        # Measure regular file bytes before copying (skip symlinks)
        total_bytes = 0
        file_count = 0
        for root_str, dirs, files in os.walk(src, followlinks=False):
            dirs[:] = [d for d in dirs if not (Path(root_str) / d).is_symlink()]
            for fn in files:
                fp = Path(root_str) / fn
                if fp.is_symlink() or not fp.is_file():
                    continue
                total_bytes += fp.stat().st_size
                file_count += 1
                if file_count > 60000:
                    raise RuntimeError("Source folder exceeds 60,000 files limit.")
                if total_bytes > 16 * 1024 * 1024 * 1024:
                    raise RuntimeError("Source folder exceeds 16 GB import limit.")
        need_mb = max(600, int(total_bytes / (1024 * 1024)) + 400)
        runtime_mgr.require_free_disk_mb(need_mb)

        server_id = f"{_slugify(name)}-{secrets.token_hex(3)}"
        sdir = self.server_dir(server_id)
        sdir.mkdir(parents=True, exist_ok=True)
        record = {
            "id": server_id,
            "name": name,
            "software": "palworld" if sw_hint == "palworld" else "custom",
            "mc_version": "latest" if sw_hint == "palworld" else "custom",
            "port": port,
            "memory_mb": memory_mb,
            "java_major": java_major,
            "install_state": "installing",
            "install_error": None,
            "created_at": db.utc_now_iso(),
            "loader_version": "",
            "launch_mode": "binary" if sw_hint == "palworld" else "jar",
            "launch_target": ("PalServer.exe" if IS_WINDOWS else "Pal/Binaries/Linux/PalServer-Linux-Shipping") if sw_hint == "palworld" else "server.jar",
            "jvm_args": "",
            "auto_restart": 0,
        }
        db.insert_server(record)
        db.add_audit_log(actor, "server", f"Imported local folder '{src}' as '{record['name']}' on :{record['port']}")
        rt = self._rt(server_id)
        rt.append_line(f"[Sanourah] Copying {file_count} files ({round(total_bytes / (1024 * 1024), 1)} MB) from '{src}'...")

        def _worker() -> None:
            try:
                for root_str, dirs, files in os.walk(src, followlinks=False):
                    rpath = Path(root_str)
                    dirs[:] = [d for d in dirs if not (rpath / d).is_symlink()]
                    rel_dir = rpath.relative_to(src)
                    dst_dir = sdir / rel_dir
                    dst_dir.mkdir(parents=True, exist_ok=True)
                    for fn in files:
                        sf = rpath / fn
                        if sf.is_symlink() or not sf.is_file():
                            continue
                        df = dst_dir / fn
                        shutil.copy2(str(sf), str(df))
                self._finalize_imported_server(
                    server_id,
                    rt,
                    sdir,
                    "custom",
                    java_major,
                    port,
                    motd,
                    online_mode,
                    name=name,
                    software_hint=sw_hint,
                )
            except Exception as exc:
                db.update_server_install(server_id, "error", str(exc))
                rt.append_line(f"[Sanourah] Folder import failed: {exc}")

        threading.Thread(target=_worker, daemon=True).start()
        return self.get_server(server_id)

    def update_server_config(
        self, server_id: str, payload: dict[str, Any], actor: str = "panel"
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        rt = self._rt(server_id)

        # Allow updating backup schedule & automation settings even while server is online
        startup_keys = {"name", "port", "memory_mb", "java_major", "launch_mode", "launch_target", "jvm_args"}
        changing_startup = any(k in payload for k in startup_keys)
        if changing_startup:
            with rt.lock:
                if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress:
                    raise RuntimeError("Stop the server before changing startup/port/memory configuration.")

        panel_port = int(db.get_setting("panel_port", "8080") or 8080)
        updates: dict[str, Any] = {}
        if "name" in payload:
            name = str(payload["name"]).strip()
            if not name or len(name) > 48:
                raise ValueError("Server name must be 1 to 48 characters.")
            updates["name"] = name

        if "port" in payload:
            port = int(payload["port"])
            if port < 1024 or port > 65535 or port == panel_port:
                raise ValueError(f"Port must be between 1024 and 65535 (and not panel port {panel_port}).")
            for other in db.list_servers():
                if other["id"] != server_id and other["port"] == port:
                    raise ValueError(f"Port {port} is already used by '{other['name']}'.")
            updates["port"] = port
            sdir_cfg = self.server_dir(server_id)
            if srv.get("software") == "velocity":
                _update_velocity_toml_port(sdir_cfg, port)
            elif srv.get("software") == "palworld":
                _ensure_palworld_settings(sdir_cfg, port, server_name=srv["name"], server_id=server_id)
            else:
                _update_server_properties_port(sdir_cfg, port, software=srv.get("software", ""))

        if "memory_mb" in payload:
            mem = int(payload["memory_mb"])
            max_ram = runtime_mgr.get_recommended_max_ram_mb()
            if mem < 512 or mem > max_ram:
                raise ValueError(f"Memory must be between 512 MB and {max_ram} MB.")
            updates["memory_mb"] = mem

        if "java_major" in payload:
            jv = int(payload["java_major"])
            if jv == 0 and srv.get("software") in ("bedrock", "palworld"):
                updates["java_major"] = 0
            else:
                if jv not in runtime_mgr.SUPPORTED_JAVA_MAJORS:
                    raise ValueError("Java version must be 8, 17, 21, or 25.")
                runtime_mgr.ensure_java(jv)
                updates["java_major"] = jv

        if "launch_mode" in payload:
            lm = str(payload["launch_mode"]).strip()
            if lm not in ALLOWED_LAUNCH_MODES:
                raise ValueError("Invalid launch_mode.")
            updates["launch_mode"] = lm

        if "launch_target" in payload:
            lt = str(payload["launch_target"]).strip()
            if not lt:
                raise ValueError("launch_target cannot be empty.")
            updates["launch_target"] = lt

        if "jvm_args" in payload:
            updates["jvm_args"] = str(payload["jvm_args"]).strip()

        if "auto_restart" in payload:
            updates["auto_restart"] = 1 if payload["auto_restart"] else 0

        if "auto_start" in payload:
            updates["auto_start"] = 1 if payload["auto_start"] else 0

        if "backup_enabled" in payload:
            updates["backup_enabled"] = 1 if payload["backup_enabled"] else 0

        if "backup_interval_hours" in payload:
            ih = int(payload["backup_interval_hours"])
            if ih < 1 or ih > 168:
                raise ValueError("Backup interval must be between 1 and 168 hours.")
            updates["backup_interval_hours"] = ih

        if "backup_keep_count" in payload:
            kc = int(payload["backup_keep_count"])
            if kc < 1 or kc > 20:
                raise ValueError("Keep backups count must be between 1 and 20.")
            updates["backup_keep_count"] = kc

        if "backup_nas_mode" in payload:
            nmode = str(payload["backup_nas_mode"] or "default").strip().lower()
            if nmode not in ("default", "always", "local_only"):
                raise ValueError("Invalid backup NAS sync mode.")
            updates["backup_nas_mode"] = nmode

        if "idle_stop_minutes" in payload:
            im = int(payload["idle_stop_minutes"])
            if im < 0 or im > 1440:
                raise ValueError("Idle auto-stop must be 0 to 1440 minutes.")
            updates["idle_stop_minutes"] = im

        if "restart_interval_hours" in payload:
            rh = int(payload["restart_interval_hours"])
            if rh < 0 or rh > 168:
                raise ValueError("Scheduled restart must be 0 to 168 hours.")
            updates["restart_interval_hours"] = rh

        if "cpu_quota_pct" in payload:
            cq = int(payload["cpu_quota_pct"] or 0)
            if cq < 0 or cq > 1600:
                raise ValueError("CPU quota must be 0 (unlimited) to 1600%.")
            updates["cpu_quota_pct"] = cq

        if "mem_limit_mb" in payload:
            ml = int(payload["mem_limit_mb"] or 0)
            if ml < 0 or ml > 262144:
                raise ValueError("Memory cgroup limit must be 0 (unlimited) to 262144 MB.")
            updates["mem_limit_mb"] = ml

        db.update_server_fields(server_id, **updates)
        db.add_audit_log(actor, "server", f"Updated config for '{srv['name']}'")
        return self.get_server(server_id)

    def detect_and_save_launch(self, server_id: str, actor: str = "panel") -> dict[str, Any]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        lmode, ltarget, det_sw, det_jv = detect_launch_config(sdir)
        fields: dict[str, Any] = {"launch_mode": lmode, "launch_target": ltarget}
        if det_sw and srv["software"] in ("custom", "modpack"):
            fields["software"] = det_sw
        if det_jv is not None:
            fields["java_major"] = det_jv
        db.update_server_fields(server_id, **fields)
        db.add_audit_log(actor, "server", f"Auto-detected launch target '{lmode}:{ltarget}' for '{srv['name']}'")
        return self.get_server(server_id)

    def delete_server(self, server_id: str, actor: str = "panel") -> None:
        srv = self._require_server(server_id)
        rt = self._rt(server_id)
        with rt.lock:
            if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress or rt.maintenance_in_progress:
                raise RuntimeError("Stop the server (and wait for maintenance) before deleting it.")
        sdir = self.server_dir(server_id)
        if sdir.exists():
            shutil.rmtree(sdir)
        bdir = BACKUPS_DIR / server_id
        if bdir.exists():
            shutil.rmtree(bdir)
        db.delete_server_record(server_id)
        db.add_audit_log(actor, "server", f"Deleted server '{srv['name']}' ({server_id})")
        runtime_mgr.invalidate_size_cache(sdir)
        runtime_mgr.invalidate_size_cache(bdir)
        with self._guard:
            self._runtimes.pop(server_id, None)

    def _assert_inside_server_dir(self, sdir: Path, rel_target: str) -> Path:
        sdir_resolved = sdir.resolve()
        resolved = (sdir_resolved / rel_target).resolve()
        if resolved != sdir_resolved and not str(resolved).startswith(str(sdir_resolved) + os.sep):
            raise PermissionError(f"Launch target escapes server directory: {rel_target}")
        return resolved

    def start_server(self, server_id: str, actor: str = "panel") -> dict[str, Any]:
        srv = self._require_server(server_id)
        if srv["install_state"] != "ready":
            raise RuntimeError(
                srv.get("install_error") or "Server is still installing or failed setup."
            )
        sdir = self.server_dir(server_id)
        sw_cur = (srv.get("software") or "").lower()
        if sw_cur not in ("bedrock", "velocity", "palworld"):
            eula_path = sdir / "eula.txt"
            if not eula_path.is_file() or "eula=true" not in eula_path.read_text(encoding="utf-8", errors="ignore").lower():
                eula_path.write_text("eula=true\n", encoding="utf-8")

        runtime_mgr.require_free_disk_mb(300)

        port = int(srv["port"])
        if sw_cur in ("bedrock", "palworld"):
            if _is_udp_port_in_use_locally(port):
                raise RuntimeError(
                    f"UDP Port {port} is already in use by another running server or process."
                )
        elif _is_port_listening_locally(port):
            raise RuntimeError(
                f"Port {port} is already in use by another running server or process. "
                "Stop the conflicting process or change this server's port in Settings."
            )

        rt = self._rt(server_id)
        with rt.lock:
            if rt.maintenance_in_progress:
                raise RuntimeError("Server maintenance/reinstall is currently running.")
            if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress:
                raise RuntimeError("Server is already running or starting.")
            rt.starting_in_progress = True
            rt.state = "starting"
            rt.manual_stop = False
            rt.clear_console()

        try:
            # Always re-enforce assigned port before boot so raw file edits cannot bind another port
            if sw_cur == "velocity":
                _update_velocity_toml_port(sdir, port)
            elif sw_cur == "palworld":
                _ensure_palworld_settings(sdir, port, server_name=srv["name"], server_id=server_id)
                if not IS_WINDOWS:
                    sdk_so = runtime_mgr.ensure_steam_sdk64(log_cb=rt.append_line)
                    if sdk_so and sdk_so.is_file():
                        local_sdk = sdir / "linux64" / "steamclient.so"
                        local_sdk.parent.mkdir(parents=True, exist_ok=True)
                        if not local_sdk.is_file():
                            shutil.copy2(str(sdk_so), str(local_sdk))
            else:
                pfile = sdir / "server.properties"
                if pfile.is_file() and not pfile.is_symlink():
                    _update_server_properties_port(sdir, port, software=srv.get("software", ""))

            lmode = srv.get("launch_mode") or "jar"
            ltarget = srv.get("launch_target") or "server.jar"
            mem = int(srv["memory_mb"])
            xms = min(2048, mem)
            extra_args = shlex.split(srv.get("jvm_args") or "")
            env = os.environ.copy()

            if games.is_standalone_game(sw_cur):
                ad = games.get_adapter(sw_cur)
                assert ad is not None
                cmd, extra_env = ad.build_launch(sdir, srv, read_game_cfg(srv))
                if extra_args:
                    cmd.extend(extra_args)
                env.update(extra_env)
                rt.append_line(f"[Sanourah] Starting {ad.name} server on :{port}...")
            elif lmode == "binary":
                bin_file = self._assert_inside_server_dir(sdir, ltarget)
                if not bin_file.is_file():
                    raise RuntimeError(f"Server binary not found: {ltarget}")
                if not IS_WINDOWS:
                    bin_file.chmod(bin_file.stat().st_mode | 0o755)
                if sw_cur == "palworld":
                    if not IS_WINDOWS:
                        ld_parts = [
                            str(sdir / "linux64"),
                            str(runtime_mgr.STEAM_SDK_DIR / "linux64"),
                            str(sdir / "Pal" / "Binaries" / "Linux"),
                            str(sdir),
                        ]
                        if env.get("LD_LIBRARY_PATH"):
                            ld_parts.append(env["LD_LIBRARY_PATH"])
                        env["LD_LIBRARY_PATH"] = os.pathsep.join(ld_parts)
                        rt.append_line(f"[Sanourah] Starting Palworld Dedicated Server on UDP :{port}...")
                        cmd = [
                            str(bin_file),
                            "Pal",
                            f"-port={port}",
                            "-useperfthreads",
                            "-NoAsyncLoadingThread",
                            "-UseMultithreadForDS",
                            *extra_args,
                        ]
                    else:
                        rt.append_line(f"[Sanourah] Starting Palworld Dedicated Server on UDP :{port}...")
                        cmd = [
                            str(bin_file),
                            f"-port={port}",
                            "-useperfthreads",
                            "-NoAsyncLoadingThread",
                            "-UseMultithreadForDS",
                            *extra_args,
                        ]
                else:
                    if not IS_WINDOWS:
                        old_ld = env.get("LD_LIBRARY_PATH", "")
                        env["LD_LIBRARY_PATH"] = f"{sdir}{os.pathsep}{old_ld}" if old_ld else str(sdir)
                    rt.append_line(f"[Sanourah] Starting native server binary ({ltarget})...")
                    cmd = [str(bin_file), *extra_args]
            else:
                # Ensure Java OUTSIDE rt.lock so dashboard telemetry never freezes during a JRE download!
                rt.append_line(f"[Sanourah] Checking Java {srv['java_major']} runtime...")
                java_bin = runtime_mgr.ensure_java(int(srv["java_major"]))

                has_custom_gc = any(a.startswith("-XX:+Use") and a.endswith("GC") for a in extra_args)
                gc_flags = (
                    []
                    if has_custom_gc
                    else [
                        "-XX:+UseG1GC",
                        "-XX:+ParallelRefProcEnabled",
                        "-XX:MaxGCPauseMillis=200",
                        "-XX:+UnlockExperimentalVMOptions",
                        "-XX:+DisableExplicitGC",
                    ]
                )

                env["PATH"] = f"{java_bin.parent}{os.pathsep}{env.get('PATH', '')}"
                env["JAVA_HOME"] = str(java_bin.parent.parent)
                env["ATM_SKIP_PAUSE"] = "true"
                env["SKIP_PAUSE"] = "true"

                if lmode == "args_file":
                    target_file = self._assert_inside_server_dir(sdir, ltarget)
                    if not target_file.is_file():
                        raise RuntimeError(f"Launch args file not found: {ltarget}")
                    _sync_user_jvm_args(sdir, xms, mem, srv.get("jvm_args") or "")
                    cmd = [
                        str(java_bin),
                        f"-Xms{xms}M",
                        f"-Xmx{mem}M",
                        *gc_flags,
                        *extra_args,
                        f"@{ltarget}",
                        "nogui",
                    ]
                elif lmode == "script":
                    script_file = self._assert_inside_server_dir(sdir, ltarget)
                    if not script_file.is_file():
                        raise RuntimeError(f"Launch script not found: {ltarget}")
                    _sync_user_jvm_args(sdir, xms, mem, srv.get("jvm_args") or "")
                    if IS_WINDOWS and ltarget.lower().endswith((".bat", ".cmd")):
                        if re.search(r'[&|<>^%!"\r\n]', ltarget):
                            raise ValueError("Windows script target contains disallowed shell metacharacters.")
                        cmd = ["cmd", "/c", str(script_file)]
                    else:
                        try:
                            raw_sh = script_file.read_bytes().replace(b"\r\n", b"\n")
                            script_file.write_bytes(raw_sh)
                        except Exception:
                            pass
                        if not IS_WINDOWS:
                            script_file.chmod(script_file.stat().st_mode | 0o111)
                        cmd = ["/bin/bash", "--", ltarget]
                elif lmode == "custom":
                    rendered = (
                        ltarget.replace("{java}", shlex.quote(str(java_bin)))
                        .replace("{memory}", str(mem))
                        .replace("{port}", str(srv["port"]))
                    )
                    cmd = shlex.split(rendered)
                else:
                    jar_file = self._assert_inside_server_dir(sdir, ltarget)
                    if not jar_file.is_file():
                        raise RuntimeError(f"Server JAR not found: {ltarget}")
                    cmd = [
                        str(java_bin),
                        f"-Xms{xms}M",
                        f"-Xmx{mem}M",
                        *gc_flags,
                        *extra_args,
                        "-jar",
                        ltarget,
                    ]
                    if srv.get("software") != "velocity":
                        cmd.append("nogui")

            cpu_q = int(srv.get("cpu_quota_pct") or 0)
            mem_lim = int(srv.get("mem_limit_mb") or 0)
            if (cpu_q > 0 or mem_lim > 0) and runtime_mgr.has_systemd_user_cgroups():
                cg_cmd = ["systemd-run", "--user", "--scope", "--quiet"]
                if cpu_q > 0:
                    cg_cmd.extend(["-p", f"CPUQuota={cpu_q}%"])
                if mem_lim > 0:
                    cg_cmd.extend(["-p", f"MemoryMax={mem_lim}M"])
                cg_cmd.append("--")
                cmd = cg_cmd + cmd

            popen_kw: dict[str, Any] = {}
            if not IS_WINDOWS:
                popen_kw["start_new_session"] = True
            else:
                popen_kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

            with rt.lock:
                if rt.manual_stop:
                    rt.state = "offline"
                    rt.starting_in_progress = False
                    return self.get_server(server_id)
                rt.append_line(
                    f"[Sanourah] Starting {srv['name']} ({srv['software']} {srv['mc_version']}) "
                    f"via {lmode} ({ltarget}) on port {srv['port']}..."
                )
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(sdir),
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    **popen_kw,
                )
                rt.proc = proc
                rt.state = "starting"
                rt.started_at = time.time()
                rt.starting_in_progress = False
        except Exception:
            with rt.lock:
                rt.state = "offline"
                rt.starting_in_progress = False
            raise

        threading.Thread(target=self._read_stdout, args=(server_id, proc), daemon=True).start()
        db.update_server_fields(server_id, last_restart_at=db.utc_now_iso())
        db.add_audit_log(actor, "server", f"Started server '{srv['name']}' (:{srv['port']}, {srv['memory_mb']} MB)")
        return self.get_server(server_id)

    def _read_stdout(self, server_id: str, proc: subprocess.Popen[str]) -> None:
        rt = self._rt(server_id)
        join_re = re.compile(
            r"(?::\s+(\.?[A-Za-z0-9_]{1,32})(?:\[.*?\])?\s+joined the game"
            r"|Player connected:\s*([^,\r\n]+)"
            r"|\[connected player\]\s+(\.?[A-Za-z0-9_]{1,32})\s+\([^)]*\)\s+has connected)"
        )
        leave_re = re.compile(
            r"(?::\s+(\.?[A-Za-z0-9_]{1,32})\s+left the game"
            r"|Player disconnected:\s*([^,\r\n]+)"
            r"|\[connected player\]\s+(\.?[A-Za-z0-9_]{1,32})\s+\([^)]*\)\s+has disconnected)"
        )
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.rstrip("\r\n")
                rt.append_line(line)
                if "Done (" in line or "Server started." in line or "Listening on /" in line:
                    became_online = False
                    with rt.lock:
                        if rt.proc is proc and rt.state == "starting":
                            rt.state = "online"
                            became_online = True
                    if became_online:
                        db.add_audit_log("system", "server", f"Server '{server_id}' finished booting (online)")
                        srv_meta = db.get_server(server_id)
                        if srv_meta:
                            webhooks.dispatch_event(
                                "start",
                                server_id,
                                srv_meta["name"],
                                f"Server is now **online** ({srv_meta['software']} {srv_meta['mc_version']}).",
                                {"Port": str(srv_meta["port"]), "RAM": f"{srv_meta['memory_mb']} MB"},
                            )
                jm = join_re.search(line)
                if jm:
                    pname = next(g for g in jm.groups() if g).strip()
                    with rt.lock:
                        rt.online_players.add(pname)
                        pcount = len(rt.online_players)
                    db.add_audit_log("player", "player", f"{pname} joined '{server_id}'")
                    srv_meta = db.get_server(server_id)
                    if srv_meta:
                        webhooks.dispatch_event(
                            "player_join",
                            server_id,
                            srv_meta["name"],
                            f"**{pname}** joined the server.",
                            {"Online Players": str(pcount)},
                        )
                lm = leave_re.search(line)
                if lm:
                    pname = next(g for g in lm.groups() if g).strip()
                    with rt.lock:
                        rt.online_players.discard(pname)
                        pcount = len(rt.online_players)
                    db.add_audit_log("player", "player", f"{pname} left '{server_id}'")
                    srv_meta = db.get_server(server_id)
                    if srv_meta:
                        webhooks.dispatch_event(
                            "player_leave",
                            server_id,
                            srv_meta["name"],
                            f"**{pname}** left the server.",
                            {"Online Players": str(pcount)},
                        )
        except Exception as exc:
            rt.append_line(f"[Sanourah] Console reader error: {exc}")
        finally:
            rc = proc.wait()
            runtime_mgr.forget_process_cpu(proc.pid)
            should_restart = False
            with rt.lock:
                if rt.proc is proc:
                    rt.proc = None
                    rt.state = "offline"
                    rt.started_at = None
                    rt.online_players.clear()
                    rt._slp_cache = (0.0, None)
                    manual = rt.manual_stop
                else:
                    manual = True
            rt.append_line(f"[Sanourah] Server process exited (code {rc}).")
            srv = db.get_server(server_id)
            if rc != 0 and not manual:
                db.add_audit_log("system", "crash", f"Server '{server_id}' exited unexpectedly (code {rc})")
                if srv:
                    webhooks.dispatch_event(
                        "crash",
                        server_id,
                        srv["name"],
                        f"Server crashed unexpectedly with exit code `{rc}`. Check **AI Helper** or **Console** for diagnostics.",
                        {"Exit Code": str(rc), "Auto-Restart": "Enabled" if srv.get("auto_restart") else "Disabled"},
                    )
            elif srv:
                webhooks.dispatch_event(
                    "stop",
                    server_id,
                    srv["name"],
                    f"Server stopped cleanly (exit code `{rc}`).",
                )

            if rc != 0 and not manual:
                if srv and srv.get("auto_restart"):
                    now = time.time()
                    with rt.lock:
                        rt.crash_timestamps = [t for t in rt.crash_timestamps if now - t < 300]
                        if len(rt.crash_timestamps) < 3:
                            rt.crash_timestamps.append(now)
                            should_restart = True
                        else:
                            rt.append_line("[Sanourah] Auto-restart paused: 3 crashes within 5 minutes.")

            if should_restart:
                rt.append_line("[Sanourah] Crash detected — auto-restarting in 5 seconds...")
                time.sleep(5)
                if not rt.manual_stop:
                    try:
                        self.start_server(server_id, actor="auto-restart")
                    except Exception as exc:
                        rt.append_line(f"[Sanourah] Auto-restart failed: {exc}")

    def _resolve_palworld_userid(
        self, rest_port: int, admin_pw: str, target: str
    ) -> str:
        t = target.strip()
        if t.lower().startswith(("steam_", "epic_", "xbox_", "psn_", "mac_")):
            return t
        try:
            pdata = mc_api.palworld_rest_request(rest_port, admin_pw, "players", method="GET", timeout=2.0)
            for p in (pdata.get("players") or []) if isinstance(pdata, dict) else []:
                if not isinstance(p, dict):
                    continue
                if t.lower() in (
                    str(p.get("name") or "").strip().lower(),
                    str(p.get("accountName") or "").strip().lower(),
                    str(p.get("playerId") or "").strip().lower(),
                    str(p.get("userId") or "").strip().lower(),
                ):
                    return str(p.get("userId") or t)
        except Exception:
            pass
        return t

    def _run_palworld_command(
        self, server_id: str, rt: ServerRuntime, cmd: str
    ) -> None:
        sdir = self.server_dir(server_id)
        rest_port, admin_pw = _get_palworld_rest_credentials(sdir)
        parts = cmd.strip().split()
        verb = parts[0].lower() if parts else ""
        arg_str = cmd.strip()[len(parts[0]):].strip() if len(parts) > 1 else ""

        if verb in ("help", "?"):
            rt.append_line(
                "[Palworld REST Commands] info | players | metrics | settings | save | "
                "broadcast <msg> | kick <user> [reason] | ban <user> [reason] | "
                "unban <userId> | shutdown [sec] [msg] | doexit"
            )
            return

        if not rest_port or not admin_pw:
            raise RuntimeError(
                "Palworld REST API is disabled or AdminPassword is missing in PalWorldSettings.ini."
            )

        if verb == "info":
            res = mc_api.palworld_rest_request(rest_port, admin_pw, "info", method="GET")
            rt.append_line(
                f"[Palworld] Name: {res.get('servername', '')} | Version: {res.get('version', '')} | "
                f"Desc: {res.get('description', '')}"
            )
            return
        if verb in ("settings", "config"):
            res = mc_api.palworld_rest_request(rest_port, admin_pw, "settings", method="GET")
            if not isinstance(res, dict):
                rt.append_line("[Palworld] Settings unavailable.")
                return
            pairs = [
                f"{k}={'***' if k.lower() in ('adminpassword', 'serverpassword') and v else v}"
                for k, v in res.items()
            ]
            for i in range(0, len(pairs), 6):
                prefix = "[Palworld Settings] " if i == 0 else "  "
                rt.append_line(prefix + ", ".join(pairs[i : i + 6]))
            return
        if verb in ("players", "list"):
            res = mc_api.palworld_rest_request(rest_port, admin_pw, "players", method="GET")
            plist = (res.get("players") or []) if isinstance(res, dict) else []
            if not plist:
                rt.append_line("[Palworld] No players currently online.")
            else:
                summary = ", ".join(
                    f"{p.get('name', '?')} (Lv.{p.get('level', '?')}, {p.get('userId', '')})"
                    for p in plist
                    if isinstance(p, dict)
                )
                rt.append_line(f"[Palworld] Online ({len(plist)}): {summary}")
            return
        if verb in ("metrics", "fps", "tps", "status"):
            res = mc_api.palworld_rest_request(rest_port, admin_pw, "metrics", method="GET")
            rt.append_line(
                f"[Palworld] Players: {res.get('currentplayernum', 0)}/{res.get('maxplayernum', 32)} | "
                f"FPS: {res.get('serverfps', '?')} | Uptime: {res.get('uptime', 0)}s | Days: {res.get('days', 0)}"
            )
            return
        if verb in ("save", "save-all"):
            mc_api.palworld_rest_request(rest_port, admin_pw, "save", method="POST", timeout=5.0)
            rt.append_line("[Palworld] World state saved.")
            return
        if verb in ("broadcast", "say", "announce"):
            if not arg_str:
                raise ValueError("Usage: broadcast <message>")
            mc_api.palworld_rest_request(
                rest_port, admin_pw, "announce", method="POST", payload={"message": arg_str}
            )
            rt.append_line(f"[Palworld Broadcast] {arg_str}")
            return
        if verb in ("kick", "ban"):
            sub = arg_str.split(None, 1)
            if not sub:
                raise ValueError(f"Usage: {verb} <playerName_or_userId> [reason]")
            uid = self._resolve_palworld_userid(rest_port, admin_pw, sub[0])
            msg = sub[1].strip() if len(sub) > 1 else f"Admin {verb}"
            mc_api.palworld_rest_request(
                rest_port, admin_pw, verb, method="POST", payload={"userid": uid, "message": msg}
            )
            rt.append_line(f"[Palworld] Executed {verb} on '{uid}'.")
            return
        if verb in ("unban", "pardon"):
            if not arg_str:
                raise ValueError("Usage: unban <userId>")
            mc_api.palworld_rest_request(
                rest_port, admin_pw, "unban", method="POST", payload={"userid": arg_str.split()[0]}
            )
            rt.append_line(f"[Palworld] Unbanned '{arg_str.split()[0]}'.")
            return
        if verb in ("shutdown", "stop"):
            sub = arg_str.split(None, 1)
            wait_s = int(sub[0]) if sub and sub[0].isdigit() else 1
            msg = sub[1].strip() if len(sub) > 1 else (arg_str if sub and not sub[0].isdigit() else "Server shutting down")
            mc_api.palworld_rest_request(
                rest_port,
                admin_pw,
                "shutdown",
                method="POST",
                payload={"waittime": max(1, wait_s), "message": msg},
                timeout=3.0,
            )
            rt.append_line(f"[Palworld] Shutdown scheduled in {max(1, wait_s)}s ({msg}).")
            return
        if verb == "doexit":
            mc_api.palworld_rest_request(rest_port, admin_pw, "stop", method="POST", timeout=3.0)
            rt.append_line("[Palworld] Immediate stop (/v1/api/stop) sent.")
            return

        rt.append_line(
            "[Sanourah] Palworld uses HTTP REST commands (not stdin). Try: "
            "info, players, metrics, settings, save, broadcast <msg>, kick <user>, ban <user>, unban <userId>, shutdown [sec] [msg], doexit, help"
        )

    def send_command(self, server_id: str, command: str) -> None:
        srv = self._require_server(server_id)
        if "\n" in command or "\r" in command:
            raise ValueError("Console command must be a single line (newlines are not allowed).")
        cmd = command.strip()
        if not cmd:
            return
        rt = self._rt(server_id)
        sw = (srv.get("software") or "").lower()
        with rt.lock:
            proc = rt.proc
            if proc is None or proc.poll() is not None:
                raise RuntimeError("Server is not running.")
            rt.append_line(f"> {cmd}")
            if sw != "palworld" and not games.is_standalone_game(sw):
                if proc.stdin is None:
                    raise RuntimeError("Server stdin is not available.")
                proc.stdin.write(cmd + "\n")
                proc.stdin.flush()
                return
        if sw == "palworld":
            self._run_palworld_command(server_id, rt, cmd)
            return
        ad = games.get_adapter(sw)
        mode = ad.send_command(self.server_dir(server_id), srv, rt, cmd) if ad else "stdin"
        if mode == "stdin":
            with rt.lock:
                if proc.stdin is None:
                    raise RuntimeError("Server stdin is not available.")
                proc.stdin.write(cmd + "\n")
                proc.stdin.flush()

    def stop_server(
        self, server_id: str, wait_timeout: float = 0.0, actor: str = "panel"
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        rt = self._rt(server_id)
        sw = (srv.get("software") or "").lower()
        with rt.lock:
            rt.manual_stop = True
            proc = rt.proc
            if proc is None or proc.poll() is not None:
                rt.state = "offline"
                rt.proc = None
                rt.started_at = None
                return self.get_server(server_id)
            rt.state = "stopping"
            if sw == "palworld":
                rt.append_line("[Sanourah] Saving world & requesting Palworld REST shutdown...")
            elif games.is_standalone_game(sw):
                ad = games.get_adapter(sw)
                stop_cmd = ad.stop_command(self.server_dir(server_id), srv) if ad else "stop"
                rt.append_line(f"[Sanourah] Sending graceful '{stop_cmd}' command...")
                try:
                    mode = ad.send_command(self.server_dir(server_id), srv, rt, stop_cmd) if ad else "stdin"
                    if mode == "stdin" and proc.stdin:
                        proc.stdin.write(stop_cmd + "\n")
                        proc.stdin.flush()
                except Exception:
                    pass
            else:
                stop_cmd = "shutdown" if sw == "velocity" else "stop"
                rt.append_line(f"[Sanourah] Sending graceful '{stop_cmd}' command...")
                try:
                    if proc.stdin:
                        proc.stdin.write(stop_cmd + "\n")
                        proc.stdin.flush()
                except Exception:
                    _terminate_process_tree(proc, force=False)

        def _stopper() -> None:
            if sw == "palworld":
                try:
                    rest_port, admin_pw = _get_palworld_rest_credentials(self.server_dir(server_id))
                    if rest_port and admin_pw:
                        try:
                            mc_api.palworld_rest_request(rest_port, admin_pw, "save", method="POST", timeout=2.0)
                        except Exception:
                            pass
                        mc_api.palworld_rest_request(
                            rest_port,
                            admin_pw,
                            "shutdown",
                            method="POST",
                            payload={"waittime": 1, "message": "Server shutting down"},
                            timeout=2.5,
                        )
                    else:
                        _terminate_process_tree(proc, force=False)
                except Exception:
                    _terminate_process_tree(proc, force=False)
            try:
                proc.wait(timeout=25)
            except subprocess.TimeoutExpired:
                rt.append_line("[Sanourah] Graceful stop timed out; sending SIGTERM to process tree...")
                _terminate_process_tree(proc, force=False)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    rt.append_line("[Sanourah] Force-killing unresponsive process tree...")
                    _terminate_process_tree(proc, force=True)

        t = threading.Thread(target=_stopper, daemon=True)
        t.start()
        if wait_timeout > 0:
            t.join(timeout=wait_timeout)
        db.add_audit_log(actor, "server", f"Stopped server '{srv['name']}'")
        return self.get_server(server_id)

    def kill_server(self, server_id: str, actor: str = "panel") -> dict[str, Any]:
        srv = self._require_server(server_id)
        rt = self._rt(server_id)
        with rt.lock:
            rt.manual_stop = True
            proc = rt.proc
            if proc is not None and proc.poll() is None:
                rt.append_line("[Sanourah] Sending force-kill (SIGKILL) to process tree...")
                _terminate_process_tree(proc, force=True)
        db.add_audit_log(actor, "server", f"Force-killed server '{srv['name']}'")
        return self.get_server(server_id)

    def restart_server(self, server_id: str, actor: str = "panel") -> dict[str, Any]:
        self._require_server(server_id)

        def _restarter() -> None:
            rt = self._rt(server_id)
            with rt.lock:
                running = rt.proc is not None and rt.proc.poll() is None
            if running:
                self.stop_server(server_id, wait_timeout=33, actor=actor)
                time.sleep(0.5)
            with rt.lock:
                still_running = rt.proc is not None and rt.proc.poll() is None
            if still_running:
                rt.append_line("[Sanourah] Restart aborted: previous process did not exit in time.")
                return
            try:
                self.start_server(server_id, actor=actor)
            except Exception as exc:
                rt.append_line(f"[Sanourah] Restart failed: {exc}")

        threading.Thread(target=_restarter, daemon=True).start()
        return self.get_server(server_id)

    def stop_all(self) -> None:
        self._stop_scheduler.set()
        with self._guard:
            ids = list(self._runtimes.keys())
        threads: list[threading.Thread] = []
        for sid in ids:
            t = threading.Thread(
                target=lambda target_id=sid: self.stop_server(target_id, wait_timeout=25, actor="system"),
                daemon=True,
            )
            t.start()
            threads.append(t)
        deadline = time.monotonic() + 26.0
        for t in threads:
            rem = max(0.1, deadline - time.monotonic())
            t.join(timeout=rem)

    def bulk_action(self, action: str, actor: str = "panel") -> dict[str, Any]:
        """Start all stopped ready servers or stop all running servers."""
        act = action.strip().lower()
        affected: list[str] = []
        errors: list[str] = []
        for srv in db.list_servers():
            sid = srv["id"]
            rt = self._rt(sid)
            with rt.lock:
                running = (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress
            if act == "start_all" and not running and srv.get("install_state") == "ready":
                try:
                    self.start_server(sid, actor=actor)
                    affected.append(srv["name"])
                except Exception as exc:
                    errors.append(f"{srv['name']}: {exc}")
            elif act == "stop_all" and running:
                try:
                    self.stop_server(sid, actor=actor)
                    affected.append(srv["name"])
                except Exception as exc:
                    errors.append(f"{srv['name']}: {exc}")
        if act not in ("start_all", "stop_all"):
            raise ValueError("Bulk action must be 'start_all' or 'stop_all'.")
        return {"action": act, "affected": affected, "errors": errors}

    def share_log_mclogs(self, server_id: str, crash_filename: str = "") -> dict[str, Any]:
        """Upload active server log (or a crash report) to mclo.gs and return the shareable link."""
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id).resolve()
        if crash_filename.strip():
            raw_rel = crash_filename.strip().replace("\\", "/").lstrip("/")
            if (srv.get("software") or "").lower() == "palworld":
                cdir = sdir / "Pal" / "Saved" / "Crashes"
                if not cdir.is_dir() or cdir.is_symlink():
                    raise FileNotFoundError(f"Crash report '{raw_rel}' not found.")
                if raw_rel.startswith("Pal/Saved/Crashes/"):
                    raw_rel = raw_rel[len("Pal/Saved/Crashes/"):]
                cdir_res = cdir.resolve()
                cpath = (cdir / raw_rel).resolve()
                if (
                    cdir_res not in cpath.parents
                    or not cpath.is_file()
                    or (cdir / raw_rel).is_symlink()
                ):
                    raise FileNotFoundError(f"Crash report '{crash_filename}' not found.")
            else:
                safe = os.path.basename(raw_rel)
                cdir = sdir / "crash-reports"
                if not cdir.is_dir() or cdir.is_symlink():
                    raise FileNotFoundError(f"Crash report '{safe}' not found.")
                cpath = cdir / safe
                if (
                    not cpath.is_file()
                    or cpath.is_symlink()
                    or cpath.resolve().parent != cdir.resolve()
                ):
                    raise FileNotFoundError(f"Crash report '{safe}' not found.")
            with open(cpath, "r", encoding="utf-8", errors="replace") as fh:
                content = fh.read(8 * 1024 * 1024)
        else:
            raw_bytes, _ = self.get_latest_log_bytes(server_id)
            content = raw_bytes.decode("utf-8", errors="replace")
        return mc_api.upload_to_mclogs(content)

    def _logs_dir_for_server(self, srv: dict[str, Any]) -> tuple[Path, str, str]:
        sdir = self.server_dir(srv["id"])
        sw = (srv.get("software") or "").lower()
        if sw == "palworld":
            return sdir / "Pal" / "Saved" / "Logs", "Pal.log", "Pal/Saved/Logs"
        return sdir / "logs", "latest.log", "logs"

    def _resolve_primary_log_file(self, srv: dict[str, Any]) -> tuple[Path | None, str]:
        logs_dir, primary_name, rel_base = self._logs_dir_for_server(srv)
        if not logs_dir.is_dir() or logs_dir.is_symlink():
            return None, f"{rel_base}/{primary_name}"
        candidate = logs_dir / primary_name
        if candidate.is_file() and not candidate.is_symlink():
            return candidate, f"{rel_base}/{primary_name}"
        if (srv.get("software") or "").lower() == "palworld":
            alt = logs_dir / "PalServer.log"
            if alt.is_file() and not alt.is_symlink():
                return alt, f"{rel_base}/PalServer.log"
            logs = [
                p
                for p in logs_dir.iterdir()
                if not p.is_symlink() and p.is_file() and p.name.endswith(".log")
            ]
            if logs:
                logs.sort(key=lambda p: -p.stat().st_mtime)
                return logs[0], f"{rel_base}/{logs[0].name}"
        return None, f"{rel_base}/{primary_name}"

    def _preload_latest_log_if_empty(self, server_id: str, rt: ServerRuntime) -> None:
        """If in-memory console is empty (e.g. after panel restart), preload tail of the active log."""
        with rt.lock:
            if rt.console:
                return
        try:
            srv = self._require_server(server_id)
        except Exception:
            return
        latest, rel_display = self._resolve_primary_log_file(srv)
        if latest is None:
            return
        with rt.lock:
            if rt.console:
                return
            try:
                sz = latest.stat().st_size
                with open(latest, "rb") as fh:
                    if sz > 512 * 1024:
                        fh.seek(-512 * 1024, os.SEEK_END)
                    raw_lines = fh.read(512 * 1024).decode("utf-8", errors="replace").splitlines()
                tail = raw_lines[-160:]
                if tail:
                    rt._seq += 1
                    rt.console.append((rt._seq, f"[Sanourah] Showing tail of {rel_display} from last session:"))
                    for ln in tail:
                        rt._seq += 1
                        rt.console.append((rt._seq, ln))
            except Exception:
                pass

    def get_console_snapshot(self, server_id: str) -> list[str]:
        self._require_server(server_id)
        rt = self._rt(server_id)
        self._preload_latest_log_if_empty(server_id, rt)
        with rt.lock:
            return [line for _, line in rt.console]

    def clear_console(self, server_id: str) -> None:
        self._require_server(server_id)
        rt = self._rt(server_id)
        rt.clear_console()

    def get_latest_log_bytes(self, server_id: str) -> tuple[bytes, str]:
        srv = self._require_server(server_id)
        latest, _ = self._resolve_primary_log_file(srv)
        if latest is not None:
            sz = latest.stat().st_size
            with open(latest, "rb") as fh:
                if sz > 8 * 1024 * 1024:
                    fh.seek(-8 * 1024 * 1024, os.SEEK_END)
                return fh.read(8 * 1024 * 1024), f"{_slugify(srv['name'])}-{latest.name}"
        lines = self.get_console_snapshot(server_id)
        return ("\n".join(lines) + "\n").encode("utf-8"), f"{_slugify(srv['name'])}-console.log"

    def subscribe_console(
        self, server_id: str, since_seq: int = 0
    ) -> tuple[list[tuple[int, str]], queue.Queue[tuple[int, str]]]:
        self._require_server(server_id)
        rt = self._rt(server_id)
        self._preload_latest_log_if_empty(server_id, rt)
        q: queue.Queue[tuple[int, str]] = queue.Queue(maxsize=300)
        with rt.lock:
            history = [(seq, ln) for seq, ln in rt.console if seq > since_seq]
            rt.subscribers.append(q)
        return history, q

    def unsubscribe_console(self, server_id: str, q: queue.Queue[tuple[int, str]]) -> None:
        rt = self._rt(server_id)
        with rt.lock:
            if q in rt.subscribers:
                rt.subscribers.remove(q)

    # ---- Properties ----

    def read_properties(self, server_id: str) -> dict[str, Any]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        sw = (srv.get("software") or "").lower()
        if games.is_standalone_game(sw):
            ad = games.get_adapter(sw)
            if ad:
                cfg_res = ad.read_config(sdir, srv)
                return {
                    "raw": json.dumps(cfg_res.get("values") or {}, indent=2),
                    "properties": cfg_res.get("values") or {},
                    "fields": cfg_res.get("fields") or [],
                    "file": cfg_res.get("file") or "",
                    "software": sw,
                    "format": cfg_res.get("format") or "json",
                }
        if sw == "palworld":
            ini_path = _palworld_ini_path(sdir)
            if ini_path.is_symlink():
                raise PermissionError("PalWorldSettings.ini cannot be a symlink.")
            if not ini_path.is_file():
                _ensure_palworld_settings(sdir, int(srv["port"]), server_name=srv["name"], server_id=server_id)
            raw = ini_path.read_text(encoding="utf-8", errors="replace") if ini_path.is_file() else ""
            defaults_map, _ = _parse_palworld_settings("")
            parsed, _ = _parse_palworld_settings(raw)
            merged_props = {**defaults_map, **parsed}
            return {
                "raw": raw,
                "properties": merged_props,
                "file": "PalWorldSettings.ini",
                "software": "palworld",
            }
        pfile = sdir / "server.properties"
        if pfile.is_symlink():
            raise PermissionError("server.properties cannot be a symlink.")
        raw = pfile.read_text(encoding="utf-8", errors="replace") if pfile.is_file() else ""
        parsed: dict[str, str] = {}
        for line in raw.splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            parsed[k.strip()] = v.strip()
        return {"raw": raw, "properties": parsed, "file": "server.properties", "software": srv.get("software", "")}

    def write_properties(
        self, server_id: str, payload: dict[str, Any], actor: str = "panel", is_admin: bool = True
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        sw = (srv.get("software") or "").lower()
        if games.is_standalone_game(sw):
            ad = games.get_adapter(sw)
            if ad:
                updates = payload.get("properties") if isinstance(payload.get("properties"), dict) else payload
                ad.write_config(sdir, srv, dict(updates))
                db.add_audit_log(actor, "server", f"Updated {ad.name} configuration for '{srv['name']}'")
                return self.read_properties(server_id)
        if sw == "palworld":
            ini_path = _palworld_ini_path(sdir)
            if ini_path.is_symlink():
                raise PermissionError("PalWorldSettings.ini cannot be a symlink.")
            ini_path.parent.mkdir(parents=True, exist_ok=True)
            if "raw" in payload and isinstance(payload["raw"], str):
                if not is_admin:
                    raise PermissionError("Only administrators can edit raw PalWorldSettings.ini (use structured editor).")
                ini_path.write_text(payload["raw"], encoding="utf-8")
                _ensure_palworld_settings(sdir, int(srv["port"]), server_name=srv["name"], server_id=server_id)
                db.add_audit_log(actor, "server", f"Edited raw PalWorldSettings.ini for '{srv['name']}'")
                return self.read_properties(server_id)
            updates = payload.get("properties")
            if not isinstance(updates, dict):
                raise ValueError("Provide either 'raw' text or 'properties' dictionary.")
            cur_raw = ini_path.read_text(encoding="utf-8", errors="replace") if ini_path.is_file() else ""
            if "OptionSettings=(" not in cur_raw:
                _ensure_palworld_settings(sdir, int(srv["port"]), server_name=srv["name"], server_id=server_id)
                cur_raw = ini_path.read_text(encoding="utf-8", errors="replace")
            merged, quoted = _parse_palworld_settings(cur_raw)
            for raw_k, raw_v in updates.items():
                k = str(raw_k).strip()
                if not re.fullmatch(r"[A-Za-z0-9_]{1,80}", k):
                    continue
                if not is_admin and k in ("RESTAPIPort", "RESTAPIEnabled"):
                    continue
                merged[k] = re.sub(r"[\r\n]+", " ", str(raw_v if raw_v is not None else "")).strip()
            merged["PublicPort"] = str(int(srv["port"]))
            ini_path.write_text(_serialize_palworld_settings(merged, quoted), encoding="utf-8")
            db.add_audit_log(actor, "server", f"Updated PalWorldSettings.ini for '{srv['name']}'")
            return self.read_properties(server_id)

        pfile = sdir / "server.properties"
        if pfile.is_symlink():
            raise PermissionError("server.properties cannot be a symlink.")
        if "raw" in payload and isinstance(payload["raw"], str):
            pfile.write_text(payload["raw"], encoding="utf-8")
            _update_server_properties_port(sdir, int(srv["port"]), software=srv.get("software", ""))
            db.add_audit_log(actor, "server", f"Edited raw server.properties for '{srv['name']}'")
            return self.read_properties(server_id)

        updates = payload.get("properties")
        if not isinstance(updates, dict):
            raise ValueError("Provide either 'raw' text or 'properties' dictionary.")

        existing_lines = (
            pfile.read_text(encoding="utf-8", errors="replace").splitlines()
            if pfile.is_file()
            else ["#Minecraft server properties"]
        )
        clean_updates: dict[str, str] = {}
        for raw_k, raw_v in updates.items():
            k = str(raw_k).strip()
            if not k or any(ch in k for ch in ("\r", "\n", "=", "#", " ", "\t")):
                continue
            v = re.sub(r"[\r\n]+", " ", str(raw_v)).strip()
            clean_updates[k] = v
        # Always enforce the assigned server port so restricted users cannot hijack another server's port
        clean_updates["server-port"] = str(srv["port"])

        out_lines: list[str] = []
        seen: set[str] = set()
        for line in existing_lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                key, _ = stripped.split("=", 1)
                key = key.strip()
                if key in clean_updates:
                    out_lines.append(f"{key}={clean_updates[key]}")
                    seen.add(key)
                    continue
            out_lines.append(line)

        for key, val in clean_updates.items():
            if key not in seen:
                out_lines.append(f"{key}={val}")

        pfile.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
        db.add_audit_log(actor, "server", f"Updated server.properties for '{srv['name']}'")
        return self.read_properties(server_id)

    # ---- Players ----

    def read_players(self, server_id: str) -> dict[str, Any]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        if (srv.get("software") or "").lower() == "palworld":
            rt = self._rt(server_id)
            online_detail: list[dict[str, Any]] = []
            with rt.lock:
                is_online = rt.proc is not None and rt.proc.poll() is None and rt.state == "online"
            if is_online:
                slp = self._get_slp_cached(rt, int(srv["port"]), "palworld", sdir=sdir)
                if slp and isinstance(slp.get("players_detail"), list):
                    online_detail = slp["players_detail"]
            return {
                "ops": [],
                "whitelist": [],
                "banned": _read_palworld_banlist(sdir),
                "banned_ips": [],
                "online_detail": online_detail,
                "software": "palworld",
            }
        return {
            "ops": _read_json_list(sdir / "ops.json"),
            "whitelist": _read_json_list(sdir / "whitelist.json"),
            "banned": _read_json_list(sdir / "banned-players.json"),
            "banned_ips": _read_json_list(sdir / "banned-ips.json"),
        }

    def player_action(
        self,
        server_id: str,
        action: str,
        player: str,
        reason: str = "",
        actor: str = "panel",
    ) -> str:
        srv = self._require_server(server_id)
        name = player.strip()
        clean_reason = re.sub(r"[\r\n]+", " ", reason.strip())[:160]
        if (srv.get("software") or "").lower() == "palworld":
            if not name or len(name) > 64 or any(ch in name for ch in ("\r", "\n", "\x00")):
                raise ValueError("Palworld player name or userId must be 1–64 valid characters.")
            pal_map = {
                "kick": f"kick {name} {clean_reason}".strip(),
                "ban": f"ban {name} {clean_reason}".strip(),
                "pardon": f"unban {name}",
            }
            cmd = pal_map.get(action)
            if not cmd:
                raise ValueError("Palworld supports kick, ban, and pardon (unban) player actions.")
            self.send_command(server_id, cmd)
            db.add_audit_log(actor, "player", f"Ran Palworld '{cmd}' on '{server_id}'")
            return cmd

        if not re.fullmatch(r"\.?[A-Za-z0-9_]{1,32}", name):
            raise ValueError("Player name must be 1–32 letters, numbers, or underscores (optional leading '.').")
        cmd_map = {
            "op": f"op {name}",
            "deop": f"deop {name}",
            "whitelist_add": f"whitelist add {name}",
            "whitelist_remove": f"whitelist remove {name}",
            "kick": f"kick {name} {clean_reason}".strip(),
            "ban": f"ban {name} {clean_reason}".strip(),
            "pardon": f"pardon {name}",
            "gamemode_survival": f"gamemode survival {name}",
            "gamemode_creative": f"gamemode creative {name}",
            "gamemode_spectator": f"gamemode spectator {name}",
        }
        cmd = cmd_map.get(action)
        if not cmd:
            raise ValueError(f"Unsupported player action: {action}")
        self.send_command(server_id, cmd)
        db.add_audit_log(actor, "player", f"Ran '{cmd}' on '{server_id}'")
        return cmd

    # ---- Mods & Plugins (Modrinth + CurseForge + Upload) ----

    def list_addons(self, server_id: str) -> dict[str, Any]:
        srv = self._require_server(server_id)
        ok, _ = self._supports_addons(srv)
        if not ok:
            return {"supported": False, "kind": None, "items": []}
        sdir = self.server_dir(server_id)
        adir, kind = self._addons_dir(srv)
        if kind == "palworld_mods":
            paks_root = sdir / "Pal" / "Content" / "Paks"
            items: list[dict[str, Any]] = []
            for sub_name in ("~mods", "LogicMods"):
                sub_dir = paks_root / sub_name
                if not sub_dir.is_dir() or sub_dir.is_symlink():
                    continue
                for entry in sorted(sub_dir.iterdir(), key=lambda p: p.name.lower()):
                    if entry.is_symlink() or not entry.is_file():
                        continue
                    low = entry.name.lower()
                    if low.endswith(_PALWORLD_MOD_EXTS):
                        enabled = True
                    elif low.endswith(tuple(ext + ".disabled" for ext in _PALWORLD_MOD_EXTS)):
                        enabled = False
                    else:
                        continue
                    rel = f"LogicMods/{entry.name}" if sub_name == "LogicMods" else entry.name
                    items.append(
                        {
                            "filename": rel,
                            "folder": sub_name,
                            "enabled": enabled,
                            "size_kb": round(entry.stat().st_size / 1024.0, 1),
                        }
                    )
            return {"supported": True, "kind": kind, "items": items}

        adir.mkdir(parents=True, exist_ok=True)
        ad = games.get_adapter(srv["software"])
        allowed_exts = ad.mod_extensions() if (ad and games.is_standalone_game(srv["software"])) else (".jar",)
        items = []
        for entry in sorted(adir.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_symlink() or not entry.is_file():
                continue
            low_n = entry.name.lower()
            if any(low_n.endswith(ext) for ext in allowed_exts):
                enabled = True
            elif any(low_n.endswith(f"{ext}.disabled") for ext in allowed_exts):
                enabled = False
            else:
                continue
            items.append(
                {
                    "filename": entry.name,
                    "enabled": enabled,
                    "size_kb": round(entry.stat().st_size / 1024.0, 1),
                }
            )
        return {"supported": True, "kind": kind, "items": items}

    def install_modrinth_addon(
        self,
        server_id: str,
        project_id: str,
        version_id: str = "",
        project_type: str = "",
        install_deps: bool = True,
        actor: str = "panel",
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        runtime_mgr.require_free_disk_mb(300)
        ptype = project_type.strip().lower()
        sw = (
            srv["software"]
            if srv["software"] in ("fabric", "neoforge", "forge", "paper", "purpur", "velocity")
            else "neoforge"
        )
        url, filename, _, req_deps = mc_api.get_modrinth_download_with_deps(
            project_id, sw, srv["mc_version"], version_id=version_id, project_type=ptype
        )
        safe_name = os.path.basename(filename)
        sdir = self.server_dir(server_id)

        if ptype == "datapack":
            props = self.read_properties(server_id).get("properties", {})
            world_name = os.path.basename(props.get("level-name", "world") or "world")
            if world_name in ("", ".", ".."):
                world_name = "world"
            dest_dir = sdir / world_name / "datapacks"
        elif ptype == "resourcepack":
            dest_dir = sdir / "resourcepacks"
        elif ptype == "shader":
            dest_dir = sdir / "shaderpacks"
        else:
            dest_dir, _ = self._addons_dir(srv)
            if not safe_name.endswith(".jar"):
                raise ValueError("Mod/plugin file must be a .jar")

        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / safe_name
        runtime_mgr.download_file(url, dest, min_free_after_mb=250)

        installed_deps: list[str] = []
        if install_deps and req_deps and ptype not in ("datapack", "resourcepack", "shader"):
            existing_names = {p.name.lower() for p in dest_dir.iterdir() if p.is_file()}
            for dep_pid in req_deps[:6]:
                if dep_pid == project_id:
                    continue
                try:
                    d_url, d_fn, _, _ = mc_api.get_modrinth_download_with_deps(
                        dep_pid, sw, srv["mc_version"], project_type=ptype
                    )
                    d_safe = os.path.basename(d_fn)
                    if d_safe.endswith(".jar") and d_safe.lower() not in existing_names:
                        runtime_mgr.download_file(d_url, dest_dir / d_safe, min_free_after_mb=250)
                        existing_names.add(d_safe.lower())
                        installed_deps.append(d_safe)
                except Exception:
                    pass

        runtime_mgr.invalidate_size_cache(sdir)
        dep_note = f" (+{len(installed_deps)} deps)" if installed_deps else ""
        db.add_audit_log(actor, "mods", f"Installed Modrinth addon '{safe_name}'{dep_note} to '{srv['name']}'")
        return {
            "filename": safe_name,
            "path": dest.relative_to(sdir).as_posix(),
            "size_kb": round(dest.stat().st_size / 1024.0, 1),
            "installed_deps": installed_deps,
        }

    def check_modrinth_addon_updates(self, server_id: str) -> dict[str, Any]:
        """Compute SHA-1 hashes of installed .jar addons and batch-check Modrinth for newer releases."""
        srv = self._require_server(server_id)
        adir, kind = self._addons_dir(srv)
        if not adir.is_dir():
            return {"kind": kind, "checked": 0, "updates": []}
        hash_to_file: dict[str, str] = {}
        for entry in sorted(adir.iterdir()):
            if entry.is_symlink() or not entry.is_file() or not entry.name.endswith(".jar"):
                continue
            h = hashlib.sha1()
            with open(entry, "rb") as fh:
                while True:
                    chunk = fh.read(256 * 1024)
                    if not chunk:
                        break
                    h.update(chunk)
            hash_to_file[h.hexdigest().lower()] = entry.name

        if not hash_to_file:
            return {"kind": kind, "checked": 0, "updates": []}

        raw_updates = mc_api.check_modrinth_hash_updates(
            list(hash_to_file.keys()), srv["software"], srv["mc_version"]
        )
        updates = []
        for old_hash, info in raw_updates.items():
            old_fn = hash_to_file.get(old_hash)
            if not old_fn:
                continue
            updates.append(
                {
                    "old_filename": old_fn,
                    "new_filename": info["filename"],
                    "new_version": info["version_number"],
                    "project_id": info["project_id"],
                    "version_id": info["version_id"],
                    "size_kb": round(info.get("size", 0) / 1024.0, 1),
                }
            )
        return {"kind": kind, "checked": len(hash_to_file), "updates": updates}

    def apply_modrinth_addon_update(
        self, server_id: str, old_filename: str, project_id: str, version_id: str, actor: str = "panel"
    ) -> dict[str, Any]:
        """Install updated Modrinth version and remove the superseded .jar file."""
        res = self.install_modrinth_addon(
            server_id, project_id, version_id=version_id, install_deps=True, actor=actor
        )
        old_safe = os.path.basename(old_filename.strip())
        if old_safe and old_safe != res["filename"]:
            try:
                self.delete_addon(server_id, old_safe, actor=actor)
            except Exception:
                pass
        return res

    def get_addon_path(self, server_id: str, filename: str) -> Path:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        adir, kind = self._addons_dir(srv)
        if kind == "palworld_mods":
            _, target, rel_name = _resolve_palworld_mod_path(sdir, filename)
            if not target.is_file():
                raise FileNotFoundError(f"Mod '{rel_name}' not found.")
            return target
        if adir.is_symlink():
            raise PermissionError("Addons directory cannot be a symlink.")
        safe = os.path.basename(filename)
        if not (safe.endswith(".jar") or safe.endswith(".jar.disabled")):
            raise ValueError("Invalid addon filename.")
        target = adir / safe
        if target.is_symlink() or target.resolve().parent != adir.resolve():
            raise PermissionError("Addon path escapes addons directory.")
        if not target.is_file():
            raise FileNotFoundError(f"Addon '{safe}' not found.")
        return target

    def build_addons_zip(self, server_id: str) -> tuple[Path, str]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        adir, kind = self._addons_dir(srv)
        if kind == "palworld_mods":
            paks_root = sdir / "Pal" / "Content" / "Paks"
            files: list[tuple[Path, str]] = []
            for sub_name in ("~mods", "LogicMods"):
                sub = paks_root / sub_name
                if sub.is_dir() and not sub.is_symlink():
                    for p in sorted(sub.iterdir()):
                        if p.is_file() and not p.is_symlink() and p.name.lower().endswith(_PALWORLD_MOD_EXTS):
                            arc = f"LogicMods/{p.name}" if sub_name == "LogicMods" else p.name
                            files.append((p, arc))
            if not files:
                raise ValueError("No enabled Palworld mod files (.pak/.utoc/.ucas) found.")
            runtime_mgr.require_free_disk_mb(350)
            TMP_DIR.mkdir(parents=True, exist_ok=True)
            tmp_zip = TMP_DIR / f"addons-{server_id}-{secrets.token_hex(4)}.zip"
            try:
                with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_STORED) as zf:
                    for p, arc in files:
                        zf.write(p, arcname=arc)
            except Exception:
                tmp_zip.unlink(missing_ok=True)
                raise
            return tmp_zip, f"{_slugify(srv['name'])}-palworld-mods.zip"

        if not adir.is_dir() or adir.is_symlink():
            raise ValueError(f"No {kind} folder exists for this server.")
        jars = sorted(p for p in adir.iterdir() if p.is_file() and not p.is_symlink() and p.name.endswith(".jar"))
        if not jars:
            raise ValueError(f"No enabled .jar files found in {kind}/.")
        runtime_mgr.require_free_disk_mb(350)
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        tmp_zip = TMP_DIR / f"addons-{server_id}-{secrets.token_hex(4)}.zip"
        try:
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_STORED) as zf:
                for jar in jars:
                    zf.write(jar, arcname=jar.name)
        except Exception:
            tmp_zip.unlink(missing_ok=True)
            raise
        dl_name = f"{_slugify(srv['name'])}-{kind}.zip"
        return tmp_zip, dl_name

    def install_curseforge_addon(
        self,
        server_id: str,
        mod_id: int,
        file_id: int | None = None,
        class_id: int = 0,
        actor: str = "panel",
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        if class_id == 6945:
            props = self.read_properties(server_id).get("properties", {})
            world_name = os.path.basename(props.get("level-name", "world") or "world")
            if world_name in ("", ".", ".."):
                world_name = "world"
            adir = sdir / world_name / "datapacks"
        elif class_id == 12:
            adir = sdir / "resourcepacks"
        elif class_id == 6552:
            adir = sdir / "shaderpacks"
        elif class_id == 5:
            adir = sdir / "plugins"
        else:
            adir, _ = self._addons_dir(srv)
        adir.mkdir(parents=True, exist_ok=True)
        api_key = db.get_setting("curseforge_api_key", "").strip()
        if not api_key:
            raise ValueError("Configure your CurseForge API key in Settings first.")
        runtime_mgr.require_free_disk_mb(300)

        sw = srv["software"] if (class_id in (0, 6) and srv["software"] in ("fabric", "neoforge", "forge")) else ""
        mc_v = srv["mc_version"] if (class_id in (0, 5, 6) and srv["mc_version"] != "custom") else ""
        if file_id:
            finfo = mc_api.get_curseforge_file_info(api_key, mod_id, file_id)
        else:
            files = mc_api.get_curseforge_files(
                api_key, mod_id, mc_version=mc_v, loader=sw, limit=10
            )
            if not files and (sw or mc_v):
                files = mc_api.get_curseforge_files(api_key, mod_id, mc_version="", loader=sw, limit=10)
            if not files:
                raise ValueError("No compatible CurseForge files found for this server.")
            finfo = files[0]

        dl_url = finfo.get("downloadUrl")
        if not dl_url:
            finfo = mc_api.get_curseforge_file_info(api_key, mod_id, int(finfo["id"]))
            dl_url = finfo.get("downloadUrl")
        if not dl_url:
            raise RuntimeError("The author disabled third-party API downloads for this CurseForge file.")

        safe_name = os.path.basename(finfo.get("fileName") or f"cf-{mod_id}.jar")
        if class_id not in (12, 6552, 6945) and not safe_name.lower().endswith(".jar"):
            raise ValueError("CurseForge mod/plugin file must end with .jar.")
        dest = adir / safe_name
        runtime_mgr.download_file(dl_url, dest, min_free_after_mb=250)
        runtime_mgr.invalidate_size_cache(sdir)
        db.add_audit_log(actor, "mods", f"Installed CurseForge addon '{safe_name}' to '{srv['name']}'")
        return {
            "filename": safe_name,
            "path": dest.relative_to(sdir).as_posix(),
            "size_kb": round(dest.stat().st_size / 1024.0, 1),
        }

    def toggle_addon(self, server_id: str, filename: str, actor: str = "panel") -> dict[str, Any]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        adir, kind = self._addons_dir(srv)
        if kind == "palworld_mods":
            base_dir, target, rel_name = _resolve_palworld_mod_path(sdir, filename)
            if not target.is_file():
                raise FileNotFoundError(f"Mod '{rel_name}' not found.")
            low = target.name.lower()
            if low.endswith(".disabled"):
                new_path = base_dir / target.name[: -len(".disabled")]
                enabled = True
            else:
                new_path = base_dir / (target.name + ".disabled")
                enabled = False
            os.replace(target, new_path)
            # Also toggle matching IOStore .utoc/.ucas companions for .pak files
            active_name = new_path.name if enabled else target.name
            if active_name.lower().endswith(".pak"):
                stem = active_name[:-4]
                for ext in (".utoc", ".ucas"):
                    cand = base_dir / (f"{stem}{ext}.disabled" if enabled else f"{stem}{ext}")
                    dst = base_dir / (f"{stem}{ext}" if enabled else f"{stem}{ext}.disabled")
                    if cand.is_file() and not cand.is_symlink() and not dst.exists():
                        try:
                            os.replace(cand, dst)
                        except OSError:
                            pass
            rel_out = f"LogicMods/{new_path.name}" if rel_name.startswith("LogicMods/") else new_path.name
            db.add_audit_log(actor, "mods", f"{'Enabled' if enabled else 'Disabled'} Palworld mod '{rel_out}' on '{srv['name']}'")
            return {"filename": rel_out, "enabled": enabled}

        if adir.is_symlink():
            raise PermissionError("Addons directory cannot be a symlink.")
        safe = os.path.basename(filename)
        target = adir / safe
        if target.is_symlink() or target.resolve().parent != adir.resolve():
            raise PermissionError("Addon path escapes addons directory.")
        if not target.is_file():
            raise FileNotFoundError(f"Addon '{safe}' not found.")
        if safe.endswith(".jar"):
            new_path = adir / (safe + ".disabled")
        elif safe.endswith(".jar.disabled"):
            new_path = adir / safe[: -len(".disabled")]
        else:
            raise ValueError("Only .jar or .jar.disabled files can be toggled.")
        os.replace(target, new_path)
        enabled = new_path.name.endswith(".jar")
        db.add_audit_log(actor, "mods", f"{'Enabled' if enabled else 'Disabled'} '{new_path.name}' on '{srv['name']}'")
        return {"filename": new_path.name, "enabled": enabled}

    def delete_addon(self, server_id: str, filename: str, actor: str = "panel") -> None:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        adir, kind = self._addons_dir(srv)
        if kind == "palworld_mods":
            _, target, rel_name = _resolve_palworld_mod_path(sdir, filename)
            if not target.is_file():
                raise FileNotFoundError(f"Mod '{rel_name}' not found.")
            target.unlink()
            runtime_mgr.invalidate_size_cache(sdir)
            db.add_audit_log(actor, "mods", f"Deleted Palworld mod '{rel_name}' from '{srv['name']}'")
            return

        if adir.is_symlink():
            raise PermissionError("Addons directory cannot be a symlink.")
        safe = os.path.basename(filename)
        if not (safe.endswith(".jar") or safe.endswith(".jar.disabled")):
            raise ValueError("Invalid addon filename.")
        target = adir / safe
        if target.is_symlink() or target.resolve().parent != adir.resolve():
            raise PermissionError("Addon path escapes addons directory.")
        if not target.is_file():
            raise FileNotFoundError(f"Addon '{safe}' not found.")
        target.unlink()
        runtime_mgr.invalidate_size_cache(sdir)
        db.add_audit_log(actor, "mods", f"Deleted addon '{safe}' from '{srv['name']}'")

    def save_uploaded_addon(
        self,
        server_id: str,
        filename: str,
        tmp_file: Path,
        actor: str = "panel",
        target_subdir: str = "",
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        adir, kind = self._addons_dir(srv)
        if kind == "palworld_mods":
            paks_root = sdir / "Pal" / "Content" / "Paks"
            if paks_root.is_symlink():
                raise PermissionError("Palworld Paks directory cannot be a symlink.")
            safe = os.path.basename(filename.strip())
            low = safe.lower()
            default_sub = "LogicMods" if target_subdir == "LogicMods" else "~mods"

            if low.endswith(".zip"):
                TMP_DIR.mkdir(parents=True, exist_ok=True)
                stage = TMP_DIR / f"palmod-{secrets.token_hex(4)}"
                installed: list[str] = []
                total_kb = 0.0
                try:
                    _safe_extract_zip(tmp_file, stage, flatten_single_root=False)
                    for p in sorted(stage.rglob("*")):
                        if p.is_symlink() or not p.is_file():
                            continue
                        if not p.name.lower().endswith(_PALWORLD_MOD_EXTS):
                            continue
                        rel_parts = [part.lower() for part in p.relative_to(stage).parts]
                        use_logic = "logicmods" in rel_parts or default_sub == "LogicMods"
                        dest_dir = paks_root / ("LogicMods" if use_logic else "~mods")
                        if dest_dir.is_symlink():
                            raise PermissionError("Mod directory cannot be a symlink.")
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dest = dest_dir / os.path.basename(p.name)
                        shutil.move(str(p), str(dest))
                        rel_out = f"LogicMods/{dest.name}" if use_logic else dest.name
                        installed.append(rel_out)
                        total_kb += dest.stat().st_size / 1024.0
                    if not installed:
                        raise ValueError("Uploaded ZIP contained no Palworld .pak, .utoc, or .ucas mod files.")
                finally:
                    shutil.rmtree(stage, ignore_errors=True)
                    tmp_file.unlink(missing_ok=True)
                runtime_mgr.invalidate_size_cache(sdir)
                db.add_audit_log(actor, "mods", f"Installed Palworld mods ({', '.join(installed[:5])}) to '{srv['name']}'")
                return {
                    "filename": installed[0],
                    "installed": installed,
                    "size_kb": round(total_kb, 1),
                }

            if not low.endswith(_PALWORLD_MOD_EXTS):
                raise ValueError("Palworld mods must be .pak, .utoc, .ucas, or .zip archives.")
            dest_dir = paks_root / default_sub
            if dest_dir.is_symlink():
                raise PermissionError("Mod directory cannot be a symlink.")
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / safe
            shutil.move(str(tmp_file), str(dest))
            rel_out = f"LogicMods/{safe}" if default_sub == "LogicMods" else safe
            runtime_mgr.invalidate_size_cache(sdir)
            db.add_audit_log(actor, "mods", f"Uploaded Palworld mod '{rel_out}' to '{srv['name']}'")
            return {"filename": rel_out, "installed": [rel_out], "size_kb": round(dest.stat().st_size / 1024.0, 1)}

        adir.mkdir(parents=True, exist_ok=True)
        safe = os.path.basename(filename.strip())
        ad = games.get_adapter(srv["software"])
        allowed_exts = ad.mod_extensions() if (ad and games.is_standalone_game(srv["software"])) else (".jar",)
        if not any(safe.lower().endswith(ext) for ext in allowed_exts):
            raise ValueError(f"Uploaded mod/plugin must end with {' or '.join(allowed_exts)}")
        dest = adir / safe
        shutil.move(str(tmp_file), str(dest))
        runtime_mgr.invalidate_size_cache(sdir)
        db.add_audit_log(actor, "mods", f"Uploaded addon '{safe}' to '{srv['name']}'")
        return {"filename": safe, "size_kb": round(dest.stat().st_size / 1024.0, 1)}

    def install_palworld_mod_url(
        self, server_id: str, url: str, target_subdir: str = "", actor: str = "panel"
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        if (srv.get("software") or "").lower() != "palworld":
            raise ValueError("Direct Palworld mod URL install is only available for Palworld servers.")
        clean_url = runtime_mgr.validate_http_url(url)
        runtime_mgr.require_free_disk_mb(350)
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        raw_fn = os.path.basename(urllib.parse.urlparse(clean_url).path) or "palworld-mod.zip"
        if not raw_fn.lower().endswith(_PALWORLD_MOD_EXTS + (".zip",)):
            raw_fn = raw_fn + ".zip"
        tmp_path = TMP_DIR / f"palmod-dl-{secrets.token_hex(4)}-{raw_fn}"
        try:
            runtime_mgr.download_file(clean_url, tmp_path, min_free_after_mb=250)
            return self.save_uploaded_addon(server_id, raw_fn, tmp_path, actor=actor, target_subdir=target_subdir)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    # ---- Safe Live Backups ----

    def _backup_dir(self, server_id: str) -> Path:
        self._require_server(server_id)
        bdir = BACKUPS_DIR / server_id
        bdir.mkdir(parents=True, exist_ok=True)
        return bdir

    def list_backups(self, server_id: str) -> list[dict[str, Any]]:
        bdir = self._backup_dir(server_id)
        items = []
        for entry in sorted(bdir.glob("*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True):
            st = entry.stat()
            items.append(
                {
                    "filename": entry.name,
                    "size_mb": round(st.st_size / (1024 * 1024), 2),
                    "mtime": int(st.st_mtime),
                }
            )
        return items

    def create_backup(
        self,
        server_id: str,
        actor: str = "panel",
        prefix: str = "backup",
        sync_cloud: bool = True,
        keep_override: int | None = None,
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        rt = self._rt(server_id)
        if not rt.backup_lock.acquire(blocking=False):
            raise RuntimeError("A backup is already running for this server.")

        sdir = self.server_dir(server_id)
        bdir = self._backup_dir(server_id)
        paused_mode = ""
        try:
            runtime_mgr.require_free_disk_mb(600)

            with rt.lock:
                is_online = rt.proc is not None and rt.proc.poll() is None and rt.state == "online"

            sw = (srv.get("software") or "").lower()
            if is_online and sw == "palworld":
                try:
                    rt.append_line("[Sanourah] Saving Palworld world before compact save backup...")
                    self.send_command(server_id, "save")
                    time.sleep(2.0)
                except Exception:
                    pass
            elif is_online and sw == "bedrock":
                try:
                    rt.append_line("[Sanourah] Holding Bedrock world writes for live backup...")
                    self.send_command(server_id, "save hold")
                    paused_mode = "bedrock"
                    time.sleep(1.5)
                except Exception:
                    paused_mode = ""
            elif is_online and sw != "velocity":
                try:
                    rt.append_line("[Sanourah] Flushing chunks for safe live backup...")
                    self.send_command(server_id, "save-off")
                    self.send_command(server_id, "save-all")
                    paused_mode = "java"
                    time.sleep(1.5)
                except Exception:
                    paused_mode = ""

            safe_pref = re.sub(r"[^a-z0-9-]+", "-", (prefix or "backup").lower()).strip("-") or "backup"
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            fname = f"{safe_pref}-{stamp}.tar.gz"
            dest = bdir / fname
            tmp_dest = bdir / f".{fname}.part"

            def _filter(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
                if ti.issym() or ti.islnk() or ti.isdev() or ti.isfifo():
                    return None
                parts = ti.name.replace("\\", "/").split("/")
                if any(p in ("logs", "Logs", "Crashes", "crash-reports", ".cache", "session.lock") for p in parts):
                    return None
                ti.mode &= 0o777
                return ti

            try:
                with tarfile.open(tmp_dest, "w:gz", compresslevel=3) as tf:
                    if sw == "palworld":
                        saved_dir = sdir / "Pal" / "Saved"
                        if saved_dir.is_dir() and not saved_dir.is_symlink():
                            tf.add(saved_dir, arcname="Pal/Saved", filter=_filter)
                    else:
                        for item in sdir.iterdir():
                            if item.is_symlink() or item.name in ("logs", "crash-reports", ".cache", "session.lock"):
                                continue
                            tf.add(item, arcname=item.name, filter=_filter)
                os.replace(tmp_dest, dest)
            except Exception:
                tmp_dest.unlink(missing_ok=True)
                raise

            if safe_pref == "backup":
                db.update_server_fields(server_id, last_backup_at=db.utc_now_iso())

            keep = max(1, int(keep_override if keep_override is not None else (srv.get("backup_keep_count") or 3)))
            normal_bkps = sorted(
                bdir.glob("backup-*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True
            )
            for old in normal_bkps[keep:]:
                old.unlink(missing_ok=True)
            safety_bkps = sorted(
                [p for p in bdir.glob("pre-*.tar.gz")],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for old in safety_bkps[5:]:
                old.unlink(missing_ok=True)

            size_mb = round(dest.stat().st_size / (1024 * 1024), 2)
            db.add_audit_log(actor, "backup", f"Created backup '{fname}' for '{srv['name']}'")
            if safe_pref == "backup":
                webhooks.dispatch_event(
                    "backup",
                    server_id,
                    srv["name"],
                    f"Backup `{fname}` completed successfully.",
                    {"Size": f"{size_mb} MB", "Triggered By": actor},
                )
            if sync_cloud and self.should_sync_backup_to_nas(srv):
                cloud_backup.upload_backup_async(server_id, dest, actor=actor)
            runtime_mgr.invalidate_size_cache(bdir)
            return {
                "filename": fname,
                "size_mb": size_mb,
                "mtime": int(dest.stat().st_mtime),
            }
        finally:
            if paused_mode == "bedrock":
                try:
                    self.send_command(server_id, "save resume")
                    rt.append_line("[Sanourah] Live backup complete; Bedrock world writes resumed.")
                except Exception:
                    pass
            elif paused_mode == "java":
                try:
                    self.send_command(server_id, "save-on")
                    rt.append_line("[Sanourah] Live backup complete; world auto-save resumed.")
                except Exception:
                    pass
            rt.backup_lock.release()

    def get_backup_path(self, server_id: str, filename: str) -> Path:
        bdir = self._backup_dir(server_id)
        safe = os.path.basename(filename)
        if not safe.endswith(".tar.gz"):
            raise ValueError("Invalid backup filename.")
        target = bdir / safe
        if not target.is_file() or target.is_symlink():
            raise FileNotFoundError("Backup not found.")
        return target

    def save_uploaded_backup(
        self, server_id: str, filename: str, tmp_file: Path, actor: str = "panel"
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        bdir = self._backup_dir(server_id)
        safe = os.path.basename((filename or "").strip())
        if not safe.endswith(".tar.gz") or safe in (".tar.gz",):
            raise ValueError("Uploaded backup must be a valid .tar.gz archive.")
        with tarfile.open(tmp_file, "r:gz") as tf:
            members = tf.getmembers()
            if len(members) > MAX_ZIP_EXTRACT_FILES:
                raise RuntimeError("Backup contains too many archive entries.")
            total_uncompressed = 0
            for m in members:
                if m.issym() or m.islnk() or m.isdev() or m.isfifo() or m.ischr() or m.isblk():
                    raise RuntimeError("Backup contains disallowed symlink or special file.")
                if hasattr(m, "issparse") and m.issparse():
                    raise RuntimeError("Backup contains disallowed sparse archive entry.")
                total_uncompressed += max(0, int(m.size))
                if total_uncompressed > MAX_ZIP_EXTRACT_BYTES:
                    raise RuntimeError("Backup uncompressed size exceeds safe limit (4 GB).")
                if m.name.startswith("/") or ".." in m.name.replace("\\", "/").split("/"):
                    raise RuntimeError(f"Unsafe backup path: {m.name}")
        dest = bdir / safe
        if dest.exists():
            stem = safe[:-7]
            dest = bdir / f"{stem}-{secrets.token_hex(2)}.tar.gz"
        shutil.move(str(tmp_file), str(dest))
        size_mb = round(dest.stat().st_size / (1024 * 1024), 2)
        db.add_audit_log(actor, "backup", f"Uploaded external backup '{dest.name}' for '{srv['name']}'")
        runtime_mgr.invalidate_size_cache(bdir)
        return {"filename": dest.name, "size_mb": size_mb, "mtime": int(dest.stat().st_mtime)}

    def restore_backup(
        self,
        server_id: str,
        filename: str,
        actor: str = "panel",
        create_snapshot: bool = True,
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        rt = self._rt(server_id)
        if not rt.backup_lock.acquire(blocking=False):
            raise RuntimeError("A backup or restore operation is already running for this server.")
        try:
            with rt.lock:
                if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress or rt.maintenance_in_progress:
                    raise RuntimeError("Stop the server before restoring a backup.")
                rt.maintenance_in_progress = True
            bpath = self.get_backup_path(server_id, filename)
            sdir = self.server_dir(server_id).resolve()

            pre_snap = ""
            if create_snapshot and sdir.is_dir() and any(sdir.iterdir()):
                # Release backup_lock briefly so create_backup can acquire it safely while maintenance_in_progress guards start_server
                rt.backup_lock.release()
                try:
                    snap_info = self.create_backup(server_id, actor=actor, prefix="pre-restore", sync_cloud=False)
                    pre_snap = snap_info["filename"]
                finally:
                    rt.backup_lock.acquire()

            with tarfile.open(bpath, "r:gz") as tf:
                members = tf.getmembers()
                if len(members) > MAX_ZIP_EXTRACT_FILES:
                    raise RuntimeError(f"Backup archive exceeds maximum entry limit ({MAX_ZIP_EXTRACT_FILES}).")
                total_uncompressed = 0
                for member in members:
                    if member.issym() or member.islnk():
                        raise RuntimeError("Unsafe symlink in backup archive.")
                    if member.isdev() or member.isfifo() or member.ischr() or member.isblk():
                        raise RuntimeError("Unsafe device/FIFO entry in backup archive.")
                    if hasattr(member, "issparse") and member.issparse():
                        raise RuntimeError("Unsafe sparse file entry in backup archive.")
                    total_uncompressed += max(0, int(member.size))
                    if total_uncompressed > MAX_ZIP_EXTRACT_BYTES:
                        raise RuntimeError("Backup archive exceeds maximum uncompressed size limit (10 GB).")
                    target = (sdir / member.name).resolve()
                    if target != sdir and not str(target).startswith(str(sdir) + os.sep):
                        raise RuntimeError(f"Unsafe backup path: {member.name}")
                    member.mode &= 0o777
                try:
                    tf.extractall(sdir, filter="data")
                except TypeError:
                    tf.extractall(sdir)
            runtime_mgr.invalidate_size_cache(sdir)
            db.add_audit_log(
                actor,
                "backup",
                f"Restored backup '{filename}' for '{srv['name']}'"
                + (f" (pre-restore snapshot: {pre_snap})" if pre_snap else ""),
            )
            return {"restored": filename, "pre_restore_snapshot": pre_snap}
        finally:
            with rt.lock:
                rt.maintenance_in_progress = False
            rt.backup_lock.release()

    def delete_backup(self, server_id: str, filename: str, actor: str = "panel") -> None:
        srv = self._require_server(server_id)
        bpath = self.get_backup_path(server_id, filename)
        bpath.unlink()
        runtime_mgr.invalidate_size_cache(bpath.parent)
        db.add_audit_log(actor, "backup", f"Deleted backup '{filename}' from '{srv['name']}'")

    # ---- Scoped File Manager ----

    def _safe_path(self, server_id: str, rel_path: str) -> Path:
        self._require_server(server_id)
        sdir = self.server_dir(server_id).resolve()
        clean_rel = (rel_path or "").replace("\\", "/").lstrip("/").strip()
        target = (sdir / clean_rel).resolve() if clean_rel else sdir
        if target != sdir and not str(target).startswith(str(sdir) + os.sep):
            raise PermissionError("Path escapes server directory.")
        return target

    def _safe_lexical_child(self, server_id: str, rel_path: str) -> Path:
        """Resolve parent directory safely while keeping the final path component lexical (never following leaf symlinks)."""
        self._require_server(server_id)
        sdir = self.server_dir(server_id).resolve()
        clean_rel = (rel_path or "").replace("\\", "/").strip("/")
        if not clean_rel:
            return sdir
        if "/" in clean_rel:
            parent_rel, name = clean_rel.rsplit("/", 1)
        else:
            parent_rel, name = "", clean_rel
        if not name or name in (".", "..") or "\x00" in name:
            raise ValueError("Invalid filename.")
        parent = self._safe_path(server_id, parent_rel)
        cand = parent / name
        if cand.parent.resolve() != sdir and not str(cand.parent.resolve()).startswith(str(sdir) + os.sep):
            raise PermissionError("Path escapes server directory.")
        return cand

    def list_files(self, server_id: str, rel_path: str = "") -> dict[str, Any]:
        target = self._safe_path(server_id, rel_path)
        if not target.is_dir():
            raise FileNotFoundError("Directory not found.")
        sdir = self.server_dir(server_id).resolve()
        entries = []
        raw_items = list(target.iterdir())
        raw_items.sort(key=lambda p: (not p.is_dir(), p.name.lower()))
        for entry in raw_items:
            try:
                if entry.is_symlink():
                    # Skip broken symlinks or symlinks pointing outside the server directory
                    resolved = entry.resolve(strict=True)
                    if resolved != sdir and not str(resolved).startswith(str(sdir) + os.sep):
                        continue
                st = entry.stat()
                rel = entry.resolve().relative_to(sdir).as_posix()
                entries.append(
                    {
                        "name": entry.name,
                        "path": rel,
                        "is_dir": entry.is_dir(),
                        "size": st.st_size if entry.is_file() else 0,
                        "mtime": int(st.st_mtime),
                    }
                )
            except (OSError, ValueError):
                continue
        cur_rel = "" if target == sdir else target.relative_to(sdir).as_posix()
        return {"path": cur_rel, "entries": entries}

    def list_crash_reports(self, server_id: str) -> list[dict[str, Any]]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        if (srv.get("software") or "").lower() == "palworld":
            cdir = sdir / "Pal" / "Saved" / "Crashes"
            if not cdir.is_dir() or cdir.is_symlink():
                return []
            items: list[tuple[int, dict[str, Any]]] = []
            for entry in cdir.iterdir():
                if entry.is_symlink():
                    continue
                if entry.is_file() and entry.suffix.lower() in (".txt", ".log", ".xml"):
                    st = entry.stat()
                    items.append((
                        int(st.st_mtime),
                        {
                            "name": entry.name,
                            "path": f"Pal/Saved/Crashes/{entry.name}",
                            "size": st.st_size,
                            "mtime": int(st.st_mtime),
                        },
                    ))
                elif entry.is_dir():
                    chosen = None
                    for cand_name in ("CrashContext.runtime-xml", "Pal.log", "Diagnostics.txt"):
                        cand = entry / cand_name
                        if cand.is_file() and not cand.is_symlink():
                            chosen = cand
                            break
                    if chosen is None:
                        for p in sorted(entry.iterdir()):
                            if not p.is_symlink() and p.is_file() and p.suffix.lower() in (".txt", ".log", ".xml"):
                                chosen = p
                                break
                    if chosen is not None:
                        st = chosen.stat()
                        items.append((
                            int(st.st_mtime),
                            {
                                "name": f"{entry.name}/{chosen.name}",
                                "path": f"Pal/Saved/Crashes/{entry.name}/{chosen.name}",
                                "size": st.st_size,
                                "mtime": int(st.st_mtime),
                            },
                        ))
            items.sort(key=lambda pair: -pair[0])
            return [item for _, item in items[:25]]

        cdir = sdir / "crash-reports"
        if not cdir.is_dir() or cdir.is_symlink():
            return []
        out = []
        for f in sorted(cdir.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)[:25]:
            if f.is_symlink():
                continue
            st = f.stat()
            out.append(
                {
                    "name": f.name,
                    "path": f"crash-reports/{f.name}",
                    "size": st.st_size,
                    "mtime": int(st.st_mtime),
                }
            )
        return out

    def read_text_file(self, server_id: str, rel_path: str) -> dict[str, Any]:
        target = self._safe_path(server_id, rel_path)
        if not target.is_file():
            raise FileNotFoundError("File not found.")
        size = target.stat().st_size
        if size > MAX_EDIT_BYTES:
            raise ValueError(f"File too large to edit in browser ({size} bytes > 512 KB).")
        raw = target.read_bytes()
        if b"\x00" in raw[:4096]:
            raise ValueError("Binary files cannot be opened in the text editor.")
        return {"path": rel_path, "content": raw.decode("utf-8", errors="replace")}

    def _check_file_write_allowed(self, srv: dict[str, Any], rel_path: str, is_admin: bool = True) -> None:
        """Prevent non-admin `can_files` users from overwriting executable launch targets or shared libraries."""
        if is_admin:
            return
        clean = (rel_path or "").replace("\\", "/").strip("/")
        low = clean.lower()
        base = os.path.basename(low)
        launch_tgt = str(srv.get("launch_target") or "").replace("\\", "/").strip("/").lower()
        if launch_tgt and (low == launch_tgt or base == os.path.basename(launch_tgt)):
            raise PermissionError("Only administrators can modify the server launch executable/target.")
        if base in _PROTECTED_NAMES or low.endswith(_PROTECTED_EXTS) or any(low.startswith(p) for p in _PROTECTED_PREFIXES):
            raise PermissionError("Only administrators can modify executables, scripts, JARs, or runtime libraries.")

    def write_text_file(self, server_id: str, rel_path: str, content: str, is_admin: bool = True) -> None:
        srv = self._require_server(server_id)
        self._check_file_write_allowed(srv, rel_path, is_admin=is_admin)
        target = self._safe_lexical_child(server_id, rel_path)
        if target.is_symlink():
            raise PermissionError("Cannot overwrite a symlink.")
        data = content.encode("utf-8")
        if len(data) > MAX_EDIT_BYTES:
            raise ValueError("Content exceeds 512 KB editor limit.")
        runtime_mgr.require_free_disk_mb(250)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        sdir = self.server_dir(server_id).resolve()
        if target.resolve() == sdir / "server.properties":
            _update_server_properties_port(sdir, int(srv["port"]), software=srv.get("software", ""))
        elif target.resolve() == sdir / "velocity.toml":
            _update_velocity_toml_port(sdir, int(srv["port"]))
        elif not is_admin and target.resolve() == _palworld_ini_path(sdir).resolve():
            # Re-enforce RESTAPIPort & RESTAPIEnabled if a non-admin edited raw PalWorldSettings.ini
            _ensure_palworld_settings(sdir, int(srv["port"]), server_name=srv["name"], server_id=server_id)

    def create_text_file(
        self, server_id: str, rel_dir: str, filename: str, content: str = "", is_admin: bool = True
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        parent = self._safe_path(server_id, rel_dir)
        if not parent.is_dir():
            raise FileNotFoundError("Target directory does not exist.")
        safe = os.path.basename(filename.strip())
        if not safe or safe in (".", ".."):
            raise ValueError("Invalid filename.")
        sdir = self.server_dir(server_id).resolve()
        dest = (parent / safe).resolve()
        if not str(dest).startswith(str(sdir) + os.sep):
            raise PermissionError("Invalid file path.")
        self._check_file_write_allowed(srv, dest.relative_to(sdir).as_posix(), is_admin=is_admin)
        if dest.exists():
            raise ValueError(f"'{safe}' already exists.")
        runtime_mgr.require_free_disk_mb(250)
        dest.write_text(content, encoding="utf-8")
        return {"name": safe, "path": dest.relative_to(sdir).as_posix()}

    def save_uploaded_file(
        self, server_id: str, rel_dir: str, filename: str, tmp_file: Path, is_admin: bool = True
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        parent = self._safe_path(server_id, rel_dir)
        if not parent.is_dir():
            raise FileNotFoundError("Target directory does not exist.")
        safe_name = os.path.basename(filename.strip())
        if not safe_name or safe_name in (".", ".."):
            raise ValueError("Invalid filename.")
        dest = (parent / safe_name).resolve()
        sdir = self.server_dir(server_id).resolve()
        if not str(dest).startswith(str(sdir) + os.sep):
            raise PermissionError("Invalid upload path.")
        if dest.is_dir():
            raise ValueError(f"'{safe_name}' is a directory.")
        self._check_file_write_allowed(srv, dest.relative_to(sdir).as_posix(), is_admin=is_admin)
        shutil.move(str(tmp_file), str(dest))
        runtime_mgr.invalidate_size_cache(sdir)
        return {"name": safe_name, "size": dest.stat().st_size}

    def create_dir(self, server_id: str, rel_dir: str, folder_name: str) -> None:
        parent = self._safe_path(server_id, rel_dir)
        safe = os.path.basename(folder_name.strip())
        if not safe or safe in (".", ".."):
            raise ValueError("Invalid folder name.")
        dest = (parent / safe).resolve()
        sdir = self.server_dir(server_id).resolve()
        if not str(dest).startswith(str(sdir) + os.sep):
            raise PermissionError("Invalid folder path.")
        dest.mkdir(parents=True, exist_ok=True)

    def rename_path(self, server_id: str, old_rel: str, new_name: str, is_admin: bool = True) -> None:
        srv = self._require_server(server_id)
        self._check_file_write_allowed(srv, old_rel, is_admin=is_admin)
        src = self._safe_lexical_child(server_id, old_rel)
        sdir = self.server_dir(server_id).resolve()
        if src == sdir or (not src.exists() and not src.is_symlink()):
            raise FileNotFoundError("Source file/folder not found.")
        safe = os.path.basename(new_name.strip())
        if not safe or safe in (".", ".."):
            raise ValueError("Invalid new name.")
        dest = src.parent / safe
        if not str(dest.parent.resolve()).startswith(str(sdir) + os.sep) and dest.parent.resolve() != sdir:
            raise PermissionError("Invalid destination path.")
        self._check_file_write_allowed(srv, dest.relative_to(sdir).as_posix(), is_admin=is_admin)
        if dest.exists() or dest.is_symlink():
            raise ValueError(f"Target '{safe}' already exists.")
        os.replace(src, dest)

    def unzip_file(self, server_id: str, rel_path: str, is_admin: bool = True) -> int:
        srv = self._require_server(server_id)
        self._check_file_write_allowed(srv, rel_path, is_admin=is_admin)
        zpath = self._safe_path(server_id, rel_path)
        if not zpath.is_file() or not zpath.name.lower().endswith(".zip"):
            raise ValueError("Selected file is not a .zip archive.")
        if not is_admin:
            with zipfile.ZipFile(zpath, "r") as zf:
                for zi in zf.infolist():
                    self._check_file_write_allowed(srv, zi.filename, is_admin=False)
        runtime_mgr.require_free_disk_mb(400)
        count = _safe_extract_zip(zpath, zpath.parent, flatten_single_root=False)
        runtime_mgr.invalidate_size_cache(self.server_dir(server_id))
        return count

    def zip_path(self, server_id: str, rel_path: str) -> dict[str, Any]:
        """Compress a file or folder inside the server directory into a .zip archive."""
        src = self._safe_path(server_id, rel_path)
        sdir = self.server_dir(server_id).resolve()
        if src == sdir or not src.exists():
            raise FileNotFoundError("Target file or folder not found.")
        runtime_mgr.require_free_disk_mb(450)
        dest_name = f"{src.name}.zip"
        dest = (src.parent / dest_name).resolve()
        if dest.exists():
            dest_name = f"{src.name}-{secrets.token_hex(2)}.zip"
            dest = (src.parent / dest_name).resolve()
        if not str(dest).startswith(str(sdir) + os.sep):
            raise PermissionError("Invalid archive destination.")

        tmp_zip = dest.with_suffix(".zip.part")
        files_added = 0
        try:
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
                if src.is_file():
                    zf.write(src, arcname=src.name)
                    files_added = 1
                else:
                    for root_dir, _, filenames in os.walk(src):
                        for fn in filenames:
                            if fn == "session.lock":
                                continue
                            fp = Path(root_dir) / fn
                            if fp.is_symlink():
                                continue
                            arc = (Path(src.name) / fp.relative_to(src)).as_posix()
                            zf.write(fp, arcname=arc)
                            files_added += 1
            os.replace(tmp_zip, dest)
        except Exception:
            tmp_zip.unlink(missing_ok=True)
            raise
        runtime_mgr.invalidate_size_cache(sdir)
        return {
            "name": dest.name,
            "path": dest.relative_to(sdir).as_posix(),
            "files": files_added,
            "size": dest.stat().st_size,
        }

    def list_quick_configs(self, server_id: str) -> list[dict[str, str]]:
        """Return common Minecraft / Paper / Purpur / Spigot / Loader config files present on disk."""
        self._require_server(server_id)
        sdir = self.server_dir(server_id)
        candidates = [
            ("server.properties", "server.properties"),
            ("Pal/Saved/Config/LinuxServer/PalWorldSettings.ini", "PalWorldSettings.ini"),
            ("Pal/Saved/Config/WindowsServer/PalWorldSettings.ini", "PalWorldSettings.ini"),
            ("Pal/Saved/Config/LinuxServer/GameUserSettings.ini", "GameUserSettings.ini"),
            ("Pal/Saved/Config/WindowsServer/GameUserSettings.ini", "GameUserSettings.ini"),
            ("DefaultPalWorldSettings.ini", "DefaultPalWorldSettings.ini"),
            ("velocity.toml", "velocity.toml"),
            ("permissions.json", "permissions.json"),
            ("allowlist.json", "allowlist.json"),
            ("bukkit.yml", "bukkit.yml"),
            ("spigot.yml", "spigot.yml"),
            ("purpur.yml", "purpur.yml"),
            ("pufferfish.yml", "pufferfish.yml"),
            ("config/paper-global.yml", "paper-global.yml"),
            ("config/paper-world-defaults.yml", "paper-world-defaults.yml"),
            ("paper.yml", "paper.yml"),
            ("eula.txt", "eula.txt"),
            ("user_jvm_args.txt", "user_jvm_args.txt"),
            ("ops.json", "ops.json"),
            ("whitelist.json", "whitelist.json"),
        ]
        found = []
        for rel, label in candidates:
            if (sdir / rel).is_file():
                found.append({"path": rel, "label": label})
        return found

    def get_file_download_path(self, server_id: str, rel_path: str) -> Path:
        target = self._safe_path(server_id, rel_path)
        if not target.is_file():
            raise FileNotFoundError("File not found.")
        return target

    def delete_path(self, server_id: str, rel_path: str, is_admin: bool = True) -> None:
        srv = self._require_server(server_id)
        self._check_file_write_allowed(srv, rel_path, is_admin=is_admin)
        target = self._safe_lexical_child(server_id, rel_path)
        sdir = self.server_dir(server_id).resolve()
        if target == sdir:
            raise ValueError("Cannot delete server root directory.")
        if not target.exists() and not target.is_symlink():
            raise FileNotFoundError("Path not found.")
        if target.is_symlink() or not target.is_dir():
            target.unlink()
        else:
            shutil.rmtree(target)
        runtime_mgr.invalidate_size_cache(sdir)

    def clean_logs(self, server_id: str) -> dict[str, Any]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        sw = (srv.get("software") or "").lower()
        removed = 0
        freed = 0
        if sw == "palworld":
            logs_dir = sdir / "Pal" / "Saved" / "Logs"
            if logs_dir.is_dir() and not logs_dir.is_symlink():
                for f in logs_dir.iterdir():
                    if f.is_symlink() or not f.is_file():
                        continue
                    if f.name not in ("Pal.log", "PalServer.log") and (
                        f.name.endswith(".log.gz") or "-backup-" in f.name
                    ):
                        freed += f.stat().st_size
                        f.unlink(missing_ok=True)
                        removed += 1
            crash_dir = sdir / "Pal" / "Saved" / "Crashes"
            if crash_dir.is_dir() and not crash_dir.is_symlink():
                for entry in crash_dir.iterdir():
                    if entry.is_symlink():
                        continue
                    if entry.is_file():
                        freed += entry.stat().st_size
                        entry.unlink(missing_ok=True)
                        removed += 1
                    elif entry.is_dir():
                        for sub in entry.rglob("*"):
                            if sub.is_file() and not sub.is_symlink():
                                freed += sub.stat().st_size
                                removed += 1
                        shutil.rmtree(entry, ignore_errors=True)
        else:
            logs_dir = sdir / "logs"
            if logs_dir.is_dir() and not logs_dir.is_symlink():
                for f in logs_dir.glob("*.log.gz"):
                    if f.is_symlink():
                        continue
                    freed += f.stat().st_size
                    f.unlink(missing_ok=True)
                    removed += 1
            crash_dir = sdir / "crash-reports"
            if crash_dir.is_dir() and not crash_dir.is_symlink():
                for f in crash_dir.glob("*.txt"):
                    if f.is_symlink():
                        continue
                    freed += f.stat().st_size
                    f.unlink(missing_ok=True)
                    removed += 1
        runtime_mgr.invalidate_size_cache(sdir)
        return {"removed_files": removed, "freed_mb": round(freed / (1024 * 1024), 2)}

    # ---- Icon, Clone & World Reset ----

    def get_server_icon_path(self, server_id: str) -> Path:
        self._require_server(server_id)
        sdir = self.server_dir(server_id)
        icon = sdir / "server-icon.png"
        if icon.is_symlink() or icon.resolve().parent != sdir.resolve():
            raise PermissionError("Server icon cannot be a symlink.")
        if not icon.is_file():
            raise FileNotFoundError("Server icon has not been set.")
        return icon

    def save_server_icon(
        self, server_id: str, tmp_file: Path, actor: str = "panel"
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        size = tmp_file.stat().st_size
        if size > 2 * 1024 * 1024:
            raise ValueError("Server icon must be <= 2 MB PNG image.")
        with open(tmp_file, "rb") as fh:
            hdr = fh.read(24)
        if len(hdr) < 24 or hdr[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError("Server icon must be a valid PNG file (Minecraft requires 64x64 server-icon.png).")
        width, height = struct.unpack(">II", hdr[16:24])
        dest = self.server_dir(server_id) / "server-icon.png"
        if dest.is_symlink():
            raise PermissionError("server-icon.png cannot be a symlink.")
        shutil.move(str(tmp_file), str(dest))
        db.add_audit_log(actor, "server", f"Updated server-icon.png ({width}x{height}) for '{srv['name']}'")
        warning = "" if (width == 64 and height == 64) else f"Note: Image is {width}x{height}; Minecraft displays 64x64 icons best."
        return {"ok": True, "size": dest.stat().st_size, "width": width, "height": height, "warning": warning}

    def clone_server(
        self, server_id: str, new_name: str, new_port: int, actor: str = "panel"
    ) -> dict[str, Any]:
        src = self._require_server(server_id)
        rt = self._rt(server_id)
        with rt.lock:
            if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress or rt.maintenance_in_progress:
                raise RuntimeError("Stop the source server (and wait for maintenance) before cloning it.")
        clean_name = str(new_name or f"{src['name']} Copy").strip()
        if not clean_name or len(clean_name) > 48:
            raise ValueError("Server name must be 1 to 48 characters.")
        panel_port = int(db.get_setting("panel_port", "8080") or 8080)
        port = int(new_port)
        if port < 1024 or port > 65535 or port == panel_port:
            raise ValueError(f"Invalid target port (must be 1024–65535 and not {panel_port}).")
        for other in db.list_servers():
            if other["port"] == port:
                raise ValueError(f"Port {port} is already assigned to '{other['name']}'.")

        src_dir = self.server_dir(server_id)
        needed_mb = int(runtime_mgr.get_dir_size_bytes(src_dir) / (1024 * 1024)) + 400
        runtime_mgr.require_free_disk_mb(needed_mb)

        new_id = f"{_slugify(clean_name)}-{secrets.token_hex(3)}"
        dest_dir = self.server_dir(new_id)
        def _clone_ignore(cur_dir: str, names: list[str]) -> set[str]:
            skip = {"logs", "crash-reports", ".cache", "session.lock"}
            ignored = {n for n in names if n in skip}
            for n in names:
                if os.path.islink(os.path.join(cur_dir, n)):
                    ignored.add(n)
            return ignored

        shutil.copytree(src_dir, dest_dir, ignore=_clone_ignore)
        if src.get("software") == "velocity":
            _update_velocity_toml_port(dest_dir, port)
        elif src.get("software") == "palworld":
            _ensure_palworld_settings(dest_dir, port, server_name=clean_name, server_id=new_id)
        else:
            _update_server_properties_port(
                dest_dir, port, motd=f"{clean_name} - Hosted on Sanourah", software=src.get("software", "")
            )
        record = {
            "id": new_id,
            "name": clean_name,
            "software": src["software"],
            "mc_version": src["mc_version"],
            "port": port,
            "memory_mb": src["memory_mb"],
            "java_major": src["java_major"],
            "install_state": "ready",
            "install_error": None,
            "created_at": db.utc_now_iso(),
            "loader_version": src.get("loader_version", ""),
            "launch_mode": src.get("launch_mode", "jar"),
            "launch_target": src.get("launch_target", "server.jar"),
            "jvm_args": src.get("jvm_args", ""),
            "auto_restart": src.get("auto_restart", 0),
        }
        db.insert_server(record)
        runtime_mgr.invalidate_size_cache(dest_dir)
        db.add_audit_log(actor, "server", f"Cloned '{src['name']}' -> '{clean_name}' on :{port}")
        return self.get_server(new_id)

    # ---- World Manager (Apex Hosting & Aternos Style) ----

    def _palworld_active_world_name(self, sdir: Path) -> str:
        plat = "WindowsServer" if IS_WINDOWS else "LinuxServer"
        gus = sdir / "Pal" / "Saved" / "Config" / plat / "GameUserSettings.ini"
        if gus.is_file() and not gus.is_symlink():
            m = re.search(r"(?mi)^DedicatedServerName=([^\r\n]+)$", gus.read_text(encoding="utf-8", errors="replace"))
            if m and m.group(1).strip():
                return os.path.basename(m.group(1).strip())
        root = _palworld_saves_root(sdir)
        if root.is_dir():
            for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
                if entry.is_dir() and not entry.is_symlink() and (entry / "Level.sav").is_file():
                    return entry.name
        return "DedicatedServer"

    def _set_palworld_active_world_name(self, sdir: Path, world_name: str) -> None:
        plat = "WindowsServer" if IS_WINDOWS else "LinuxServer"
        gus = sdir / "Pal" / "Saved" / "Config" / plat / "GameUserSettings.ini"
        if gus.is_symlink():
            raise PermissionError("GameUserSettings.ini cannot be a symlink.")
        gus.parent.mkdir(parents=True, exist_ok=True)
        raw = gus.read_text(encoding="utf-8", errors="replace") if gus.is_file() else "[/Script/Pal.PalGameLocalSettings]\n"
        if re.search(r"(?mi)^DedicatedServerName=.*$", raw):
            updated = re.sub(r"(?mi)^DedicatedServerName=.*$", f"DedicatedServerName={world_name}", raw, count=1)
        elif "[/Script/Pal.PalGameLocalSettings]" in raw:
            updated = raw.replace(
                "[/Script/Pal.PalGameLocalSettings]",
                f"[/Script/Pal.PalGameLocalSettings]\nDedicatedServerName={world_name}",
                1,
            )
        else:
            updated = raw.rstrip() + f"\n\n[/Script/Pal.PalGameLocalSettings]\nDedicatedServerName={world_name}\n"
        gus.write_text(updated, encoding="utf-8")

    def list_worlds(self, server_id: str) -> dict[str, Any]:
        srv = self._require_server(server_id)
        sdir = self.server_dir(server_id)
        if (srv.get("software") or "").lower() == "palworld":
            scan_root = _palworld_saves_root(sdir)
            active_level = self._palworld_active_world_name(sdir)
            worlds: list[dict[str, Any]] = []
            if scan_root.is_dir():
                for entry in sorted(scan_root.iterdir(), key=lambda p: p.name.lower()):
                    if not entry.is_dir() or entry.is_symlink():
                        continue
                    name = entry.name
                    has_sav = (entry / "Level.sav").is_file() or (entry / "Players").is_dir()
                    if not has_sav and name != active_level:
                        continue
                    sz_mb = round(runtime_mgr.get_dir_size_bytes_cached(entry, ttl_sec=20.0) / (1024 * 1024), 2)
                    worlds.append(
                        {
                            "name": name,
                            "dimension": "palworld",
                            "active": name == active_level,
                            "size_mb": sz_mb,
                            "has_level_dat": (entry / "Level.sav").is_file(),
                            "has_dim_nether": False,
                            "has_dim_end": False,
                        }
                    )
            return {
                "active_world": active_level,
                "seed": "",
                "worlds": worlds,
            }

        scan_root = (sdir / "worlds") if srv.get("software") == "bedrock" and (sdir / "worlds").is_dir() else sdir
        props = self.read_properties(server_id).get("properties", {})
        active_level = os.path.basename((props.get("level-name") or "world").strip()) or "world"
        if active_level in (".", ".."):
            active_level = "world"
        seed = props.get("level-seed", "")

        worlds: list[dict[str, Any]] = []
        if scan_root.is_dir():
            for entry in sorted(scan_root.iterdir(), key=lambda p: p.name.lower()):
                if not entry.is_dir() or entry.is_symlink():
                    continue
                name = entry.name
                is_active_primary = name == active_level
                is_nether = name == f"{active_level}_nether"
                is_end = name == f"{active_level}_the_end"
                has_level_dat = (entry / "level.dat").is_file()
                has_region = (
                    (entry / "region").is_dir()
                    or (entry / "DIM-1").is_dir()
                    or (entry / "DIM1").is_dir()
                    or (entry / "db").is_dir()
                )
                if not (is_active_primary or is_nether or is_end or has_level_dat or has_region):
                    continue
                dim = "overworld" if is_active_primary else ("nether" if is_nether else ("end" if is_end else "custom"))
                sz_mb = round(runtime_mgr.get_dir_size_bytes_cached(entry, ttl_sec=20.0) / (1024 * 1024), 2)
                worlds.append(
                    {
                        "name": name,
                        "dimension": dim,
                        "active": is_active_primary,
                        "size_mb": sz_mb,
                        "has_level_dat": has_level_dat,
                        "has_dim_nether": (entry / "DIM-1").is_dir() or (scan_root / f"{name}_nether").is_dir(),
                        "has_dim_end": (entry / "DIM1").is_dir() or (scan_root / f"{name}_the_end").is_dir(),
                    }
                )
        return {
            "active_world": active_level,
            "seed": seed,
            "worlds": worlds,
        }

    def zip_world(self, server_id: str, world_name: str) -> tuple[Path, str]:
        srv = self._require_server(server_id)
        safe_world = os.path.basename((world_name or "").strip())
        if not safe_world or safe_world in (".", ".."):
            raise ValueError("Invalid world folder name.")
        if (srv.get("software") or "").lower() == "palworld":
            wdir = self._safe_path(server_id, f"Pal/Saved/SaveGames/0/{safe_world}")
        else:
            wdir = self._safe_path(server_id, safe_world)
            if not wdir.is_dir() and srv.get("software") == "bedrock":
                wdir = self._safe_path(server_id, f"worlds/{safe_world}")
        if not wdir.is_dir():
            raise FileNotFoundError(f"World folder '{safe_world}' not found.")
        runtime_mgr.require_free_disk_mb(450)
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        tmp_zip = TMP_DIR / f"world-{server_id}-{secrets.token_hex(4)}.zip"
        try:
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=4) as zf:
                for root_dir, _, filenames in os.walk(wdir):
                    for fn in filenames:
                        if fn == "session.lock":
                            continue
                        fp = Path(root_dir) / fn
                        if fp.is_symlink():
                            continue
                        arc = (Path(safe_world) / fp.relative_to(wdir)).as_posix()
                        zf.write(fp, arcname=arc)
        except Exception:
            tmp_zip.unlink(missing_ok=True)
            raise
        dl_name = f"{_slugify(srv['name'])}-{_slugify(safe_world)}.zip"
        return tmp_zip, dl_name

    def upload_world(
        self,
        server_id: str,
        world_name: str,
        tmp_zip: Path,
        make_active: bool = True,
        actor: str = "panel",
    ) -> dict[str, Any]:
        """Extract an uploaded Minecraft world .zip (supports singleplayer saves nested inside folders)."""
        srv = self._require_server(server_id)
        rt = self._rt(server_id)
        with rt.lock:
            if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress:
                raise RuntimeError("Stop the server before uploading a world.")

        clean_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", (world_name or "").strip()).strip("_")[:40]
        if not clean_name:
            raise ValueError("Provide a valid world folder name (letters, numbers, underscores, hyphens).")

        runtime_mgr.require_free_disk_mb(600)
        sdir = self.server_dir(server_id).resolve()
        sw = (srv.get("software") or "").lower()
        if sw == "palworld":
            world_root = _palworld_saves_root(sdir).resolve()
        elif sw == "bedrock":
            world_root = (sdir / "worlds").resolve()
        else:
            world_root = sdir
        world_root.mkdir(parents=True, exist_ok=True)
        dest_dir = (world_root / clean_name).resolve()
        if not str(dest_dir).startswith(str(world_root) + os.sep):
            raise PermissionError("Invalid world path.")

        # Detect if level.dat (or Level.sav for Palworld) is inside a subfolder in the ZIP
        prefix = ""
        target_marker = "Level.sav" if sw == "palworld" else "level.dat"
        with zipfile.ZipFile(tmp_zip, "r") as zf:
            names = [n for n in zf.namelist() if not n.startswith("__MACOSX/")]
            level_hits = [n for n in names if n.endswith(f"/{target_marker}") or n == target_marker]
            if level_hits:
                shortest = min(level_hits, key=len)
                if "/" in shortest:
                    prefix = shortest.rsplit("/", 1)[0]

        if dest_dir.exists():
            shutil.rmtree(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        extracted = _safe_extract_zip(
            tmp_zip,
            dest_dir,
            flatten_single_root=not bool(prefix),
            subpath_prefix=prefix,
        )
        (dest_dir / "session.lock").unlink(missing_ok=True)

        if make_active:
            if sw == "palworld":
                self._set_palworld_active_world_name(sdir, clean_name)
            else:
                self.write_properties(server_id, {"properties": {"level-name": clean_name}}, actor=actor)

        runtime_mgr.invalidate_size_cache(sdir)
        db.add_audit_log(actor, "server", f"Uploaded world '{clean_name}' ({extracted} files) to '{srv['name']}'")
        return {"world": clean_name, "extracted": extracted, "active": make_active}

    def switch_world(self, server_id: str, world_name: str, actor: str = "panel") -> dict[str, Any]:
        srv = self._require_server(server_id)
        rt = self._rt(server_id)
        with rt.lock:
            if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress:
                raise RuntimeError("Stop the server before switching the active world.")
        clean_name = os.path.basename((world_name or "").strip())
        if not clean_name or clean_name in (".", ".."):
            raise ValueError("Invalid world name.")
        if (srv.get("software") or "").lower() == "palworld":
            self._set_palworld_active_world_name(self.server_dir(server_id), clean_name)
        else:
            self.write_properties(server_id, {"properties": {"level-name": clean_name}}, actor=actor)
        db.add_audit_log(actor, "server", f"Switched active world to '{clean_name}' on '{srv['name']}'")
        return {"active_world": clean_name}

    def reset_world(
        self, server_id: str, dimension: str = "all", actor: str = "panel"
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        rt = self._rt(server_id)
        with rt.lock:
            if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress:
                raise RuntimeError("Stop the server before resetting world dimensions.")
        dim = (dimension or "all").strip().lower()
        if dim not in ("all", "overworld", "nether", "end"):
            raise ValueError("Dimension must be 'all', 'overworld', 'nether', or 'end'.")

        sdir = self.server_dir(server_id).resolve()
        if (srv.get("software") or "").lower() == "palworld":
            if dim not in ("all", "overworld"):
                return {"dimension": dim, "removed": []}
            active_pal = self._palworld_active_world_name(sdir)
            save_root = _palworld_saves_root(sdir).resolve()
            target_dir = (save_root / active_pal).resolve()
            removed_pal: list[str] = []
            if str(target_dir).startswith(str(save_root) + os.sep) and target_dir.is_dir():
                shutil.rmtree(target_dir)
                removed_pal.append(active_pal)
            runtime_mgr.invalidate_size_cache(sdir)
            db.add_audit_log(actor, "server", f"Reset Palworld save '{active_pal}' on '{srv['name']}'")
            return {"dimension": dim, "removed": removed_pal}

        props = self.read_properties(server_id).get("properties", {})
        level_name = os.path.basename((props.get("level-name") or "world").strip()) or "world"
        if level_name in (".", ".."):
            level_name = "world"
        sdir = self.server_dir(server_id).resolve()
        world_root = (sdir / "worlds").resolve() if srv.get("software") == "bedrock" and (sdir / "worlds").is_dir() else sdir
        removed: list[str] = []

        def _rm_rel(rel_sub: str) -> None:
            p = (world_root / rel_sub).resolve()
            if str(p).startswith(str(world_root) + os.sep) and p.is_dir():
                shutil.rmtree(p)
                removed.append(rel_sub)

        if dim == "all":
            for cand in (level_name, f"{level_name}_nether", f"{level_name}_the_end"):
                _rm_rel(cand)
        elif dim == "overworld":
            _rm_rel(level_name)
        elif dim == "nether":
            _rm_rel(f"{level_name}_nether")
            _rm_rel(f"{level_name}/DIM-1")
        elif dim == "end":
            _rm_rel(f"{level_name}_the_end")
            _rm_rel(f"{level_name}/DIM1")

        runtime_mgr.invalidate_size_cache(sdir)
        db.add_audit_log(actor, "server", f"Reset {dim} dimension ({', '.join(removed) or level_name}) on '{srv['name']}'")
        return {"dimension": dim, "removed": removed}

    # ---- In-Place Modpack Updater (Worlds & User Data Preserved) ----

    def link_modpack(
        self,
        server_id: str,
        pack_source: str,
        pack_id: str,
        pack_version_id: str = "",
        pack_version_name: str = "",
        actor: str = "panel",
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        src = (pack_source or "").strip().lower()
        pid = str(pack_id or "").strip()
        if src not in ("modrinth", "curseforge") or not pid:
            raise ValueError("Specify pack_source ('modrinth' or 'curseforge') and pack_id.")
        db.update_server_fields(
            server_id,
            pack_source=src,
            pack_id=pid,
            pack_version_id=str(pack_version_id or "").strip(),
            pack_version_name=str(pack_version_name or "").strip(),
        )
        db.add_audit_log(actor, "mods", f"Linked {src} modpack '{pid}' to '{srv['name']}'")
        return self.get_server(server_id)

    def check_modpack_updates(self, server_id: str) -> dict[str, Any]:
        srv = self._require_server(server_id)
        src = (srv.get("pack_source") or "").strip().lower()
        pid = (srv.get("pack_id") or "").strip()
        cur_vid = (srv.get("pack_version_id") or "").strip()
        cur_vname = (srv.get("pack_version_name") or "").strip()
        if not src or not pid:
            return {
                "linked": False,
                "pack_source": "",
                "pack_id": "",
                "current_version_id": "",
                "current_version_name": "",
                "latest_version_id": "",
                "latest_version_name": "",
                "update_available": False,
                "versions": [],
            }

        versions: list[dict[str, Any]] = []
        if src == "modrinth":
            raw_vers = mc_api.get_modrinth_pack_versions(pid)
            for v in raw_vers[:25]:
                versions.append(
                    {
                        "id": str(v.get("id", "")),
                        "name": str(v.get("version_number") or v.get("name") or v.get("filename") or ""),
                        "mc_versions": v.get("game_versions") or [],
                        "loaders": v.get("loaders") or [],
                        "is_server_pack": True,
                    }
                )
        elif src == "curseforge":
            api_key = db.get_setting("curseforge_api_key", "").strip()
            if not api_key:
                raise ValueError("Configure your CurseForge API key in Settings first.")
            raw_files = mc_api.get_curseforge_files(api_key, int(pid), limit=25)
            for f in raw_files[:25]:
                versions.append(
                    {
                        "id": str(f.get("id", "")),
                        "name": str(f.get("displayName") or f.get("fileName") or ""),
                        "mc_versions": [v for v in (f.get("gameVersions") or []) if re.match(r"^\d+\.\d+", v)],
                        "loaders": [],
                        "is_server_pack": bool(f.get("isServerPack") or f.get("serverPackFileId")),
                    }
                )
        else:
            raise ValueError(f"Unsupported pack source: {src}")

        latest_vid = versions[0]["id"] if versions else ""
        latest_vname = versions[0]["name"] if versions else ""
        update_available = bool(latest_vid and (not cur_vid or latest_vid != cur_vid))
        return {
            "linked": True,
            "pack_source": src,
            "pack_id": pid,
            "current_version_id": cur_vid,
            "current_version_name": cur_vname or cur_vid,
            "latest_version_id": latest_vid,
            "latest_version_name": latest_vname,
            "update_available": update_available,
            "versions": versions,
        }

    def update_modpack(
        self,
        server_id: str,
        version_id: str = "",
        preserve_configs: bool = True,
        pack_source: str = "",
        pack_id: str = "",
        actor: str = "panel",
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        rt = self._rt(server_id)
        with rt.lock:
            if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress or rt.maintenance_in_progress:
                raise RuntimeError("Stop the server (and wait for maintenance) before updating the modpack.")
            rt.maintenance_in_progress = True

        try:
            src = (pack_source or srv.get("pack_source") or "").strip().lower()
            pid = (pack_id or srv.get("pack_id") or "").strip()
            if src not in ("modrinth", "curseforge") or not pid:
                raise ValueError("Link a Modrinth or CurseForge modpack ID to this server first.")

            sdir = self.server_dir(server_id)
            runtime_mgr.require_free_disk_mb(800)

            if src == "modrinth":
                vers = mc_api.get_modrinth_pack_versions(pid)
                if not vers:
                    raise ValueError("No Modrinth pack versions found.")
                chosen = next((v for v in vers if str(v["id"]) == str(version_id)), vers[0]) if version_id else vers[0]
                dl_url = chosen["url"]
                new_vid = str(chosen["id"])
                new_vname = str(chosen.get("version_number") or chosen.get("name") or chosen.get("filename") or new_vid)
                is_cf_sp = False
                cf_mc_ver = (chosen.get("game_versions") or [srv["mc_version"]])[0]
                cf_java = mc_api.get_required_java_major(cf_mc_ver)
                cf_key = ""
            else:
                cf_key = db.get_setting("curseforge_api_key", "").strip()
                if not cf_key:
                    raise ValueError("Configure your CurseForge API key in Settings first.")
                files = mc_api.get_curseforge_files(cf_key, int(pid), limit=20)
                chosen_f = (
                    mc_api.get_curseforge_file_info(cf_key, int(pid), int(version_id))
                    if version_id
                    else (files[0] if files else None)
                )
                if not chosen_f:
                    raise ValueError("No CurseForge modpack files found.")
                new_vid = str(chosen_f["id"])
                new_vname = str(chosen_f.get("displayName") or chosen_f.get("fileName") or new_vid)
                sp_id = chosen_f.get("serverPackFileId")
                is_cf_sp = bool(chosen_f.get("isServerPack"))
                target_info = chosen_f
                if sp_id and not is_cf_sp:
                    sp_info = mc_api.get_curseforge_file_info(cf_key, int(pid), int(sp_id))
                    if sp_info.get("downloadUrl"):
                        target_info = sp_info
                        is_cf_sp = True
                dl_url = target_info.get("downloadUrl") or ""
                if not dl_url:
                    raise RuntimeError("CurseForge blocks API downloads for this pack file.")
                gvers = target_info.get("gameVersions") or chosen_f.get("gameVersions") or []
                cf_mc_ver = next((v for v in gvers if re.match(r"^(\d+\.\d+)", v)), srv["mc_version"])
                cf_java = mc_api.get_required_java_major(cf_mc_ver)

            # Safety backup before mutating modpack files
            pre_snap = ""
            if sdir.is_dir() and any(sdir.iterdir()):
                pre_snap = self.create_backup(server_id, actor=actor, prefix="pre-update", sync_cloud=False)["filename"]

            props = self.read_properties(server_id).get("properties", {})
            port = int(srv["port"])
            motd = props.get("motd") or srv["name"]
            online_mode = props.get("online-mode", "true").lower() != "false"

            db.update_server_fields(
                server_id,
                pack_source=src,
                pack_id=pid,
                install_state="installing",
                install_error=None,
            )
            db.add_audit_log(actor, "mods", f"Updating {src} modpack on '{srv['name']}' -> {new_vname}")
            rt.append_line(f"[Sanourah] Updating modpack to {new_vname} (worlds & user data preserved)...")
            if pre_snap:
                rt.append_line(f"[Sanourah] Pre-update snapshot saved: {pre_snap}")
        except Exception:
            with rt.lock:
                rt.maintenance_in_progress = False
            raise

        def _worker() -> None:
            TMP_DIR.mkdir(parents=True, exist_ok=True)
            ext = ".mrpack" if src == "modrinth" else ".zip"
            tmp_pack = TMP_DIR / f"update-{server_id}-{secrets.token_hex(3)}{ext}"
            preserved: dict[str, bytes] = {}
            preserve_names = (
                "server.properties",
                "ops.json",
                "whitelist.json",
                "banned-players.json",
                "banned-ips.json",
                "usercache.json",
                "server-icon.png",
                "eula.txt",
            )
            for fn in preserve_names:
                fp = sdir / fn
                if fp.is_file() and not fp.is_symlink():
                    try:
                        preserved[fn] = fp.read_bytes()
                    except Exception:
                        pass

            staged_mods_bak: Path | None = None
            try:
                # Download & validate package BEFORE modifying/deleting existing mods & jars
                runtime_mgr.download_file(dl_url, tmp_pack, min_free_after_mb=400)
                if not zipfile.is_zipfile(tmp_pack):
                    raise RuntimeError("Downloaded modpack archive is not a valid zip/.mrpack file.")

                mods_dir = sdir / "mods"
                if mods_dir.is_dir() and not mods_dir.is_symlink():
                    staged_mods_bak = sdir / f".mods.bak-update-{secrets.token_hex(2)}"
                    os.replace(mods_dir, staged_mods_bak)

                clean_dirs = ["libraries", "kubejs", "defaultconfigs", "scripts", "plugins"]
                if not preserve_configs:
                    clean_dirs.append("config")
                for dname in clean_dirs:
                    dp = sdir / dname
                    if dp.is_dir() and not dp.is_symlink():
                        shutil.rmtree(dp, ignore_errors=True)
                for pat in ("*.jar", "run.sh", "startserver.sh", "start.sh", "run.bat", "startserver.bat", "unix_args.txt"):
                    for f in sdir.glob(pat):
                        if f.is_file() and not f.is_symlink():
                            f.unlink(missing_ok=True)

                if src == "modrinth":
                    self._install_mrpack_from_file(server_id, rt, sdir, tmp_pack, port, motd, online_mode, mark_ready=False)
                elif is_cf_sp:
                    self._finish_server_pack_zip(server_id, rt, sdir, tmp_pack, cf_mc_ver, cf_java, port, motd, online_mode, mark_ready=False)
                else:
                    with zipfile.ZipFile(tmp_pack, "r") as zf:
                        has_manifest = "manifest.json" in zf.namelist()
                    if has_manifest:
                        self._install_cf_manifest_from_zip(server_id, rt, sdir, tmp_pack, cf_key, port, motd, online_mode, mark_ready=False)
                    else:
                        self._finish_server_pack_zip(server_id, rt, sdir, tmp_pack, cf_mc_ver, cf_java, port, motd, online_mode, mark_ready=False)

                # Restore preserved player lists, icon, eula, and server.properties
                for fn, raw_b in preserved.items():
                    (sdir / fn).write_bytes(raw_b)
                _update_server_properties_port(sdir, port)

                if staged_mods_bak and staged_mods_bak.exists():
                    shutil.rmtree(staged_mods_bak, ignore_errors=True)

                db.update_server_fields(
                    server_id,
                    pack_source=src,
                    pack_id=pid,
                    pack_version_id=new_vid,
                    pack_version_name=new_vname,
                    install_state="ready",
                    install_error=None,
                )
                runtime_mgr.invalidate_size_cache(sdir)
                rt.append_line(f"[Sanourah] Modpack updated to {new_vname} and ready!")
            except Exception as exc:
                if staged_mods_bak and staged_mods_bak.exists():
                    try:
                        if (sdir / "mods").exists():
                            shutil.rmtree(sdir / "mods", ignore_errors=True)
                        os.replace(staged_mods_bak, sdir / "mods")
                    except Exception:
                        pass
                db.update_server_install(server_id, "error", str(exc))
                rt.append_line(f"[Sanourah] Modpack update failed: {exc}")
            finally:
                with rt.lock:
                    rt.maintenance_in_progress = False
                tmp_pack.unlink(missing_ok=True)

        threading.Thread(target=_worker, daemon=True).start()
        return self.get_server(server_id)

    # ---- Archived Logs Viewer & Cross-Archive Search ----

    def _safe_log_path(self, server_id: str, filename: str) -> Path:
        srv = self._require_server(server_id)
        safe = os.path.basename((filename or "").strip())
        if not safe or not (safe.endswith(".log") or safe.endswith(".log.gz")):
            raise ValueError("Invalid log filename (must end with .log or .log.gz).")
        logs_dir, _, _ = self._logs_dir_for_server(srv)
        if logs_dir.is_symlink():
            raise PermissionError("Logs directory cannot be a symlink.")
        logs_res = logs_dir.resolve()
        target = logs_dir / safe
        if (
            target.is_symlink()
            or not target.is_file()
            or target.resolve().parent != logs_res
        ):
            raise FileNotFoundError(f"Log file '{safe}' not found.")
        return target

    def list_archived_logs(self, server_id: str) -> list[dict[str, Any]]:
        srv = self._require_server(server_id)
        logs_dir, primary_name, _ = self._logs_dir_for_server(srv)
        if not logs_dir.is_dir() or logs_dir.is_symlink():
            return []
        files = [
            p
            for p in logs_dir.iterdir()
            if not p.is_symlink() and p.is_file() and (p.name.endswith(".log") or p.name.endswith(".log.gz"))
        ]
        files.sort(key=lambda p: (0 if p.name in (primary_name, "latest.log", "Pal.log") else 1, -p.stat().st_mtime))
        return [
            {
                "filename": f.name,
                "size_kb": round(f.stat().st_size / 1024.0, 1),
                "mtime": int(f.stat().st_mtime),
                "compressed": f.name.endswith(".gz"),
            }
            for f in files[:120]
        ]

    def get_archived_log_path(self, server_id: str, filename: str) -> Path:
        return self._safe_log_path(server_id, filename)

    def _iter_log_lines(self, path: Path, max_bytes: int = 32 * 1024 * 1024):
        if path.name.endswith(".gz"):
            fh = gzip.open(path, "rt", encoding="utf-8", errors="replace")
        else:
            fh = open(path, "rt", encoding="utf-8", errors="replace")
        read_bytes = 0
        idx = 0
        with fh:
            while True:
                chunk = fh.readline(65536)
                if not chunk:
                    break
                read_bytes += len(chunk)
                if read_bytes > max_bytes:
                    break
                idx += 1
                yield idx, chunk.rstrip("\r\n")

    @staticmethod
    def _matches_log_level(line: str, level: str) -> bool:
        lvl = (level or "").strip().lower()
        if not lvl:
            return True
        if lvl == "error":
            return any(t in line for t in ("ERROR", "FATAL", "Exception", "Caused by:", "[STDERR]"))
        if lvl == "warn":
            return "WARN" in line or "WARNING" in line
        if lvl == "chat":
            return any(t in line for t in ("joined the game", "left the game", "Player connected", "Player disconnected", "<"))
        return True

    def read_archived_log(
        self,
        server_id: str,
        filename: str,
        query: str = "",
        level: str = "",
        limit: int = 500,
        tail: bool = True,
    ) -> dict[str, Any]:
        target = self._safe_log_path(server_id, filename)
        lim = max(10, min(int(limit or 500), 2000))
        q_low = (query or "").strip().lower()
        total_lines = 0
        matched_count = 0
        out: deque[dict[str, Any]] | list[dict[str, Any]] = deque(maxlen=lim) if tail else []

        for lno, text in self._iter_log_lines(target):
            total_lines = lno
            if q_low and q_low not in text.lower():
                continue
            if not self._matches_log_level(text, level):
                continue
            matched_count += 1
            item = {"line_no": lno, "text": text}
            if tail:
                out.append(item)
            elif len(out) < lim:
                out.append(item)

        return {
            "filename": target.name,
            "total_lines": total_lines,
            "matched_count": matched_count,
            "lines": list(out),
        }

    def search_archived_logs(
        self,
        server_id: str,
        query: str = "",
        level: str = "",
        max_matches: int = 200,
    ) -> dict[str, Any]:
        q_low = (query or "").strip().lower()
        if not q_low and not level:
            raise ValueError("Enter a search query or select a log level filter.")
        cap = max(10, min(int(max_matches or 200), 500))
        files = self.list_archived_logs(server_id)[:40]
        matches: list[dict[str, Any]] = []
        searched_files = 0
        for finfo in files:
            fname = finfo["filename"]
            fpath = self._safe_log_path(server_id, fname)
            searched_files += 1
            try:
                for lno, text in self._iter_log_lines(fpath):
                    if q_low and q_low not in text.lower():
                        continue
                    if not self._matches_log_level(text, level):
                        continue
                    matches.append({"filename": fname, "line_no": lno, "text": text})
                    if len(matches) >= cap:
                        return {
                            "searched_files": searched_files,
                            "truncated": True,
                            "matches": matches,
                        }
            except Exception:
                continue
        return {
            "searched_files": searched_files,
            "truncated": False,
            "matches": matches,
        }

    def check_game_update(self, server_id: str) -> dict[str, Any]:
        srv = self._require_server(server_id)
        sw = (srv.get("software") or "").lower()
        if sw == "palworld":
            return self.check_palworld_updates(server_id)
        ad = games.get_adapter(sw)
        if not ad or not ad.capabilities.get("supports_updates"):
            return {"update_available": False, "note": f"Updates are managed manually for {sw}."}
        return ad.check_update(self.server_dir(server_id), srv)

    def apply_game_update(self, server_id: str, actor: str = "panel") -> dict[str, Any]:
        srv = self._require_server(server_id)
        sw = (srv.get("software") or "").lower()
        if sw == "palworld":
            return {"ok": True, "server": self.request_palworld_update(server_id, actor=actor)}
        ad = games.get_adapter(sw)
        if not ad or not ad.capabilities.get("supports_updates"):
            raise ValueError(f"In-place updates are not supported for {sw}.")
        rt = self._rt(server_id)
        with rt.lock:
            if (rt.proc is not None and rt.proc.poll() is None) or rt.starting_in_progress or rt.maintenance_in_progress:
                raise RuntimeError("Stop the server before updating.")
            rt.maintenance_in_progress = True
        try:
            res = ad.apply_update(self.server_dir(server_id), srv, rt.append_line)
            if res.get("version"):
                db.update_server_fields(server_id, mc_version=str(res["version"]))
            db.add_audit_log(actor, "server", f"Updated {ad.name} server '{srv['name']}' to {res.get('version', 'latest')}")
            return {"ok": True, **res, "server": self.get_server(server_id)}
        finally:
            with rt.lock:
                rt.maintenance_in_progress = False

    def save_server_as_template(
        self, server_id: str, name: str, description: str = "", actor: str = "panel"
    ) -> dict[str, Any]:
        srv = self._require_server(server_id)
        cfg_obj = {
            "memory_mb": int(srv["memory_mb"]),
            "java_major": int(srv["java_major"]),
            "jvm_args": srv.get("jvm_args") or "",
            "cpu_quota_pct": int(srv.get("cpu_quota_pct") or 0),
            "mem_limit_mb": int(srv.get("mem_limit_mb") or 0),
            "game_config": read_game_cfg(srv),
        }
        tpl = db.create_template(
            name=name,
            game_id=srv.get("game_id") or srv["software"],
            software=srv["software"],
            description=description,
            config_json=json.dumps(cfg_obj),
        )
        db.add_audit_log(actor, "server", f"Saved template '{tpl['name']}' from '{srv['name']}'")
        return tpl

    def create_server_from_template(
        self, template_id: int, overrides: dict[str, Any], actor: str = "panel"
    ) -> dict[str, Any]:
        tpl = db.get_template(template_id)
        if not tpl:
            raise FileNotFoundError("Server template not found.")
        tcfg = json.loads(tpl.get("config_json") or "{}")
        payload = {
            "name": str(overrides.get("name") or f"{tpl['name']}-srv"),
            "software": tpl["software"],
            "mc_version": str(overrides.get("mc_version") or "latest"),
            "port": int(overrides.get("port") or db.get_next_available_port()),
            "memory_mb": int(overrides.get("memory_mb") or tcfg.get("memory_mb") or 2048),
            "eula_accepted": bool(overrides.get("eula_accepted", True)),
            "game_config": tcfg.get("game_config") or {},
        }
        created = self.create_server(payload, actor=actor)
        upd: dict[str, Any] = {}
        if tcfg.get("jvm_args"):
            upd["jvm_args"] = tcfg["jvm_args"]
        if tcfg.get("cpu_quota_pct"):
            upd["cpu_quota_pct"] = int(tcfg["cpu_quota_pct"])
        if tcfg.get("mem_limit_mb"):
            upd["mem_limit_mb"] = int(tcfg["mem_limit_mb"])
        if upd:
            db.update_server_fields(created["id"], **upd)
        return self.get_server(created["id"])
