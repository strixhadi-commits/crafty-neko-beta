"""Minecraft versions, Purpur/Paper/Fabric/NeoForge/Forge/Vanilla, SLP ping, Modrinth & CurseForge API."""

from __future__ import annotations

import base64
import json
import os
import re
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import runtime_mgr

USER_AGENT = "CraftyNeko/1.09 (+https://localhost)"
CACHE_TTL_SECONDS = 600
CURSEFORGE_API_BASE = "https://api.curseforge.com/v1"
CURSEFORGE_MC_GAME_ID = 432
_MAVEN_VER_RE = re.compile(r"^[A-Za-z0-9._+\-]{1,64}$")

MODRINTH_PROJECT_TYPES = (
    "mod",
    "resourcepack",
    "datapack",
    "shader",
    "modpack",
    "plugin",
    "minecraft_java_server",
)
MODRINTH_SORTS = ("relevance", "downloads", "follows", "newest", "updated")

_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, Any]] = {}


def _fetch_json(
    url: str,
    timeout: int = 15,
    use_cache: bool = True,
    headers: dict[str, str] | None = None,
) -> Any:
    now = time.time()
    if use_cache:
        with _CACHE_LOCK:
            entry = _CACHE.get(url)
            if entry and (now - entry[0]) < CACHE_TTL_SECONDS:
                return entry[1]

    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    try:
        with runtime_mgr.safe_urlopen(req, timeout=timeout, allow_private=False, require_https=True) as resp:
            data = json.loads(resp.read(10 * 1024 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read(300).decode("utf-8", errors="ignore")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error fetching {url}: {exc.reason}") from exc

    if use_cache:
        with _CACHE_LOCK:
            _CACHE[url] = (now, data)
            while len(_CACHE) > 256:
                _CACHE.pop(next(iter(_CACHE)))
    return data


# ---- Minecraft Server List Ping (SLP) over TCP (Pure Stdlib) ----

def _encode_varint(val: int) -> bytes:
    out = bytearray()
    val &= 0xFFFFFFFF
    while True:
        byte = val & 0x7F
        val >>= 7
        if val:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            break
    return bytes(out)


def _read_varint(sock: socket.socket, deadline: float | None = None) -> int:
    num = 0
    for i in range(5):
        if deadline is not None:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError("SLP read timed out")
            sock.settimeout(max(0.05, rem))
        b = sock.recv(1)
        if not b:
            raise EOFError("Socket closed while reading VarInt")
        val = b[0]
        num |= (val & 0x7F) << (7 * i)
        if not (val & 0x80):
            return num
    raise ValueError("VarInt too big")


def _recv_exact(sock: socket.socket, n: int, deadline: float | None = None) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        if deadline is not None:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError("SLP payload timed out")
            sock.settimeout(max(0.05, rem))
        chunk = sock.recv(min(65536, n - len(buf)))
        if not chunk:
            raise EOFError("Socket closed early")
        buf.extend(chunk)
    return bytes(buf)


def ping_mc_server(host: str = "127.0.0.1", port: int = 25565, timeout: float = 1.2) -> dict[str, Any] | None:
    """Query a local/remote Minecraft Java server using Server List Ping (SLP)."""
    try:
        t0 = time.monotonic()
        deadline = t0 + max(0.2, float(timeout))
        with socket.create_connection((host, int(port)), timeout=timeout) as sock:
            sock.settimeout(timeout)
            host_b = host.encode("utf-8")
            handshake = (
                b"\x00"
                + _encode_varint(767)
                + _encode_varint(len(host_b))
                + host_b
                + struct.pack(">H", int(port))
                + _encode_varint(1)
            )
            sock.sendall(_encode_varint(len(handshake)) + handshake)
            # Status request packet (length=1, packet_id=0)
            sock.sendall(b"\x01\x00")

            _pkt_len = _read_varint(sock, deadline=deadline)
            pkt_id = _read_varint(sock, deadline=deadline)
            if pkt_id != 0:
                return None
            json_len = _read_varint(sock, deadline=deadline)
            if json_len <= 0 or json_len > 262144:
                return None
            payload = _recv_exact(sock, json_len, deadline=deadline)
            latency_ms = round((time.monotonic() - t0) * 1000.0, 1)

        data = json.loads(payload.decode("utf-8", errors="replace"))
        players_obj = data.get("players") or {}
        sample = [
            str(p.get("name", "")).strip()
            for p in (players_obj.get("sample") or [])
            if isinstance(p, dict) and p.get("name")
        ]
        desc = data.get("description")
        if isinstance(desc, dict):
            motd = desc.get("text") or ""
            if not motd and isinstance(desc.get("extra"), list):
                motd = "".join(
                    x.get("text", "") if isinstance(x, dict) else str(x)
                    for x in desc["extra"]
                )
        else:
            motd = str(desc or "")
        return {
            "online": int(players_obj.get("online", 0) or 0),
            "max": int(players_obj.get("max", 0) or 0),
            "sample": sample,
            "version": (data.get("version") or {}).get("name", ""),
            "motd": motd.strip(),
            "latency_ms": latency_ms,
        }
    except Exception:
        return None


_RAKNET_MAGIC = bytes.fromhex("00ffff00fefefefefdfdfdfd12345678")


def ping_bedrock_server(
    host: str = "127.0.0.1", port: int = 19132, timeout: float = 0.8
) -> dict[str, Any] | None:
    """Query a Minecraft Bedrock server via UDP RakNet Unconnected Ping."""
    try:
        t0 = time.monotonic()
        ping_pkt = b"\x01" + struct.pack(">Q", int(time.time() * 1000)) + _RAKNET_MAGIC + (b"\x00" * 8)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(ping_pkt, (host, int(port)))
            data, _ = sock.recvfrom(2048)
        latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
        if len(data) < 35 or data[0] != 0x1C:
            return None
        str_len = struct.unpack(">H", data[33:35])[0]
        raw_info = data[35 : 35 + str_len].decode("utf-8", errors="replace")
        parts = raw_info.split(";")
        if len(parts) < 6 or parts[0] not in ("MCPE", "MCEE"):
            return None
        return {
            "online": int(parts[4] or 0),
            "max": int(parts[5] or 0),
            "sample": [],
            "version": parts[3] if len(parts) > 3 else "",
            "motd": parts[1] if len(parts) > 1 else "",
            "latency_ms": latency_ms,
        }
    except Exception:
        return None


def _get_mojang_manifest() -> dict[str, Any]:
    return _fetch_json("https://piston-meta.mojang.com/mc/game/version_manifest_v2.json")


def _fallback_java_major(mc_version: str) -> int:
    clean = mc_version.split("-")[0].strip()
    parts = []
    for part in clean.split("."):
        try:
            parts.append(int(part))
        except ValueError:
            parts.append(0)
    if parts and parts[0] >= 26:
        return 25
    if len(parts) >= 2 and parts[0] == 1:
        minor = parts[1]
        patch = parts[2] if len(parts) >= 3 else 0
        if minor >= 21 or (minor == 20 and patch >= 5):
            return 21
        if minor >= 17:
            return 17
        return 8
    return 21


def get_required_java_major(mc_version: str, software: str = "") -> int:
    """Resolve the required Java major version for a Minecraft release (cached)."""
    sw = (software or "").strip().lower()
    if sw in ("bedrock", "palworld"):
        return 0
    if sw == "velocity":
        return 21
    clean = (mc_version or "").strip()
    if not clean or clean == "custom":
        return 21
    cache_key = f"java_major:{clean}"
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(cache_key)
        if hit and (now - hit[0]) < CACHE_TTL_SECONDS * 6:
            return int(hit[1])

    major = _fallback_java_major(clean)
    try:
        manifest = _get_mojang_manifest()
        for entry in manifest.get("versions", []):
            if entry.get("id") == clean:
                ver_json = _fetch_json(entry["url"])
                jm = ver_json.get("javaVersion", {}).get("majorVersion")
                if isinstance(jm, int) and jm > 0:
                    major = jm
                break
    except Exception:
        pass

    with _CACHE_LOCK:
        _CACHE[cache_key] = (now, major)
    return major


def _neoforge_to_mc(nf_ver: str) -> str | None:
    core = nf_ver.split("-", 1)[0]
    parts = core.split(".")
    if len(parts) < 3:
        return None
    try:
        major = int(parts[0])
        minor = int(parts[1])
        patch = int(parts[2])
    except ValueError:
        return None

    if major >= 26:
        if len(parts) >= 4 and patch == 0:
            return f"{major}.{minor}"
        return f"{major}.{minor}.{patch}" if len(parts) >= 4 else f"{major}.{minor}"

    if 20 <= major <= 25:
        if minor == 0:
            return f"1.{major}"
        return f"1.{major}.{minor}"
    return None


def _get_neoforge_index() -> dict[str, list[str]]:
    data = _fetch_json(
        "https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge"
    )
    by_mc: dict[str, list[str]] = {}
    for nf_ver in data.get("versions", []):
        mc_ver = _neoforge_to_mc(nf_ver)
        if mc_ver:
            by_mc.setdefault(mc_ver, []).append(nf_ver)
    return by_mc


def _get_forge_promos() -> dict[str, str]:
    data = _fetch_json(
        "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json"
    )
    return data.get("promos", {})


def _get_bedrock_links() -> dict[str, str]:
    data = _fetch_json(
        "https://net-secondary.web.minecraft-services.net/api/v1.0/download/links",
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
            "Accept": "application/json",
        },
    )
    want_rel = "serverBedrockWindows" if os.name == "nt" else "serverBedrockLinux"
    want_pre = "serverBedrockPreviewWindows" if os.name == "nt" else "serverBedrockPreviewLinux"
    out: dict[str, str] = {}
    for item in (data.get("result") or {}).get("links") or []:
        dt = item.get("downloadType")
        url = item.get("downloadUrl") or ""
        if dt == want_rel and url:
            out["release_url"] = url
            m = re.search(r"bedrock-server-([0-9.]+)\.zip", url)
            out["release_ver"] = m.group(1) if m else "latest"
        elif dt == want_pre and url:
            out["preview_url"] = url
            m = re.search(r"bedrock-server-([0-9.]+)\.zip", url)
            out["preview_ver"] = f"{m.group(1)}-preview" if m else "preview"
    return out


def list_versions(software: str) -> list[str]:
    """Return up to 40 stable Minecraft versions for the given software."""
    sw = software.lower().strip()
    if sw == "vanilla":
        manifest = _get_mojang_manifest()
        return [
            v["id"]
            for v in manifest.get("versions", [])
            if v.get("type") == "release"
        ][:40]

    if sw == "paper":
        data = _fetch_json("https://fill.papermc.io/v3/projects/paper")
        versions_dict = data.get("versions", {})
        result: list[str] = []
        seen: set[str] = set()
        for group_versions in versions_dict.values():
            if not isinstance(group_versions, list):
                continue
            for v in group_versions:
                if not isinstance(v, str) or v in seen:
                    continue
                low = v.lower()
                if "-rc-" in low or "-pre" in low or "snapshot" in low:
                    continue
                seen.add(v)
                result.append(v)
        return result[:40]

    if sw == "purpur":
        data = _fetch_json("https://api.purpurmc.org/v2/purpur")
        vers = [v for v in (data.get("versions") or []) if isinstance(v, str)]
        return list(reversed(vers))[:40]

    if sw == "fabric":
        data = _fetch_json("https://meta.fabricmc.net/v2/versions/game")
        return [
            x["version"]
            for x in data
            if isinstance(x, dict) and x.get("stable") is True
        ][:40]

    if sw == "neoforge":
        by_mc = _get_neoforge_index()
        manifest = _get_mojang_manifest()
        ordered = [
            v["id"]
            for v in manifest.get("versions", [])
            if v.get("type") == "release" and v["id"] in by_mc
        ]
        for mc_v in reversed(list(by_mc.keys())):
            if mc_v not in ordered:
                ordered.append(mc_v)
        return ordered[:40]

    if sw == "forge":
        promos = _get_forge_promos()
        available = {
            k.rsplit("-", 1)[0]
            for k in promos
            if k.endswith("-recommended") or k.endswith("-latest")
        }
        manifest = _get_mojang_manifest()
        return [
            v["id"]
            for v in manifest.get("versions", [])
            if v.get("type") == "release" and v["id"] in available
        ][:40]

    if sw == "velocity":
        data = _fetch_json("https://fill.papermc.io/v3/projects/velocity")
        versions_dict = data.get("versions", {})
        result: list[str] = []
        seen: set[str] = set()
        if isinstance(versions_dict, dict):
            for grp in versions_dict.values():
                if isinstance(grp, list):
                    for v in grp:
                        if isinstance(v, str) and v not in seen:
                            seen.add(v)
                            result.append(v)
        elif isinstance(versions_dict, list):
            result = [str(v) for v in versions_dict]
        return result[:40]

    if sw == "bedrock":
        links = _get_bedrock_links()
        vers: list[str] = []
        if links.get("release_ver"):
            vers.append(links["release_ver"])
        if links.get("preview_ver"):
            vers.append(links["preview_ver"])
        return vers or ["latest"]

    if sw == "palworld":
        return ["latest"]

    raise ValueError(f"Unsupported server software: {software}")


def resolve_neoforge_installer(
    mc_version: str, exact_loader_ver: str | None = None
) -> tuple[str, str, int]:
    java_major = get_required_java_major(mc_version)
    if exact_loader_ver:
        nf_ver = exact_loader_ver.strip()
    else:
        by_mc = _get_neoforge_index()
        candidates = by_mc.get(mc_version, [])
        if not candidates:
            raise ValueError(f"No NeoForge builds found for Minecraft {mc_version}.")
        stable = [v for v in candidates if "-beta" not in v and "-alpha" not in v]
        nf_ver = (stable or candidates)[-1]

    if not _MAVEN_VER_RE.fullmatch(nf_ver):
        raise ValueError("Invalid NeoForge loader version format.")
    url = f"https://maven.neoforged.net/releases/net/neoforged/neoforge/{nf_ver}/neoforge-{nf_ver}-installer.jar"
    return url, nf_ver, java_major


def resolve_forge_installer(
    mc_version: str, exact_loader_ver: str | None = None
) -> tuple[str, str, int]:
    java_major = get_required_java_major(mc_version)
    if exact_loader_ver:
        fver = exact_loader_ver.strip()
    else:
        promos = _get_forge_promos()
        fver = promos.get(f"{mc_version}-recommended") or promos.get(f"{mc_version}-latest")
        if not fver:
            raise ValueError(f"No Forge builds found for Minecraft {mc_version}.")

    if not _MAVEN_VER_RE.fullmatch(mc_version) or not _MAVEN_VER_RE.fullmatch(fver):
        raise ValueError("Invalid Forge version format.")
    full_ver = f"{mc_version}-{fver}"
    url = f"https://maven.minecraftforge.net/net/minecraftforge/forge/{full_ver}/forge-{full_ver}-installer.jar"
    return url, fver, java_major


def resolve_fabric_jar_url(
    mc_version: str, exact_loader_ver: str | None = None
) -> tuple[str, str, int]:
    java_major = get_required_java_major(mc_version)
    loaders = _fetch_json("https://meta.fabricmc.net/v2/versions/loader")
    installers = _fetch_json("https://meta.fabricmc.net/v2/versions/installer")
    if not loaders or not installers:
        raise RuntimeError("Failed to retrieve Fabric loader or installer versions.")

    if exact_loader_ver:
        loader_ver = exact_loader_ver.strip()
    else:
        stable_loaders = [x for x in loaders if x.get("stable")]
        loader_ver = (stable_loaders[0] if stable_loaders else loaders[0])["version"]

    stable_inst = [x for x in installers if x.get("stable")]
    installer_ver = (stable_inst[0] if stable_inst else installers[0])["version"]

    enc_mc = urllib.parse.quote(mc_version, safe="")
    enc_ld = urllib.parse.quote(loader_ver, safe="")
    enc_in = urllib.parse.quote(installer_ver, safe="")
    url = f"https://meta.fabricmc.net/v2/versions/loader/{enc_mc}/{enc_ld}/{enc_in}/server/jar"
    return url, loader_ver, java_major


def resolve_server_download(software: str, mc_version: str) -> tuple[str, int]:
    sw = software.lower().strip()
    java_major = get_required_java_major(mc_version)

    if sw == "vanilla":
        manifest = _get_mojang_manifest()
        entry = next(
            (v for v in manifest.get("versions", []) if v.get("id") == mc_version),
            None,
        )
        if not entry:
            raise ValueError(f"Vanilla version '{mc_version}' not found.")
        ver_json = _fetch_json(entry["url"])
        dl = ver_json.get("downloads", {}).get("server", {})
        url = dl.get("url")
        if not url:
            raise RuntimeError(f"No server JAR download available for Vanilla {mc_version}.")
        jv = ver_json.get("javaVersion", {}).get("majorVersion")
        if isinstance(jv, int) and jv > 0:
            java_major = jv
        return url, java_major

    if sw == "paper":
        encoded_ver = urllib.parse.quote(mc_version, safe="")
        builds = _fetch_json(
            f"https://fill.papermc.io/v3/projects/paper/versions/{encoded_ver}/builds"
        )
        if not isinstance(builds, list) or not builds:
            raise ValueError(f"No Paper builds found for Minecraft {mc_version}.")
        stable = [
            b
            for b in builds
            if b.get("channel") == "STABLE"
            and b.get("downloads", {}).get("server:default", {}).get("url")
        ]
        candidates = stable or [
            b
            for b in builds
            if b.get("downloads", {}).get("server:default", {}).get("url")
        ]
        if not candidates:
            raise RuntimeError(f"Paper {mc_version} has no server:default download.")
        best = max(candidates, key=lambda b: int(b.get("id", 0)))
        return best["downloads"]["server:default"]["url"], java_major

    if sw == "purpur":
        encoded_ver = urllib.parse.quote(mc_version, safe="")
        meta = _fetch_json(f"https://api.purpurmc.org/v2/purpur/{encoded_ver}")
        latest = (meta.get("builds") or {}).get("latest")
        if not latest:
            raise ValueError(f"No Purpur builds found for Minecraft {mc_version}.")
        url = f"https://api.purpurmc.org/v2/purpur/{encoded_ver}/{urllib.parse.quote(str(latest), safe='')}/download"
        return url, java_major

    if sw == "fabric":
        url, _, jv = resolve_fabric_jar_url(mc_version)
        return url, jv

    if sw == "neoforge":
        url, _, jv = resolve_neoforge_installer(mc_version)
        return url, jv

    if sw == "forge":
        url, _, jv = resolve_forge_installer(mc_version)
        return url, jv

    if sw == "velocity":
        encoded_ver = urllib.parse.quote(mc_version, safe="")
        builds = _fetch_json(
            f"https://fill.papermc.io/v3/projects/velocity/versions/{encoded_ver}/builds"
        )
        if not isinstance(builds, list) or not builds:
            raise ValueError(f"No Velocity builds found for version {mc_version}.")
        stable = [
            b
            for b in builds
            if b.get("channel") == "STABLE"
            and b.get("downloads", {}).get("server:default", {}).get("url")
        ]
        candidates = stable or [
            b
            for b in builds
            if b.get("downloads", {}).get("server:default", {}).get("url")
        ]
        if not candidates:
            raise RuntimeError(f"Velocity {mc_version} has no downloadable JAR.")
        best = max(candidates, key=lambda b: int(b.get("id", 0)))
        return best["downloads"]["server:default"]["url"], 21

    if sw == "bedrock":
        links = _get_bedrock_links()
        is_preview = "preview" in (mc_version or "").lower()
        url = (links.get("preview_url") if is_preview else links.get("release_url")) or links.get("release_url")
        if not url:
            raise RuntimeError("Official Bedrock server download URL not found.")
        return url, 0

    raise ValueError(f"Unsupported server software: {software}")


# ---- Full Modrinth Website-Grade Tags, Search & Versions ----

def get_modrinth_tags() -> dict[str, Any]:
    """Return Modrinth categories, loaders, and release game_versions (cached)."""
    cats = _fetch_json("https://api.modrinth.com/v2/tag/category")
    loaders = _fetch_json("https://api.modrinth.com/v2/tag/loader")
    gvers = _fetch_json("https://api.modrinth.com/v2/tag/game_version")
    return {
        "categories": [
            {
                "name": c.get("name", ""),
                "project_type": c.get("project_type", ""),
                "header": c.get("header", ""),
            }
            for c in cats
        ],
        "loaders": [
            {
                "name": ld.get("name", ""),
                "supported_project_types": ld.get("supported_project_types", []),
            }
            for ld in loaders
        ],
        "game_versions": [
            g["version"]
            for g in gvers
            if g.get("version_type") == "release"
        ][:60],
        "project_types": list(MODRINTH_PROJECT_TYPES),
    }


def search_modrinth_catalog(
    query: str = "",
    project_type: str = "mod",
    mc_version: str = "",
    loaders: list[str] | None = None,
    categories: list[str] | None = None,
    environment: str = "",
    open_source: bool = False,
    sort: str = "downloads",
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    """Full Modrinth search supporting all 7 project types, loaders, categories, environment & sort."""
    ptype = project_type.strip().lower()
    if ptype and ptype not in MODRINTH_PROJECT_TYPES:
        raise ValueError(f"Unsupported Modrinth project_type: {ptype}")

    facets: list[list[str]] = []
    if ptype:
        facets.append([f"project_type:{ptype}"])

    clean_loaders = [ld.strip().lower() for ld in (loaders or []) if ld and ld.strip()]
    if clean_loaders:
        facets.append([f"categories:{ld}" for ld in clean_loaders])

    clean_cats = [c.strip().lower() for c in (categories or []) if c and c.strip()]
    for cat in clean_cats:
        facets.append([f"categories:{cat}"])

    if mc_version and mc_version != "custom":
        facets.append([f"versions:{mc_version.strip()}"])

    env = environment.strip().lower()
    if env == "server":
        facets.append(["server_side:required", "server_side:optional"])
    elif env == "client":
        facets.append(["client_side:required", "client_side:optional"])
    elif env == "server_required":
        facets.append(["server_side:required"])
    elif env == "client_required":
        facets.append(["client_side:required"])
    elif env == "both":
        facets.append(["client_side:required", "client_side:optional"])
        facets.append(["server_side:required", "server_side:optional"])

    if open_source:
        facets.append(["open_source:true"])

    sort_key = sort.strip().lower()
    if sort_key not in MODRINTH_SORTS:
        sort_key = "downloads"

    params = urllib.parse.urlencode(
        {
            "query": query.strip(),
            "facets": json.dumps(facets),
            "index": sort_key,
            "limit": max(1, min(int(limit), 30)),
            "offset": max(0, int(offset)),
        }
    )
    data = _fetch_json(f"https://api.modrinth.com/v2/search?{params}", use_cache=False)
    hits = [
        {
            "project_id": hit.get("project_id", ""),
            "slug": hit.get("slug", ""),
            "title": hit.get("title", ""),
            "description": hit.get("description", ""),
            "author": hit.get("author", ""),
            "downloads": hit.get("downloads", 0),
            "follows": hit.get("follows", 0),
            "icon_url": hit.get("icon_url", ""),
            "featured_gallery": hit.get("featured_gallery") or "",
            "gallery": (hit.get("gallery") or [])[:6],
            "project_type": hit.get("project_type", ""),
            "categories": hit.get("categories", []),
            "client_side": hit.get("client_side", ""),
            "server_side": hit.get("server_side", ""),
            "versions": hit.get("versions", [])[-5:],
            "date_modified": hit.get("date_modified", ""),
            "url": f"https://modrinth.com/{hit.get('project_type', 'mod').replace('minecraft_java_server', 'server')}/{hit.get('slug', '')}",
        }
        for hit in data.get("hits", [])
    ]
    return {
        "hits": hits,
        "total_hits": int(data.get("total_hits", len(hits))),
        "offset": int(data.get("offset", offset)),
        "limit": int(data.get("limit", limit)),
    }


def get_modrinth_project_versions(
    project_id: str,
    loaders: list[str] | None = None,
    mc_version: str = "",
) -> list[dict[str, Any]]:
    """Return versions for any Modrinth project with primary file URL, deps & metadata."""
    enc_pid = urllib.parse.quote(project_id.strip(), safe="")
    q: dict[str, str] = {}
    clean_loaders = [ld.strip().lower() for ld in (loaders or []) if ld and ld.strip()]
    if clean_loaders:
        q["loaders"] = json.dumps(clean_loaders)
    if mc_version and mc_version != "custom":
        q["game_versions"] = json.dumps([mc_version.strip()])
    url = f"https://api.modrinth.com/v2/project/{enc_pid}/version"
    if q:
        url += "?" + urllib.parse.urlencode(q)
    versions = _fetch_json(url, use_cache=False)
    out = []
    for v in versions[:30]:
        files = v.get("files", [])
        if not files:
            continue
        primary = next((f for f in files if f.get("primary")), files[0])
        deps = [
            {
                "project_id": d.get("project_id", ""),
                "dependency_type": d.get("dependency_type", ""),
            }
            for d in (v.get("dependencies") or [])
            if d.get("project_id") and d.get("dependency_type") in ("required", "optional")
        ]
        out.append(
            {
                "id": v.get("id", ""),
                "name": v.get("name", ""),
                "version_number": v.get("version_number", ""),
                "version_type": v.get("version_type", "release"),
                "game_versions": v.get("game_versions", []),
                "loaders": v.get("loaders", []),
                "date_published": v.get("date_published", ""),
                "url": primary.get("url", ""),
                "filename": primary.get("filename", ""),
                "size": int(primary.get("size", 0) or 0),
                "dependencies": deps,
            }
        )
    return out


def search_modrinth(
    query: str,
    software: str,
    mc_version: str,
    limit: int = 20,
    offset: int = 0,
    sort: str = "downloads",
    category: str = "",
    environment: str = "",
) -> list[dict[str, Any]]:
    """Search Modrinth scoped to a server's software & version."""
    sw = software.lower().strip()
    if sw in ("fabric", "neoforge", "forge"):
        ptype = "mod"
        loaders = [sw]
    elif sw in ("paper", "purpur"):
        ptype = "plugin"
        loaders = ["purpur", "paper", "spigot", "bukkit"] if sw == "purpur" else ["paper", "spigot", "bukkit"]
    elif sw == "velocity":
        ptype = "plugin"
        loaders = ["velocity"]
    else:
        return []
    cats = [category] if category.strip() else []
    res = search_modrinth_catalog(
        query=query,
        project_type=ptype,
        mc_version="" if sw == "velocity" else mc_version,
        loaders=loaders,
        categories=cats,
        environment=environment,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return res["hits"]


def get_modrinth_download_with_deps(
    project_id: str,
    software: str,
    mc_version: str,
    version_id: str = "",
    project_type: str = "",
) -> tuple[str, str, int, list[str]]:
    """Return (download_url, filename, size_bytes, required_dep_project_ids) for a Modrinth project."""
    sw = software.lower().strip()
    ptype = project_type.lower().strip()
    loaders: list[str] = []
    if ptype == "datapack":
        loaders = ["datapack"]
    elif ptype in ("resourcepack", "shader"):
        loaders = []
    elif sw in ("fabric", "neoforge", "forge"):
        loaders = [sw]
    elif sw in ("paper", "purpur"):
        loaders = ["purpur", "paper", "spigot", "bukkit"] if sw == "purpur" else ["paper", "spigot", "bukkit"]
    elif sw == "velocity":
        loaders = ["velocity"]

    if version_id:
        versions = get_modrinth_project_versions(project_id)
        chosen = next((v for v in versions if v["id"] == version_id), None)
        if not chosen:
            raise ValueError("Selected Modrinth version not found.")
    else:
        versions = get_modrinth_project_versions(
            project_id,
            loaders=loaders,
            mc_version="" if (ptype in ("resourcepack", "shader") or sw == "velocity") else mc_version,
        )
        if not versions and loaders:
            versions = get_modrinth_project_versions(project_id, loaders=loaders)
        if not versions:
            raise ValueError(f"No compatible release found for Minecraft {mc_version}.")
        chosen = versions[0]

    req_deps = [
        d["project_id"]
        for d in (chosen.get("dependencies") or [])
        if d.get("dependency_type") == "required" and d.get("project_id")
    ]
    return chosen["url"], chosen["filename"], chosen["size"], req_deps


def get_modrinth_download(
    project_id: str,
    software: str,
    mc_version: str,
    version_id: str = "",
    project_type: str = "",
) -> tuple[str, str, int]:
    """Return (download_url, filename, size_bytes) for Modrinth project download."""
    url, fn, sz, _ = get_modrinth_download_with_deps(
        project_id, software, mc_version, version_id=version_id, project_type=project_type
    )
    return url, fn, sz


def check_modrinth_hash_updates(
    sha1_hashes: list[str],
    software: str,
    mc_version: str,
) -> dict[str, dict[str, Any]]:
    """Batch-check installed addon SHA-1 hashes against Modrinth's update API."""
    clean_hashes = [h.strip().lower() for h in sha1_hashes if h and len(h.strip()) == 40]
    if not clean_hashes:
        return {}
    sw = software.lower().strip()
    if sw in ("fabric", "neoforge", "forge"):
        loaders = [sw]
    elif sw == "purpur":
        loaders = ["purpur", "paper", "spigot", "bukkit"]
    elif sw == "paper":
        loaders = ["paper", "spigot", "bukkit"]
    elif sw == "velocity":
        loaders = ["velocity"]
    else:
        loaders = ["fabric", "neoforge", "forge"]

    updates: dict[str, dict[str, Any]] = {}
    for idx in range(0, len(clean_hashes), 150):
        batch = clean_hashes[idx : idx + 150]
        payload: dict[str, Any] = {
            "hashes": batch,
            "algorithm": "sha1",
            "loaders": loaders,
            "game_versions": (
                [mc_version] if mc_version and mc_version != "custom" and sw != "velocity" else []
            ),
        }
        req = urllib.request.Request(
            "https://api.modrinth.com/v2/version_files/update",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
            method="POST",
        )
        try:
            with runtime_mgr.safe_urlopen(req, timeout=20, allow_private=False, require_https=True) as resp:
                data = json.loads(resp.read(5 * 1024 * 1024).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read(250).decode("utf-8", errors="ignore")
            raise RuntimeError(f"Modrinth update check failed (HTTP {exc.code}): {body}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Network error contacting Modrinth: {exc.reason}") from exc

        if not isinstance(data, dict):
            continue
        for old_hash, ver in data.items():
            if not isinstance(ver, dict):
                continue
            files = ver.get("files") or []
            if not files:
                continue
            primary = next((f for f in files if f.get("primary")), files[0])
            new_sha1 = ((primary.get("hashes") or {}).get("sha1") or "").lower()
            if new_sha1 and new_sha1 == old_hash.lower():
                continue  # Already up-to-date
            updates[old_hash.lower()] = {
                "project_id": ver.get("project_id", ""),
                "version_id": ver.get("id", ""),
                "version_number": ver.get("version_number", ""),
                "filename": primary.get("filename", ""),
                "url": primary.get("url", ""),
                "size": int(primary.get("size", 0) or 0),
            }
    return updates


def upload_to_mclogs(content: str) -> dict[str, Any]:
    """Upload a server log or crash report to https://api.mclo.gs/1/log (free, auto-redacts IPs)."""
    text = (content or "").strip()
    if not text:
        raise ValueError("Log content is empty.")
    # mclo.gs recommends under ~10MB; trim to last 25,000 lines and 4MB safely
    if len(text) > 4 * 1024 * 1024:
        text = text[-(4 * 1024 * 1024) :]
    lines = text.splitlines()
    if len(lines) > 25000:
        text = "\n".join(lines[-25000:])
    body = urllib.parse.urlencode({"content": text}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.mclo.gs/1/log",
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with runtime_mgr.safe_urlopen(req, timeout=20, allow_private=False, require_https=True) as resp:
            data = json.loads(resp.read(512 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err = exc.read(250).decode("utf-8", errors="ignore")
        raise RuntimeError(f"mclo.gs upload failed (HTTP {exc.code}): {err}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach mclo.gs: {exc.reason}") from exc
    if not data.get("success") or not data.get("url"):
        raise RuntimeError(data.get("error") or "mclo.gs did not return a share link.")
    return {"id": data.get("id", ""), "url": data["url"], "raw": data.get("raw", "")}


def search_modrinth_modpacks(
    query: str = "",
    loader: str = "",
    mc_version: str = "",
    limit: int = 20,
    offset: int = 0,
    sort: str = "downloads",
) -> list[dict[str, Any]]:
    loaders = [loader] if loader.strip() else []
    res = search_modrinth_catalog(
        query=query,
        project_type="modpack",
        mc_version=mc_version,
        loaders=loaders,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return res["hits"]


def get_modrinth_pack_versions(project_id: str) -> list[dict[str, Any]]:
    versions = get_modrinth_project_versions(project_id)
    return [v for v in versions if v.get("filename", "").endswith(".mrpack")]


# ---- CurseForge Official API v1 ----

def _cf_loader_id(loader: str) -> int | None:
    return {
        "forge": 1,
        "fabric": 4,
        "neoforge": 6,
    }.get(loader.lower().strip())


def _fetch_cf_json(path: str, api_key: str, params: dict[str, Any] | None = None) -> Any:
    key = api_key.strip()
    if not key:
        raise ValueError(
            "CurseForge API key is not configured. Add your key in Settings first."
        )
    url = f"{CURSEFORGE_API_BASE}{path}"
    if params:
        clean_params = {k: v for k, v in params.items() if v is not None and v != ""}
        if clean_params:
            url += "?" + urllib.parse.urlencode(clean_params)
    try:
        return _fetch_json(
            url,
            timeout=15,
            use_cache=False,
            headers={"x-api-key": key},
        )
    except RuntimeError as exc:
        msg = str(exc)
        if "HTTP 403" in msg:
            raise PermissionError("CurseForge rejected the API key (HTTP 403). Check your key in Settings.") from exc
        raise


def test_curseforge_key(api_key: str) -> bool:
    data = _fetch_cf_json(f"/games/{CURSEFORGE_MC_GAME_ID}", api_key)
    return bool(data and data.get("data", {}).get("id") == CURSEFORGE_MC_GAME_ID)


def get_curseforge_tags(api_key: str) -> dict[str, Any]:
    """Return CurseForge classes, child categories, and release game versions (cached)."""
    cache_key = "cf:tags"
    now = time.time()
    with _CACHE_LOCK:
        entry = _CACHE.get(cache_key)
        if entry and (now - entry[0]) < CACHE_TTL_SECONDS:
            return entry[1]

    resp = _fetch_cf_json("/categories", api_key, {"gameId": CURSEFORGE_MC_GAME_ID})
    raw_cats = resp.get("data", [])
    preferred_order = [4471, 6, 12, 6552, 6945, 5, 17]
    class_map = {
        c["id"]: {"id": c["id"], "name": c.get("name", ""), "slug": c.get("slug", "")}
        for c in raw_cats
        if c.get("isClass") and c.get("id") in preferred_order
    }
    classes = [class_map[cid] for cid in preferred_order if cid in class_map]
    categories = sorted(
        [
            {
                "id": c["id"],
                "classId": c.get("classId"),
                "class_id": c.get("classId"),
                "name": c.get("name", ""),
            }
            for c in raw_cats
            if not c.get("isClass") and c.get("classId") in class_map
        ],
        key=lambda x: x["name"].lower(),
    )
    manifest = _get_mojang_manifest()
    game_versions = [
        v["id"]
        for v in manifest.get("versions", [])
        if v.get("type") == "release"
    ][:60]

    result = {
        "classes": classes,
        "categories": categories,
        "game_versions": game_versions,
    }
    with _CACHE_LOCK:
        _CACHE[cache_key] = (now, result)
    return result


def search_curseforge_catalog(
    api_key: str,
    query: str = "",
    class_id: int = 4471,
    mc_version: str = "",
    loader: str = "",
    category_id: int = 0,
    sort_field: int = 2,
    limit: int = 20,
    index: int = 0,
) -> dict[str, Any]:
    """Full CurseForge search with pagination, categories, sorting, and screenshots."""
    allowed_sorts = (1, 2, 3, 4, 6)
    sf = int(sort_field) if int(sort_field) in allowed_sorts else 2
    lim = max(1, min(int(limit), 30))
    idx = max(0, int(index))
    params: dict[str, Any] = {
        "gameId": CURSEFORGE_MC_GAME_ID,
        "classId": int(class_id),
        "sortField": sf,
        "sortOrder": "asc" if sf == 4 else "desc",
        "pageSize": lim,
        "index": idx,
    }
    if query.strip():
        params["searchFilter"] = query.strip()
    if mc_version and mc_version != "custom":
        params["gameVersion"] = mc_version.strip()
    if int(category_id or 0) > 0:
        params["categoryId"] = int(category_id)
    lid = _cf_loader_id(loader) if loader else None
    if lid:
        params["modLoaderType"] = lid

    resp = _fetch_cf_json("/mods/search", api_key, params)
    results = []
    for item in resp.get("data", []):
        authors = [a.get("name", "") for a in item.get("authors", []) if a.get("name")]
        logo = item.get("logo") or {}
        shots_raw = item.get("screenshots") or []
        shot_urls = [
            s.get("url") or s.get("thumbnailUrl") or ""
            for s in shots_raw[:6]
            if s.get("url") or s.get("thumbnailUrl")
        ]
        cats = [c.get("name", "") for c in (item.get("categories") or []) if c.get("name")]
        website = (item.get("links") or {}).get("websiteUrl", "")
        results.append(
            {
                "id": item.get("id"),
                "slug": item.get("slug", ""),
                "name": item.get("name", ""),
                "summary": item.get("summary", ""),
                "author": authors[0] if authors else "",
                "downloads": item.get("downloadCount", 0),
                "icon_url": logo.get("url") or logo.get("thumbnailUrl") or "",
                "banner_url": shot_urls[0] if shot_urls else "",
                "screenshots": shot_urls,
                "categories": cats[:4],
                "class_id": item.get("classId", int(class_id)),
                "url": website,
                "website_url": website,
            }
        )
    pag = resp.get("pagination") or {}
    total = min(10000, int(pag.get("totalCount", len(results)) or len(results)))
    return {"hits": results, "total_hits": total, "offset": idx, "limit": lim}


def search_curseforge(
    api_key: str,
    query: str = "",
    class_id: int = 4471,
    mc_version: str = "",
    loader: str = "",
    category_id: int = 0,
    sort_field: int = 2,
    limit: int = 20,
    index: int = 0,
) -> list[dict[str, Any]]:
    return search_curseforge_catalog(
        api_key=api_key,
        query=query,
        class_id=class_id,
        mc_version=mc_version,
        loader=loader,
        category_id=category_id,
        sort_field=sort_field,
        limit=limit,
        index=index,
    )["hits"]


def get_curseforge_files(
    api_key: str,
    mod_id: int,
    mc_version: str = "",
    loader: str = "",
    limit: int = 25,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"pageSize": max(1, min(int(limit), 30))}
    if mc_version and mc_version != "custom":
        params["gameVersion"] = mc_version.strip()
    lid = _cf_loader_id(loader) if loader else None
    if lid:
        params["modLoaderType"] = lid

    resp = _fetch_cf_json(f"/mods/{int(mod_id)}/files", api_key, params)
    out = []
    for f in resp.get("data", []):
        out.append(
            {
                "id": f.get("id"),
                "displayName": f.get("displayName", ""),
                "fileName": f.get("fileName", ""),
                "fileDate": f.get("fileDate", ""),
                "fileLength": int(f.get("fileLength", 0) or 0),
                "gameVersions": f.get("gameVersions", []),
                "downloadUrl": f.get("downloadUrl") or "",
                "serverPackFileId": f.get("serverPackFileId"),
                "isServerPack": bool(f.get("isServerPack", False)),
            }
        )
    return out


def get_curseforge_file_info(api_key: str, mod_id: int, file_id: int) -> dict[str, Any]:
    resp = _fetch_cf_json(f"/mods/{int(mod_id)}/files/{int(file_id)}", api_key)
    data = resp.get("data") or {}
    if not data.get("downloadUrl"):
        try:
            dl_resp = _fetch_cf_json(
                f"/mods/{int(mod_id)}/files/{int(file_id)}/download-url",
                api_key,
            )
            if dl_resp.get("data"):
                data["downloadUrl"] = dl_resp["data"]
        except Exception:
            pass
    return data


# ---- Palworld Dedicated Server Local REST API Client ----

def palworld_rest_request(
    rest_port: int,
    admin_password: str,
    endpoint: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 2.5,
) -> Any:
    """Call Palworld Dedicated Server's local loopback REST API (/v1/api/...)."""
    port_num = int(rest_port)
    if port_num < 1024 or port_num > 65535:
        raise ValueError("Palworld REST API port must be between 1024 and 65535.")
    clean_ep = endpoint.strip().lstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9_/-]{1,64}", clean_ep):
        raise ValueError("Invalid Palworld REST API endpoint.")
    pw = str(admin_password or "")
    if not pw:
        raise RuntimeError("Palworld AdminPassword is empty; REST API requires an AdminPassword.")

    url = f"http://127.0.0.1:{port_num}/v1/api/{clean_ep}"
    token = base64.b64encode(f"admin:{pw}".encode("utf-8")).decode("ascii")
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Authorization": f"Basic {token}",
    }
    body_bytes: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body_bytes = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=body_bytes,
        headers=headers,
        method=method.upper().strip() or "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace").strip()
            if raw.startswith("{") or raw.startswith("["):
                return json.loads(raw)
            return {"ok": True, "text": raw}
    except urllib.error.HTTPError as exc:
        body = exc.read(300).decode("utf-8", errors="ignore").strip()
        if exc.code in (401, 403):
            raise RuntimeError(
                f"Palworld REST API authentication rejected (HTTP {exc.code}). Check AdminPassword in PalWorldSettings.ini."
            ) from exc
        raise RuntimeError(f"Palworld REST API HTTP {exc.code} on /{clean_ep}: {body or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Palworld REST API unreachable on 127.0.0.1:{port_num}: {exc.reason}") from exc
    except OSError as exc:
        raise RuntimeError(f"Palworld REST API connection error on 127.0.0.1:{port_num}: {exc}") from exc


PALWORLD_APP_ID = "2394010"


def get_palworld_steam_info(timeout: float = 6.0) -> dict[str, Any]:
    """Query SteamCMD public AppID 2394010 metadata for manual Palworld update checks."""
    url = f"https://api.steamcmd.net/v1/info/{PALWORLD_APP_ID}"
    data = _fetch_json(url, timeout=int(max(2, round(timeout))), use_cache=False)
    app = ((data or {}).get("data") or {}).get(PALWORLD_APP_ID) or {}
    depots = app.get("depots") or {}
    public_br = (depots.get("branches") or {}).get("public") or {}
    depot_id = "2394011" if os.name == "nt" else "2394012"
    dep_pub = ((depots.get(depot_id) or {}).get("manifests") or {}).get("public") or {}
    linux_pub = ((depots.get("2394012") or {}).get("manifests") or {}).get("public") or {}
    win_pub = ((depots.get("2394011") or {}).get("manifests") or {}).get("public") or {}
    try:
        updated_ts = int(public_br.get("timebuildupdated") or public_br.get("timeupdated") or 0)
    except (TypeError, ValueError):
        updated_ts = 0
    return {
        "app_id": PALWORLD_APP_ID,
        "depot_id": depot_id,
        "buildid": str(public_br.get("buildid") or ""),
        "timeupdated": updated_ts,
        "latest_manifest": str(dep_pub.get("gid") or ""),
        "linux_manifest": str(linux_pub.get("gid") or ""),
        "windows_manifest": str(win_pub.get("gid") or ""),
    }


def ping_palworld_server(
    rest_port: int,
    admin_password: str,
    timeout: float = 1.2,
) -> dict[str, Any] | None:
    """Query a local Palworld server via its REST API (info, metrics, players)."""
    if not rest_port or not admin_password:
        return None
    try:
        t0 = time.monotonic()
        info = palworld_rest_request(rest_port, admin_password, "info", method="GET", timeout=timeout)
        latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
        if not isinstance(info, dict):
            return None

        metrics: dict[str, Any] = {}
        try:
            m_res = palworld_rest_request(rest_port, admin_password, "metrics", method="GET", timeout=timeout)
            if isinstance(m_res, dict):
                metrics = m_res
        except Exception:
            pass

        players_detail: list[dict[str, Any]] = []
        sample: list[str] = []
        try:
            p_res = palworld_rest_request(rest_port, admin_password, "players", method="GET", timeout=timeout)
            raw_players = p_res.get("players") if isinstance(p_res, dict) else []
            if isinstance(raw_players, list):
                for p in raw_players:
                    if not isinstance(p, dict):
                        continue
                    pname = str(p.get("name") or p.get("playerId") or p.get("userId") or "").strip()
                    if pname:
                        sample.append(pname)
                    players_detail.append(
                        {
                            "name": pname,
                            "userId": str(p.get("userId") or ""),
                            "playerId": str(p.get("playerId") or ""),
                            "accountName": str(p.get("accountName") or ""),
                            "level": p.get("level"),
                            "ping": p.get("ping"),
                        }
                    )
        except Exception:
            pass

        max_p = int(metrics.get("maxplayernum") or 32)
        cur_p = int(metrics.get("currentplayernum") if metrics.get("currentplayernum") is not None else len(sample))
        return {
            "online": cur_p,
            "max": max_p,
            "sample": sample,
            "players_detail": players_detail,
            "version": str(info.get("version") or ""),
            "motd": str(info.get("servername") or ""),
            "server_fps": metrics.get("serverfps"),
            "days": metrics.get("days"),
            "uptime": metrics.get("uptime"),
            "latency_ms": latency_ms,
        }
    except Exception:
        return None
