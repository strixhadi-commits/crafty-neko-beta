"""Crafty Neko Beta HTTP server, security middleware, TOTP 2FA, RBAC, webhooks, schedules, worlds, metrics & AI."""

from __future__ import annotations

import gzip
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import queue
import re
import secrets
import signal
import socket
import sys
import tarfile
import threading
import time
import urllib.parse
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import ai_mgr
import cloud_backup
import db
import games
import mc_api
import runtime_mgr
import server_mgr
import totp_util
import tunnel_mgr
import version
import webhooks

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
TMP_DIR = BASE_DIR / "data" / "tmp"

DEFAULT_PANEL_NAME = version.APP_NAME
DEFAULT_PANEL_VERSION = version.VERSION
ALLOWED_CAT_AESTHETICS = ("off", "subtle", "cozy", "full")


def _brand_name() -> str:
    val = str(db.get_setting("panel_name", DEFAULT_PANEL_NAME) or "").strip()
    return val or DEFAULT_PANEL_NAME


def _brand_version() -> str:
    val = str(db.get_setting("panel_version", DEFAULT_PANEL_VERSION) or "").strip()
    return val or DEFAULT_PANEL_VERSION


def _build_docs_payload(channel: str) -> dict[str, Any]:
    cli_bin = "sanourah-beta" if channel == "beta" else "sanourah"
    cli_alias = "mc-beta" if channel == "beta" else "mc"
    svc_name = "crafty-neko-beta.service" if channel == "beta" else "crafty-neko.service"
    default_port = "8081" if channel == "beta" else "8080"
    sections: list[dict[str, Any]] = []
    cmd_doc = BASE_DIR / "COMMANDS.md"
    if cmd_doc.is_file():
        cur_sec: dict[str, Any] | None = None
        for raw_ln in cmd_doc.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = raw_ln.strip()
            if ln.startswith("## "):
                cur_sec = {"title": ln[3:].strip(), "commands": []}
                sections.append(cur_sec)
            elif cur_sec is not None and ln.startswith("|"):
                parts = [p.strip() for p in ln.strip("|").split("|")]
                merged: list[str] = []
                for part in parts:
                    if merged and merged[-1].endswith("\\"):
                        merged[-1] = merged[-1][:-1] + "|" + part
                    else:
                        merged.append(part)
                if len(merged) >= 2:
                    cmd_txt, desc_txt = merged[0].strip(), merged[1].strip()
                    if not cmd_txt or cmd_txt.lower() == "command" or set(cmd_txt) <= {"-", ":"}:
                        continue
                    cmd_clean = cmd_txt.replace("`", "")
                    cmd_clean = re.sub(r"\s*\*\([^)]*\)\*", "", cmd_clean).strip()
                    if channel == "beta":
                        cmd_clean = cmd_clean.replace("sanourah ", "sanourah-beta ").replace("crafty-neko ", "crafty-neko-beta ")
                    desc_clean = desc_txt.replace("`", "").replace("**", "").strip()
                    cur_sec["commands"].append({"cmd": cmd_clean, "desc": desc_clean})
        sections = [s for s in sections if s["commands"]]
    return {
        "panel_name": _brand_name(),
        "version": _brand_version(),
        "channel": channel,
        "port": int(db.get_setting("panel_port", default_port) or default_port),
        "cli_bin": cli_bin,
        "cli_alias": cli_alias,
        "service_name": svc_name,
        "allowed_software": list(getattr(server_mgr, "ALLOWED_SOFTWARE", games.ALL_SOFTWARE_IDS)),
        "themes": ["dark", "light", "cyber", "sunset", "aurora"],
        "cat_aesthetics_modes": list(ALLOWED_CAT_AESTHETICS),
        "cli_sections": sections,
    }

MAX_JSON_BODY = 2 * 1024 * 1024
MAX_STREAM_UPLOAD = 1536 * 1024 * 1024

# Login brute-force protection: max 10 failed attempts per IP in 5 minutes
_LOGIN_RL_LOCK = threading.Lock()
_LOGIN_FAILS: dict[str, list[float]] = {}
_LOGIN_WINDOW_SEC = 300.0
_LOGIN_MAX_FAILS = 10

# Server-side idle session timeout: 30 minutes of user inactivity
_SESSION_IDLE_LOCK = threading.Lock()
_SESSION_IDLE: dict[str, float] = {}
_IDLE_TIMEOUT_SEC = 30 * 60.0


def _session_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _touch_session_idle(token: str) -> None:
    if not token:
        return
    now = time.time()
    k = _session_key(token)
    with _SESSION_IDLE_LOCK:
        if len(_SESSION_IDLE) > 2048:
            expired = [ek for ek, ts in _SESSION_IDLE.items() if (now - ts) > _IDLE_TIMEOUT_SEC]
            for ek in expired:
                _SESSION_IDLE.pop(ek, None)
        _SESSION_IDLE[k] = now


def _clear_session_idle(token: str) -> None:
    if not token:
        return
    with _SESSION_IDLE_LOCK:
        _SESSION_IDLE.pop(_session_key(token), None)

def _cleanup_tmp_dir(max_age_sec: int = 3600) -> None:
    """Sweep stale temporary upload/archive files from TMP_DIR."""
    if not TMP_DIR.is_dir():
        return
    cutoff = time.time() - max_age_sec
    for item in TMP_DIR.iterdir():
        if not item.is_file():
            continue
        if item.name.startswith(("up-", "addons-", "world-", "sanourah-portable-", "crafty-neko-portable-", "update-")):
            try:
                if item.stat().st_mtime < cutoff:
                    item.unlink(missing_ok=True)
            except OSError:
                pass


db.init_db()
_cleanup_tmp_dir(max_age_sec=3600)
SRV_MGR = server_mgr.ServerManager()
TUN_MGR = tunnel_mgr.TunnelManager()

_SERVER_CTRL: dict[str, Any] = {
    "host": os.environ.get("SANOURAH_HOST") or os.environ.get("CRAFTY_NEKO_HOST", "0.0.0.0"),
    "port": int(os.environ.get("SANOURAH_PORT") or os.environ.get("CRAFTY_NEKO_PORT") or db.get_setting("panel_port", "8081") or 8081),
    "server": None,
    "rebind_port": None,
    "stopping": False,
    "lock": threading.Lock(),
}
_SSE_LOCK = threading.Lock()
_ACTIVE_SSE_STREAMS = 0
_MAX_SSE_STREAMS = 32


def _probe_port_available(host: str, port: int) -> None:
    if port == int(_SERVER_CTRL["port"]):
        return
    if server_mgr._is_port_listening_locally(port):
        raise ValueError(f"Port {port} is already in use by another process on this host.")
    bind_host = "0.0.0.0" if host in ("", "0.0.0.0") else host
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((bind_host, port))
    except OSError as exc:
        raise ValueError(f"Port {port} cannot be bound ({exc.strerror or exc}).") from exc


def _schedule_live_rebind(new_port: int) -> None:
    def _do() -> None:
        time.sleep(0.35)
        with _SERVER_CTRL["lock"]:
            srv = _SERVER_CTRL.get("server")
            if srv is None or _SERVER_CTRL.get("stopping"):
                return
            _SERVER_CTRL["rebind_port"] = int(new_port)
        try:
            srv.shutdown()
        except Exception:
            pass

    threading.Thread(target=_do, daemon=True).start()


def _normalize_rl_ip(client_ip: str) -> str:
    raw = (client_ip or "unknown").strip()
    try:
        ip = ipaddress.ip_address(raw)
        if isinstance(ip, ipaddress.IPv6Address):
            return str(ipaddress.ip_network(f"{ip}/64", strict=False))
        return str(ip)
    except ValueError:
        return raw or "unknown"


def _check_login_rate_limit(key: str) -> int:
    """Return remaining retry seconds if rate-limited, else 0."""
    now = time.time()
    with _LOGIN_RL_LOCK:
        if len(_LOGIN_FAILS) > 512:
            # Prune stale entries
            for k in list(_LOGIN_FAILS.keys()):
                fresh = [t for t in _LOGIN_FAILS[k] if now - t < _LOGIN_WINDOW_SEC]
                if fresh:
                    _LOGIN_FAILS[k] = fresh
                else:
                    _LOGIN_FAILS.pop(k, None)
            while len(_LOGIN_FAILS) > 1024:
                _LOGIN_FAILS.pop(next(iter(_LOGIN_FAILS)))
        attempts = [t for t in _LOGIN_FAILS.get(key, []) if now - t < _LOGIN_WINDOW_SEC]
        if attempts:
            _LOGIN_FAILS[key] = attempts
        else:
            _LOGIN_FAILS.pop(key, None)
        if len(attempts) >= _LOGIN_MAX_FAILS:
            return max(1, int(_LOGIN_WINDOW_SEC - (now - attempts[0])))
        return 0


def _record_login_failure(key: str) -> None:
    now = time.time()
    with _LOGIN_RL_LOCK:
        attempts = [t for t in _LOGIN_FAILS.get(key, []) if now - t < _LOGIN_WINDOW_SEC]
        attempts.append(now)
        _LOGIN_FAILS[key] = attempts
        while len(_LOGIN_FAILS) > 1024:
            _LOGIN_FAILS.pop(next(iter(_LOGIN_FAILS)))


def _clear_login_failures(key: str) -> None:
    with _LOGIN_RL_LOCK:
        _LOGIN_FAILS.pop(key, None)


def _attach_tunnel_meta(srv: dict[str, Any]) -> dict[str, Any]:
    srv["bore_address"] = TUN_MGR.bore.get_address_for_port(int(srv["port"]))
    return srv


def _sanitize_server_for_user(srv: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    _attach_tunnel_meta(srv)
    if user.get("role") != "admin":
        srv.pop("action_token", None)
    return srv


def _mask_webhook(hook: dict[str, Any]) -> dict[str, Any]:
    """Return webhook metadata with secret token segments masked in the URL."""
    out = dict(hook)
    raw = str(out.get("url") or "")
    parsed = urllib.parse.urlparse(raw)
    tail = raw[-4:] if len(raw) > 8 else ""
    out["url_masked"] = f"{parsed.scheme}://{parsed.netloc}/••••{tail}" if parsed.netloc else "••••"
    out.pop("url", None)
    return out


def _prom_escape(val: Any) -> str:
    return str(val).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _build_prometheus_metrics(legacy: bool = False) -> bytes:
    stats = runtime_mgr.get_system_stats()
    mem = stats.get("memory") or {}
    disk = stats.get("disk") or {}
    servers = SRV_MGR.list_servers()
    online_total = sum(1 for s in servers if s.get("state") == "online")
    pfx = "crafty_neko" if legacy else "sanourah"
    lines = [
        f"# HELP {pfx}_host_cpu_percent Host CPU utilization percentage.",
        f"# TYPE {pfx}_host_cpu_percent gauge",
        f"{pfx}_host_cpu_percent {float(stats.get('cpu_percent', 0.0)):.2f}",
        f"# HELP {pfx}_host_ram_used_mb Host memory used in MB.",
        f"# TYPE {pfx}_host_ram_used_mb gauge",
        f"{pfx}_host_ram_used_mb {float(mem.get('used_mb', 0.0)):.2f}",
        f"# HELP {pfx}_host_ram_total_mb Host total memory in MB.",
        f"# TYPE {pfx}_host_ram_total_mb gauge",
        f"{pfx}_host_ram_total_mb {float(mem.get('total_mb', 0.0)):.2f}",
        f"# HELP {pfx}_host_disk_free_mb Host free disk space in MB.",
        f"# TYPE {pfx}_host_disk_free_mb gauge",
        f"{pfx}_host_disk_free_mb {float(disk.get('free_mb', 0.0)):.2f}",
        f"# HELP {pfx}_host_disk_total_mb Host total disk space in MB.",
        f"# TYPE {pfx}_host_disk_total_mb gauge",
        f"{pfx}_host_disk_total_mb {float(disk.get('total_mb', 0.0)):.2f}",
        f"# HELP {pfx}_servers_total Total servers managed by Sanourah.",
        f"# TYPE {pfx}_servers_total gauge",
        f"{pfx}_servers_total {len(servers)}",
        f"# HELP {pfx}_servers_online Currently online game servers.",
        f"# TYPE {pfx}_servers_online gauge",
        f"{pfx}_servers_online {online_total}",
        f"# HELP {pfx}_server_online Whether a server is online (1) or not (0).",
        f"# TYPE {pfx}_server_online gauge",
        f"# HELP {pfx}_server_ram_mb Server process resident memory in MB.",
        f"# TYPE {pfx}_server_ram_mb gauge",
        f"# HELP {pfx}_server_ram_limit_mb Server configured memory limit in MB.",
        f"# TYPE {pfx}_server_ram_limit_mb gauge",
        f"# HELP {pfx}_server_cpu_percent Server process CPU utilization percentage.",
        f"# TYPE {pfx}_server_cpu_percent gauge",
        f"# HELP {pfx}_server_players_online Players currently connected to the server.",
        f"# TYPE {pfx}_server_players_online gauge",
        f"# HELP {pfx}_server_disk_mb Server directory disk usage in MB.",
        f"# TYPE {pfx}_server_disk_mb gauge",
    ]
    for s in servers:
        lbl = (
            f'server_id="{_prom_escape(s["id"])}",'
            f'server_name="{_prom_escape(s["name"])}",'
            f'software="{_prom_escape(s["software"])}",'
            f'mc_version="{_prom_escape(s["mc_version"])}"'
        )
        lines.append(f"{pfx}_server_online{{{lbl}}} {1 if s.get('state') == 'online' else 0}")
        lines.append(f"{pfx}_server_ram_mb{{{lbl}}} {float(s.get('ram_mb') or 0.0):.2f}")
        lines.append(f"{pfx}_server_ram_limit_mb{{{lbl}}} {float(s.get('memory_mb') or 0.0):.2f}")
        lines.append(f"{pfx}_server_cpu_percent{{{lbl}}} {float(s.get('cpu_percent') or 0.0):.2f}")
        lines.append(f"{pfx}_server_players_online{{{lbl}}} {int(s.get('online_count') or 0)}")
        lines.append(f"{pfx}_server_disk_mb{{{lbl}}} {float(s.get('disk_mb') or 0.0):.2f}")
    return ("\n".join(lines) + "\n").encode("utf-8")


class SanourahHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class SanourahHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self) -> None:
        super().setup()
        try:
            self.connection.settimeout(30.0)
        except Exception:
            pass

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _client_ip(self) -> str:
        return (self.client_address[0] if self.client_address else "unknown") or "unknown"

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' https: data:; connect-src 'self'; font-src 'self'; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )

    def _check_origin_csrf(self) -> None:
        """Reject cross-origin mutating requests using Sec-Fetch-Site, Origin, and Referer checks."""
        sec_fetch = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch and sec_fetch not in ("same-origin", "none"):
            raise PermissionError("Cross-site request blocked.")
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            raise PermissionError("Missing Host header.")
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            if origin.lower() == "null":
                raise PermissionError("Opaque cross-origin request blocked.")
            parsed = urllib.parse.urlparse(origin)
            origin_host = (parsed.netloc or "").strip().lower()
            if not origin_host or origin_host != host:
                raise PermissionError("Cross-origin request blocked.")
            return
        referer = (self.headers.get("Referer") or "").strip()
        if referer:
            parsed_ref = urllib.parse.urlparse(referer)
            ref_host = (parsed_ref.netloc or "").strip().lower()
            if not ref_host or ref_host != host:
                raise PermissionError("Cross-origin referer blocked.")

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        compressible = (
            len(body) > 1024
            and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
            and content_type.startswith(("application/json", "text/", "application/javascript", "image/svg+xml"))
        )
        headers: dict[str, str] = {"Vary": "Accept-Encoding"}
        if compressible:
            body = gzip.compress(body, compresslevel=5)
            headers["Content-Encoding"] = "gzip"
        if extra_headers:
            headers.update(extra_headers)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers()
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_json(
        self,
        status: int,
        payload: Any,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        headers = {"Cache-Control": "no-store"}
        if extra_headers:
            headers.update(extra_headers)
        self._send_bytes(status, body, "application/json; charset=utf-8", headers)

    def _send_error_json(self, status: int, message: str, extra_headers: dict[str, str] | None = None) -> None:
        if status >= 400:
            self.close_connection = True
        self._send_json(status, {"error": message}, extra_headers)

    def _stream_file_download(self, file_path: Path, download_name: str) -> None:
        size = file_path.stat().st_size
        safe_dl = os.path.basename(download_name).replace('"', "").replace("\r", "").replace("\n", "")
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f'attachment; filename="{safe_dl}"')
        self._send_security_headers()
        self.end_headers()
        try:
            with open(file_path, "rb") as fh:
                while True:
                    chunk = fh.read(256 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _read_body(self, max_bytes: int) -> bytes:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return b""
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header.") from exc
        if length < 0 or length > max_bytes:
            raise ValueError(f"Request body exceeds limit ({max_bytes // (1024 * 1024)} MB).")
        return self.rfile.read(length) if length > 0 else b""

    def _stream_body_to_temp_file(self, max_bytes: int = MAX_STREAM_UPLOAD) -> Path:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise ValueError("Content-Length header is required for uploads.")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header.") from exc
        if length <= 0:
            raise ValueError("Uploaded file is empty.")
        if length > max_bytes:
            raise ValueError(f"Upload exceeds limit ({max_bytes // (1024 * 1024)} MB).")

        needed_mb = int(length / (1024 * 1024)) + 400
        runtime_mgr.require_free_disk_mb(needed_mb)

        TMP_DIR.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(TMP_DIR, 0o700)
            except OSError:
                pass
        try:
            self.connection.settimeout(300.0)
        except Exception:
            pass
        tmp_path = TMP_DIR / f"up-{secrets.token_hex(6)}.tmp"
        remaining = length
        try:
            with open(tmp_path, "wb") as out:
                while remaining > 0:
                    chunk = self.rfile.read(min(256 * 1024, remaining))
                    if not chunk:
                        raise ValueError("Connection closed before upload completed.")
                    out.write(chunk)
                    remaining -= len(chunk)
            return tmp_path
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def _read_json_body(self) -> dict[str, Any]:
        raw = self._read_body(MAX_JSON_BODY)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError("Invalid JSON request body.") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    def _session_cookie_value(self) -> str:
        cookie_hdr = self.headers.get("Cookie", "")
        if not cookie_hdr:
            return ""
        jar = cookies.SimpleCookie()
        try:
            jar.load(cookie_hdr)
        except Exception:
            return ""
        morsel = jar.get("cp_beta_session")
        return morsel.value if morsel is not None else ""

    def _current_user(self, touch: bool = False) -> dict[str, Any] | None:
        tok = self._session_cookie_value()
        if not tok:
            return None
        user = db.verify_session_token(tok)
        if user is None:
            return None
        k = _session_key(tok)
        now = time.time()
        expired_idle = False
        with _SESSION_IDLE_LOCK:
            last = _SESSION_IDLE.get(k)
            if last is None:
                if len(_SESSION_IDLE) > 2048:
                    stale = [ek for ek, ts in _SESSION_IDLE.items() if (now - ts) > _IDLE_TIMEOUT_SEC]
                    for ek in stale:
                        _SESSION_IDLE.pop(ek, None)
                    while len(_SESSION_IDLE) > 2048:
                        _SESSION_IDLE.pop(next(iter(_SESSION_IDLE)))
                _SESSION_IDLE[k] = now
            elif (now - last) > _IDLE_TIMEOUT_SEC:
                _SESSION_IDLE.pop(k, None)
                expired_idle = True
            elif touch:
                _SESSION_IDLE[k] = now
        if expired_idle:
            db.revoke_session_token(tok)
            return None
        return user

    def _require_admin(self, user: dict[str, Any]) -> None:
        if user.get("role") != "admin":
            raise PermissionError("Administrator permission required.")

    def _require_server_perm(
        self, user: dict[str, Any], server_id: str, perm_key: str | None = None
    ) -> dict[str, bool]:
        perms = db.get_effective_permissions(user, server_id)
        if perms is None:
            raise PermissionError("You do not have access to this server.")
        if perm_key and not perms.get(perm_key, False):
            raise PermissionError(f"Missing permission '{perm_key}' for this server.")
        return perms

    def _session_cookie_header(self, token: str, max_age: int = 7 * 86400) -> str:
        if token and max_age > 0:
            _touch_session_idle(token)
        xfp = (self.headers.get("X-Forwarded-Proto") or "").strip().lower()
        is_https = xfp == "https" or (self.headers.get("X-Forwarded-Ssl") or "").strip().lower() == "on"
        sec = "; Secure" if is_https else ""
        return f"cp_beta_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{sec}"

    def _serve_static(self, rel: str) -> None:
        static_root = STATIC_DIR.resolve()
        clean = rel.lstrip("/")
        target = (static_root / clean).resolve()
        if target != static_root and not str(target).startswith(str(static_root) + os.sep):
            self._send_error_json(403, "Forbidden")
            return
        if not target.is_file():
            self._send_error_json(404, "Not found")
            return
        mime, _ = mimetypes.guess_type(str(target))
        if not mime:
            mime = "application/octet-stream"
        if mime.startswith("text/") or mime == "application/javascript":
            mime = f"{mime}; charset=utf-8"
        data = target.read_bytes()
        self._send_bytes(200, data, mime, {"Cache-Control": "no-cache"})

    def _stream_sse(
        self,
        history: list[Any],
        q: queue.Queue[Any],
        cleanup_fn: Any,
        sequenced: bool = False,
        auth_check_fn: Callable[[], bool] | None = None,
    ) -> None:
        global _ACTIVE_SSE_STREAMS
        with _SSE_LOCK:
            if _ACTIVE_SSE_STREAMS >= _MAX_SSE_STREAMS:
                cleanup_fn(q)
                self._send_error_json(429, "Too many concurrent log/event streams.")
                return
            _ACTIVE_SSE_STREAMS += 1
        try:
            self.connection.settimeout(30.0)
        except Exception:
            pass
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self._send_security_headers()
        self.end_headers()

        def _format_event(item: Any) -> bytes:
            if sequenced:
                seq, line = item
                return f"id: {seq}\ndata: {json.dumps({'seq': seq, 'line': line})}\n\n".encode("utf-8")
            return f"data: {json.dumps({'line': item})}\n\n".encode("utf-8")

        try:
            for item in history:
                self.wfile.write(_format_event(item))
            self.wfile.flush()

            next_auth_check = time.monotonic() + 15.0
            while True:
                try:
                    item = q.get(timeout=15)
                    self.wfile.write(_format_event(item))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                if auth_check_fn is not None and time.monotonic() >= next_auth_check:
                    next_auth_check = time.monotonic() + 15.0
                    if not auth_check_fn():
                        break
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            cleanup_fn(q)
            with _SSE_LOCK:
                _ACTIVE_SSE_STREAMS = max(0, _ACTIVE_SSE_STREAMS - 1)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        def qparam(name: str, default: str = "") -> str:
            vals = qs.get(name)
            return vals[0] if vals else default

        def qlist(name: str) -> list[str]:
            vals = qs.get(name, [])
            out: list[str] = []
            for v in vals:
                for item in v.split(","):
                    if item.strip():
                        out.append(item.strip())
            return out

        try:
            # Static assets
            if method == "GET" and path in ("/", "/index.html"):
                self._serve_static("index.html")
                return
            if method == "GET" and path.startswith("/static/"):
                self._serve_static(path[len("/static/"):])
                return

            # Public auth endpoints
            if path == "/api/auth/status" and method == "GET":
                user = self._current_user()
                self._send_json(
                    200,
                    {
                        "setup_required": db.user_count() == 0,
                        "authenticated": user is not None,
                        "username": user["username"] if user else None,
                        "role": user["role"] if user else None,
                        "totp_enabled": bool(user.get("totp_enabled")) if user else False,
                        "default_theme": db.get_setting("default_theme", "dark"),
                        "theme_updated_at": db.get_setting("theme_updated_at", ""),
                        "cat_aesthetics": db.get_setting("cat_aesthetics", "off"),
                        "cat_updated_at": db.get_setting("cat_updated_at", ""),
                        "default_browse_view": db.get_setting("default_browse_view", "grid"),
                        "active_port": int(_SERVER_CTRL["port"]),
                        "channel": "beta",
                        "panel_name": _brand_name(),
                        "version": _brand_version(),
                    },
                )
                return

            if path == "/api/auth/setup" and method == "POST":
                self._check_origin_csrf()
                body = self._read_json_body()
                username = str(body.get("username", "")).strip()
                password = str(body.get("password", ""))
                try:
                    db.create_initial_admin(username, password)
                except PermissionError:
                    self._send_error_json(409, "Admin account already exists. Please sign in.")
                    return
                token = db.create_session_token(username)
                db.add_audit_log(username, "auth", f"Initialized {_brand_name()} admin account")
                self._send_json(
                    201,
                    {"username": username, "role": "admin", "totp_enabled": False},
                    {"Set-Cookie": self._session_cookie_header(token)},
                )
                return

            if path == "/api/auth/login" and method == "POST":
                self._check_origin_csrf()
                cip = self._client_ip()
                rl_ip = _normalize_rl_ip(cip)
                body = self._read_json_body()
                username = str(body.get("username", "")).strip()
                password = str(body.get("password", ""))
                acct_key = f"acct:{username.lower()}" if username else ""
                retry_sec = max(
                    _check_login_rate_limit(rl_ip),
                    _check_login_rate_limit(acct_key) if acct_key else 0,
                )
                if retry_sec > 0:
                    self._send_error_json(
                        429,
                        f"Too many failed login attempts. Try again in {retry_sec}s.",
                        {"Retry-After": str(retry_sec)},
                    )
                    return
                if not db.verify_user(username, password):
                    _record_login_failure(rl_ip)
                    if acct_key:
                        _record_login_failure(acct_key)
                    db.add_audit_log(username or "unknown", "auth", f"Failed login attempt from {cip}")
                    self._send_error_json(401, "Invalid username or password.")
                    return
                u = db.get_user(username)
                canon_user = u["username"] if u else username
                if u and u.get("totp_enabled") and u.get("totp_secret"):
                    totp_code = str(body.get("totp_code", "")).strip()
                    if not totp_code:
                        self._send_json(
                            401,
                            {
                                "totp_required": True,
                                "error": "Enter the 6-digit code from your authenticator app.",
                            },
                        )
                        return
                    if not totp_util.verify_totp(
                        u["totp_secret"],
                        totp_code,
                        replay_key=f"login:{canon_user}",
                        db_username=canon_user,
                    ):
                        _record_login_failure(rl_ip)
                        if acct_key:
                            _record_login_failure(acct_key)
                        db.add_audit_log(canon_user, "auth", f"Failed 2FA code from {cip}")
                        self._send_json(
                            401,
                            {"totp_required": True, "error": "Invalid or already-used 6-digit authenticator code."},
                        )
                        return
                _clear_login_failures(rl_ip)
                if acct_key:
                    _clear_login_failures(acct_key)
                token = db.create_session_token(canon_user)
                db.add_audit_log(canon_user, "auth", f"Signed in to {_brand_name()}")
                self._send_json(
                    200,
                    {
                        "username": canon_user,
                        "role": u["role"] if u else "user",
                        "totp_enabled": bool(u.get("totp_enabled")) if u else False,
                    },
                    {"Set-Cookie": self._session_cookie_header(token)},
                )
                return

            # Prometheus / OpenMetrics scrape endpoint (token, Bearer header, or logged-in admin cookie)
            if path == "/api/metrics" and method == "GET":
                rl_key = f"metrics:{_normalize_rl_ip(self._client_ip())}"
                retry_sec = _check_login_rate_limit(rl_key)
                if retry_sec > 0:
                    self._send_error_json(429, f"Rate limited. Try again in {retry_sec}s.", {"Retry-After": str(retry_sec)})
                    return
                expected_tok = db.get_setting("metrics_token", "").strip()
                auth_hdr = (self.headers.get("Authorization") or "").strip()
                bearer_tok = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
                supplied_tok = qparam("token") or bearer_tok
                tok_ok = bool(expected_tok and supplied_tok and hmac.compare_digest(expected_tok, supplied_tok))
                cur_u = None if tok_ok else self._current_user()
                if not tok_ok and not (cur_u and cur_u.get("role") == "admin"):
                    if supplied_tok:
                        _record_login_failure(rl_key)
                    self._send_error_json(401, "Valid metrics token or admin session required.")
                    return
                self._send_bytes(
                    200,
                    _build_prometheus_metrics(legacy=(qparam("legacy") == "1")),
                    "text/plain; version=0.0.4; charset=utf-8",
                    {"Cache-Control": "no-store"},
                )
                return

            if path == "/api/auth/logout" and method == "POST":
                self._check_origin_csrf()
                tok_val = self._session_cookie_value()
                cur_u = self._current_user()
                _clear_session_idle(tok_val)
                if cur_u and tok_val:
                    db.revoke_session_token(tok_val)
                    db.add_audit_log(cur_u["username"], "auth", "Signed out")
                self._send_json(
                    200,
                    {"ok": True},
                    {"Set-Cookie": self._session_cookie_header("", max_age=0)},
                )
                return

            # Token-authenticated external webhook / shortcut endpoint:
            # GET|POST /api/hooks/<server_id>/<status|start|stop|restart|kill|backup>?token=<ACTION_TOKEN>
            if path.startswith("/api/hooks/") and method in ("GET", "POST"):
                rl_key = f"hook:{_normalize_rl_ip(self._client_ip())}"
                retry_sec = _check_login_rate_limit(rl_key)
                if retry_sec > 0:
                    self._send_error_json(429, f"Rate limited. Try again in {retry_sec}s.", {"Retry-After": str(retry_sec)})
                    return
                hparts = [p for p in path[len("/api/hooks/"):].split("/") if p]
                if len(hparts) != 2:
                    self._send_error_json(404, "Webhook path must be /api/hooks/<server_id>/<action>.")
                    return
                sid = urllib.parse.unquote(hparts[0])
                action = hparts[1].strip().lower()
                if action != "status" and method != "POST":
                    self._send_error_json(405, "Mutating webhook actions require POST.")
                    return
                tok = (self.headers.get("X-Sanourah-Token") or self.headers.get("X-Crafty-Neko-Token") or "") or qparam("token")
                if not tok and method == "POST":
                    try:
                        tok = str(self._read_json_body().get("token", ""))
                    except Exception:
                        tok = ""
                if not db.verify_server_action_token(sid, tok):
                    _record_login_failure(rl_key)
                    db.add_audit_log("webhook", "hook", f"Rejected hook '{action}' on '{sid}' (invalid token)")
                    self._send_error_json(403, "Invalid or missing server action token.")
                    return
                extra: dict[str, Any] = {}
                if action == "status":
                    srv = SRV_MGR.get_server(sid)
                elif action == "start":
                    srv = SRV_MGR.start_server(sid, actor="webhook")
                elif action == "stop":
                    srv = SRV_MGR.stop_server(sid, actor="webhook")
                elif action == "restart":
                    srv = SRV_MGR.restart_server(sid, actor="webhook")
                elif action == "kill":
                    srv = SRV_MGR.kill_server(sid, actor="webhook")
                elif action == "backup":
                    bkp = SRV_MGR.create_backup(sid, actor="webhook")
                    srv = SRV_MGR.get_server(sid)
                    extra["backup"] = bkp
                else:
                    self._send_error_json(400, f"Unsupported hook action: {action}")
                    return
                if action != "status":
                    db.add_audit_log("webhook", "hook", f"External shortcut '{action}' ran on '{srv['name']}'")
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "action": action,
                        **extra,
                        "server": {
                            "id": srv["id"],
                            "name": srv["name"],
                            "state": srv["state"],
                            "port": srv["port"],
                            "online_players": srv.get("online_players", []),
                            "online_count": srv.get("online_count", 0),
                        },
                    },
                )
                return

            if not path.startswith("/api/"):
                self._send_error_json(404, "Not found")
                return

            if method in ("POST", "PUT", "DELETE"):
                self._check_origin_csrf()

            user = self._current_user(touch=(method in ("POST", "PUT", "DELETE")))
            if user is None:
                extra = {"Set-Cookie": self._session_cookie_header("", max_age=0)} if self._session_cookie_value() else None
                self._send_error_json(401, "Authentication required.", extra)
                return
            actor = user["username"]

            if path == "/api/auth/ping" and method == "POST":
                self._send_json(200, {"ok": True, "idle_timeout_sec": int(_IDLE_TIMEOUT_SEC)})
                return

            if path == "/api/about" and method == "GET":
                self._send_json(
                    200,
                    {
                        "owner_name": db.get_setting("about_owner_name", ""),
                        "email": db.get_setting("about_email", ""),
                        "contact": db.get_setting("about_contact", ""),
                        "bio": db.get_setting("about_bio", ""),
                        "panel_name": _brand_name(),
                        "version": _brand_version(),
                        "channel": "beta",
                        "locked": True,
                    },
                )
                return

            if path == "/api/about" and method == "PUT":
                self._send_error_json(403, "About & Contact information is locked.")
                return

            if path == "/api/docs" and method == "GET":
                self._send_json(200, _build_docs_payload("beta"))
                return

            # Self-service password change (rotates token_version and reissues cookie)
            if path == "/api/auth/password" and method == "POST":
                rl_ip = _normalize_rl_ip(self._client_ip())
                retry_sec = _check_login_rate_limit(rl_ip)
                if retry_sec > 0:
                    self._send_error_json(429, f"Too many failed attempts. Try again in {retry_sec}s.", {"Retry-After": str(retry_sec)})
                    return
                body = self._read_json_body()
                try:
                    db.change_own_password(
                        actor,
                        str(body.get("current_password", "")),
                        str(body.get("new_password", "")),
                    )
                except PermissionError:
                    _record_login_failure(rl_ip)
                    raise
                _clear_login_failures(rl_ip)
                new_token = db.create_session_token(actor)
                db.add_audit_log(actor, "auth", "Changed own password")
                self._send_json(
                    200,
                    {"ok": True},
                    {"Set-Cookie": self._session_cookie_header(new_token)},
                )
                return

            # Self-service TOTP 2FA Management
            if path == "/api/auth/2fa" and method == "GET":
                self._send_json(200, {"enabled": bool(user.get("totp_enabled"))})
                return

            if path == "/api/auth/2fa/setup" and method == "POST":
                if user.get("totp_enabled"):
                    raise ValueError("Two-factor authentication is already enabled. Disable it first to reset your secret.")
                secret = totp_util.generate_secret()
                db.set_user_pending_totp_secret(actor, secret)
                uri = totp_util.build_otpauth_uri(actor, secret, issuer=_brand_name())
                self._send_json(200, {"secret": secret, "uri": uri})
                return

            if path == "/api/auth/2fa/enable" and method == "POST":
                rl_ip = _normalize_rl_ip(self._client_ip())
                retry_sec = _check_login_rate_limit(rl_ip)
                if retry_sec > 0:
                    self._send_error_json(429, f"Too many failed attempts. Try again in {retry_sec}s.", {"Retry-After": str(retry_sec)})
                    return
                body = self._read_json_body()
                pw = str(body.get("password", ""))
                if not db.verify_user(actor, pw):
                    _record_login_failure(rl_ip)
                    raise PermissionError("Current password is incorrect.")
                code = str(body.get("code", "")).strip()
                fresh = db.get_user(actor)
                if fresh and fresh.get("totp_enabled"):
                    raise ValueError("Two-factor authentication is already enabled.")
                pending = (fresh or {}).get("totp_secret") or ""
                if not pending:
                    raise ValueError("Start 2FA setup first before enabling.")
                if not totp_util.verify_totp(
                    pending, code, replay_key=f"enable:{actor}", db_username=actor
                ):
                    _record_login_failure(rl_ip)
                    raise ValueError("Invalid 6-digit verification code. Check your device clock and try again.")
                _clear_login_failures(rl_ip)
                db.set_user_totp(actor, pending, True)
                new_token = db.create_session_token(actor)
                db.add_audit_log(actor, "auth", "Enabled TOTP two-factor authentication")
                self._send_json(
                    200,
                    {"ok": True, "enabled": True},
                    {"Set-Cookie": self._session_cookie_header(new_token)},
                )
                return

            if path == "/api/auth/2fa/disable" and method == "POST":
                rl_ip = _normalize_rl_ip(self._client_ip())
                retry_sec = _check_login_rate_limit(rl_ip)
                if retry_sec > 0:
                    self._send_error_json(429, f"Too many failed attempts. Try again in {retry_sec}s.", {"Retry-After": str(retry_sec)})
                    return
                body = self._read_json_body()
                pw = str(body.get("password", ""))
                if not db.verify_user(actor, pw):
                    _record_login_failure(rl_ip)
                    raise PermissionError("Current password is incorrect.")
                _clear_login_failures(rl_ip)
                db.set_user_totp(actor, "", False)
                new_token = db.create_session_token(actor)
                db.add_audit_log(actor, "auth", "Disabled TOTP two-factor authentication")
                self._send_json(
                    200,
                    {"ok": True, "enabled": False},
                    {"Set-Cookie": self._session_cookie_header(new_token)},
                )
                return

            # Console shortcuts (readable by all, editable by admin)
            if path == "/api/shortcuts" and method == "GET":
                game = qparam("game", "").strip().lower()
                skey = "palworld_shortcuts" if game == "palworld" else "console_shortcuts"
                try:
                    shortcuts = json.loads(db.get_setting(skey, "[]"))
                except Exception:
                    shortcuts = []
                self._send_json(200, {"shortcuts": shortcuts, "game": "palworld" if game == "palworld" else "minecraft"})
                return

            if path == "/api/shortcuts" and method == "PUT":
                self._require_admin(user)
                body = self._read_json_body()
                items = body.get("shortcuts")
                if not isinstance(items, list):
                    raise ValueError("shortcuts must be a list.")
                game = str(body.get("game") or qparam("game", "")).strip().lower()
                skey = "palworld_shortcuts" if game == "palworld" else "console_shortcuts"
                cleaned = []
                for it in items[:20]:
                    if isinstance(it, dict) and str(it.get("cmd", "")).strip():
                        raw_cmd = str(it["cmd"]).lstrip().rstrip("\r\n")
                        cmd = (raw_cmd.rstrip() + (" " if raw_cmd.endswith(" ") else ""))[:120]
                        lbl = str(it.get("label") or cmd.strip()).strip()[:30]
                        cleaned.append({"label": lbl, "cmd": cmd})
                db.set_setting(skey, json.dumps(cleaned))
                db.add_audit_log(
                    actor,
                    "settings",
                    "Updated Palworld console shortcuts" if game == "palworld" else "Updated console shortcuts",
                )
                self._send_json(200, {"shortcuts": cleaned, "game": "palworld" if game == "palworld" else "minecraft"})
                return

            # Admin Settings
            if path == "/api/settings" and method == "GET":
                self._require_admin(user)
                cf_key = db.get_setting("curseforge_api_key", "")
                ai_key = db.get_setting("ai_api_key", "")
                try:
                    shortcuts = json.loads(db.get_setting("console_shortcuts", "[]"))
                except Exception:
                    shortcuts = []
                try:
                    palworld_shortcuts = json.loads(db.get_setting("palworld_shortcuts", "[]"))
                except Exception:
                    palworld_shortcuts = []
                self._send_json(
                    200,
                    {
                        "curseforge_configured": bool(cf_key),
                        "curseforge_masked": f"{'*' * max(0, len(cf_key) - 4)}{cf_key[-4:]}" if cf_key else "",
                        "public_address": db.get_setting("public_address", ""),
                        "panel_port": int(db.get_setting("panel_port", "8081") or 8081),
                        "active_port": int(_SERVER_CTRL["port"]),
                        "tunnel_auto_restore": db.get_setting("tunnel_auto_restore", "1") == "1",
                        "is_beta": True,
                        "log_retention_days": int(db.get_setting("log_retention_days", "60") or 60),
                        "default_backup_interval_hours": int(db.get_setting("default_backup_interval_hours", "24") or 24),
                        "default_backup_keep_count": int(db.get_setting("default_backup_keep_count", "3") or 3),
                        "default_theme": db.get_setting("default_theme", "dark"),
                        "cat_aesthetics": db.get_setting("cat_aesthetics", "off"),
                        "cat_updated_at": db.get_setting("cat_updated_at", ""),
                        "default_browse_view": db.get_setting("default_browse_view", "grid"),
                        "console_shortcuts": shortcuts,
                        "palworld_shortcuts": palworld_shortcuts,
                        "ai_provider": db.get_setting("ai_provider", "builtin"),
                        "ai_model": db.get_setting("ai_model", ""),
                        "ai_base_url": db.get_setting("ai_base_url", ""),
                        "ai_configured": bool(ai_key),
                        "ai_masked": f"{'*' * max(0, len(ai_key) - 4)}{ai_key[-4:]}" if ai_key else "",
                        "metrics_token": db.get_setting("metrics_token", ""),
                    },
                )
                return

            if path == "/api/settings/regenerate-metrics-token" and method == "POST":
                self._require_admin(user)
                new_tok = secrets.token_urlsafe(24)
                db.set_setting("metrics_token", new_tok)
                db.add_audit_log(actor, "settings", "Regenerated Prometheus metrics token")
                self._send_json(200, {"metrics_token": new_tok})
                return

            # Outgoing Alert Webhooks (Discord / Slack / Custom HTTP)
            if path == "/api/webhooks" and method == "GET":
                self._require_admin(user)
                self._send_json(200, {"webhooks": [_mask_webhook(h) for h in db.list_webhooks()]})
                return

            if path == "/api/webhooks" and method == "POST":
                self._require_admin(user)
                body = self._read_json_body()
                clean_url = runtime_mgr.validate_http_url(str(body.get("url", "")), allow_private=False)
                created = db.create_webhook(
                    name=str(body.get("name", "")),
                    url=clean_url,
                    webhook_type=str(body.get("webhook_type", "discord")),
                    events=body.get("events") if isinstance(body.get("events"), list) else None,
                    server_id=str(body.get("server_id", "")),
                    enabled=bool(body.get("enabled", True)),
                )
                db.add_audit_log(actor, "webhook", f"Created alert webhook '{created['name']}' ({created['webhook_type']})")
                self._send_json(201, {"webhook": _mask_webhook(created)})
                return

            if path.startswith("/api/webhooks/"):
                self._require_admin(user)
                wparts = [p for p in path[len("/api/webhooks/"):].split("/") if p]
                if not wparts:
                    self._send_error_json(404, "Webhook ID required.")
                    return
                wid = int(wparts[0])
                wact = wparts[1] if len(wparts) > 1 else ""
                if wact == "test" and method == "POST":
                    hook = db.get_webhook(wid)
                    if not hook:
                        raise FileNotFoundError("Webhook not found.")
                    code = webhooks.send_webhook_sync(
                        hook["url"],
                        hook.get("webhook_type", "discord"),
                        "test",
                        f"{_brand_name()} Test",
                        hook.get("server_id") or "global",
                        f"Test notification from {_brand_name()} v{_brand_version()}! Your alert webhook is configured correctly.",
                        {"Triggered By": actor},
                    )
                    self._send_json(200, {"ok": True, "status": code})
                    return
                if wact == "" and method == "PUT":
                    body = self._read_json_body()
                    if "url" in body:
                        body["url"] = runtime_mgr.validate_http_url(str(body["url"]), allow_private=False)
                    updated = db.update_webhook(wid, body)
                    db.add_audit_log(actor, "webhook", f"Updated alert webhook '{updated['name']}'")
                    self._send_json(200, {"webhook": _mask_webhook(updated)})
                    return
                if wact == "" and method == "DELETE":
                    db.delete_webhook(wid)
                    db.add_audit_log(actor, "webhook", f"Deleted alert webhook #{wid}")
                    self._send_json(200, {"deleted": wid})
                    return

            if path == "/api/settings" and method == "PUT":
                self._require_admin(user)
                body = self._read_json_body()
                if "curseforge_api_key" in body:
                    db.set_setting("curseforge_api_key", str(body["curseforge_api_key"]).strip())
                if "public_address" in body:
                    TUN_MGR.set_public_address(str(body["public_address"]))
                port_changed = False
                new_port = int(_SERVER_CTRL["port"])
                if "panel_port" in body:
                    pport = int(body["panel_port"])
                    if pport < 1024 or pport > 65535:
                        raise ValueError("Panel port must be between 1024 and 65535.")
                    for srv_item in db.list_servers():
                        if int(srv_item["port"]) == pport:
                            raise ValueError(f"Port {pport} is already assigned to server '{srv_item['name']}'.")
                    if pport != int(_SERVER_CTRL["port"]):
                        _probe_port_available(_SERVER_CTRL["host"], pport)
                        port_changed = bool(body.get("apply_now", True))
                        new_port = pport
                    db.set_setting("panel_port", str(pport))
                if "tunnel_auto_restore" in body:
                    TUN_MGR.set_auto_restore(bool(body["tunnel_auto_restore"]))
                if "log_retention_days" in body:
                    rdays = int(body["log_retention_days"])
                    if rdays < 1 or rdays > 3650:
                        raise ValueError("Log retention days must be 1 to 3650.")
                    db.set_setting("log_retention_days", str(rdays))
                if "default_backup_interval_hours" in body:
                    bh = int(body["default_backup_interval_hours"])
                    if bh < 1 or bh > 168:
                        raise ValueError("Default backup interval must be 1 to 168 hours.")
                    db.set_setting("default_backup_interval_hours", str(bh))
                if "default_backup_keep_count" in body:
                    bk = int(body["default_backup_keep_count"])
                    if bk < 1 or bk > 20:
                        raise ValueError("Default backup keep count must be 1 to 20.")
                    db.set_setting("default_backup_keep_count", str(bk))
                theme_ts = db.get_setting("theme_updated_at", "")
                if "default_theme" in body:
                    th = str(body["default_theme"]).strip().lower()
                    if th not in ("dark", "light", "cyber", "sunset", "aurora"):
                        raise ValueError("Unsupported theme.")
                    db.set_setting("default_theme", th)
                    theme_ts = str(int(time.time() * 1000))
                    db.set_setting("theme_updated_at", theme_ts)
                cat_ts = db.get_setting("cat_updated_at", "")
                if "cat_aesthetics" in body:
                    cm = str(body["cat_aesthetics"]).strip().lower()
                    if cm in ("0", "false", "none"):
                        cm = "off"
                    elif cm in ("1", "true", "on"):
                        cm = "cozy"
                    if cm not in ALLOWED_CAT_AESTHETICS:
                        raise ValueError("Unsupported cat aesthetics mode.")
                    db.set_setting("cat_aesthetics", cm)
                    cat_ts = str(int(time.time() * 1000))
                    db.set_setting("cat_updated_at", cat_ts)
                if "panel_name" in body:
                    pname = str(body["panel_name"]).strip()[:48]
                    if not pname:
                        raise ValueError("Panel name cannot be empty.")
                    db.set_setting("panel_name", pname)
                if "panel_version" in body:
                    pver = str(body["panel_version"]).strip()[:24]
                    if not pver:
                        raise ValueError("Panel version cannot be empty.")
                    db.set_setting("panel_version", pver)
                if "default_browse_view" in body:
                    bv = str(body["default_browse_view"]).strip().lower()
                    if bv not in ("grid", "pictures", "list"):
                        raise ValueError("Unsupported default browse view.")
                    db.set_setting("default_browse_view", bv)
                if "console_shortcuts" in body and isinstance(body["console_shortcuts"], list):
                    cleaned = []
                    for it in body["console_shortcuts"][:20]:
                        if isinstance(it, dict) and str(it.get("cmd", "")).strip():
                            cmd = str(it["cmd"]).strip()[:120]
                            lbl = str(it.get("label") or cmd).strip()[:30]
                            cleaned.append({"label": lbl, "cmd": cmd})
                    db.set_setting("console_shortcuts", json.dumps(cleaned))
                if "ai_provider" in body:
                    prov = str(body["ai_provider"]).strip().lower()
                    if prov not in ("builtin", "gemini", "openai", "openrouter", "ollama"):
                        raise ValueError("Unsupported AI provider.")
                    db.set_setting("ai_provider", prov)
                old_ai_url = db.get_setting("ai_base_url", "").strip()
                new_ai_key = str(body.get("ai_api_key") or "").strip()
                if new_ai_key:
                    db.set_setting("ai_api_key", new_ai_key)
                if "ai_clear_key" in body and body["ai_clear_key"]:
                    db.set_setting("ai_api_key", "")
                if "ai_model" in body:
                    db.set_setting("ai_model", str(body["ai_model"]).strip())
                if "ai_base_url" in body:
                    raw_url = str(body["ai_base_url"]).strip()
                    if raw_url:
                        eff_prov = str(body.get("ai_provider") or db.get_setting("ai_provider", "builtin")).strip().lower()
                        runtime_mgr.validate_http_url(raw_url, allow_private=(eff_prov == "ollama"))
                    old_p = urllib.parse.urlparse(old_ai_url)
                    new_p = urllib.parse.urlparse(raw_url)
                    if (
                        raw_url != old_ai_url
                        and (old_p.scheme.lower(), old_p.netloc.lower()) != (new_p.scheme.lower(), new_p.netloc.lower())
                        and not new_ai_key
                    ):
                        # Prevent exfiltrating stored AI API key when switching base_url host
                        db.set_setting("ai_api_key", "")
                    db.set_setting("ai_base_url", raw_url)
                db.add_audit_log(actor, "settings", "Updated global panel settings" + (f" (port -> {new_port})" if port_changed else ""))
                self._send_json(200, {"ok": True, "port_changed": port_changed, "new_port": new_port, "theme_updated_at": theme_ts, "cat_updated_at": cat_ts})
                if port_changed:
                    _schedule_live_rebind(new_port)
                return

            # Offsite Cloud Backup Configuration (Admin only)
            if path == "/api/cloud-backup/config" and method == "GET":
                self._require_admin(user)
                self._send_json(200, cloud_backup.get_config(mask_secrets=True))
                return

            if path == "/api/cloud-backup/config" and method == "PUT":
                self._require_admin(user)
                saved = cloud_backup.save_config(self._read_json_body())
                db.add_audit_log(actor, "settings", f"Updated cloud backup settings (provider: {saved['provider']})")
                self._send_json(200, saved)
                return

            if path == "/api/cloud-backup/test" and method == "POST":
                self._require_admin(user)
                res = cloud_backup.test_connection(self._read_json_body())
                self._send_json(200, res)
                return

            if path == "/api/cloud-backup/backup-all" and method == "POST":
                self._require_admin(user)
                body = self._read_json_body()
                res = SRV_MGR.backup_all_servers(actor=actor, only_online=bool(body.get("only_online", False)))
                self._send_json(200, res)
                return

            if path == "/api/cloud-backup/sync-all" and method == "POST":
                self._require_admin(user)
                res = SRV_MGR.sync_all_latest_backups(actor=actor)
                self._send_json(200, res)
                return

            # System Audit Logs & Retention Pruning
            if path == "/api/logs" and method == "GET":
                self._require_admin(user)
                cat = qparam("category")
                search = qparam("q")
                lim = int(qparam("limit", "250"))
                logs = db.list_audit_logs(limit=lim, category=cat, search=search)
                self._send_json(
                    200,
                    {
                        "logs": logs,
                        "retention_days": int(db.get_setting("log_retention_days", "60") or 60),
                    },
                )
                return

            if path == "/api/logs/prune" and method == "POST":
                self._require_admin(user)
                body = self._read_json_body()
                clear_all = bool(body.get("clear_all", False))
                days = int(body.get("days") or db.get_setting("log_retention_days", "60") or 60)
                removed_audit = db.prune_audit_logs(days=days, clear_all=clear_all)
                removed_files = 0
                freed_bytes = 0
                cutoff_ts = 0 if clear_all else (time.time() - max(1, days) * 86400)
                if server_mgr.SERVERS_DIR.exists():
                    for srv_dir in server_mgr.SERVERS_DIR.iterdir():
                        if srv_dir.is_symlink() or not srv_dir.is_dir():
                            continue
                        for sub_name, glob_pat in (
                            ("logs", "*.log.gz"),
                            ("crash-reports", "*.txt"),
                            ("Pal/Saved/Logs", "*.log"),
                            ("Pal/Saved/Crashes", "*"),
                        ):
                            d = srv_dir / sub_name
                            if not d.is_symlink() and d.is_dir():
                                for f in d.glob(glob_pat):
                                    if f.is_symlink() or not f.is_file():
                                        continue
                                    try:
                                        st = f.stat()
                                        if clear_all or st.st_mtime < cutoff_ts:
                                            freed_bytes += st.st_size
                                            f.unlink(missing_ok=True)
                                            removed_files += 1
                                    except OSError:
                                        pass
                runtime_mgr.invalidate_size_cache()
                msg = f"Pruned {'all' if clear_all else f'>{days}d'} logs ({removed_audit} audit entries, {removed_files} files)"
                db.add_audit_log(actor, "system", msg)
                self._send_json(
                    200,
                    {
                        "removed_audit": removed_audit,
                        "removed_files": removed_files,
                        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
                    },
                )
                return

            if path == "/api/settings/test-curseforge" and method == "POST":
                self._require_admin(user)
                body = self._read_json_body()
                key = str(body.get("api_key", "")).strip() or db.get_setting("curseforge_api_key", "")
                mc_api.test_curseforge_key(key)
                self._send_json(200, {"ok": True, "message": "CurseForge API key is valid!"})
                return

            # Admin RBAC: Users & Roles
            if path == "/api/users" and method == "GET":
                self._require_admin(user)
                self._send_json(200, {"users": db.list_users(), "roles": db.list_roles()})
                return

            if path == "/api/users" and method == "POST":
                self._require_admin(user)
                body = self._read_json_body()
                created = db.create_user(
                    str(body.get("username", "")),
                    str(body.get("password", "")),
                    role=str(body.get("role", "user")),
                )
                if isinstance(body.get("role_ids"), list):
                    db.set_user_roles(created["username"], [int(x) for x in body["role_ids"]])
                if isinstance(body.get("permissions"), dict):
                    db.set_user_server_permissions(created["username"], body["permissions"])
                db.add_audit_log(actor, "rbac", f"Created user '{created['username']}' ({created['role']})")
                self._send_json(201, {"user": created})
                return

            if path.startswith("/api/users/") and method in ("PUT", "DELETE"):
                self._require_admin(user)
                target_user = urllib.parse.unquote(path[len("/api/users/"):]).strip("/")
                if method == "DELETE":
                    if target_user.lower() == actor.lower():
                        raise ValueError("Cannot delete your own currently logged-in account.")
                    db.delete_user(target_user)
                    db.add_audit_log(actor, "rbac", f"Deleted user '{target_user}'")
                    self._send_json(200, {"deleted": target_user})
                    return
                body = self._read_json_body()
                if body.get("password"):
                    db.update_user_password(target_user, str(body["password"]))
                if "role" in body:
                    db.update_user_role(target_user, str(body["role"]))
                if isinstance(body.get("role_ids"), list):
                    db.set_user_roles(target_user, [int(x) for x in body["role_ids"]])
                if isinstance(body.get("permissions"), dict):
                    db.set_user_server_permissions(target_user, body["permissions"])
                db.add_audit_log(actor, "rbac", f"Updated user '{target_user}'")
                self._send_json(200, {"ok": True})
                return

            if path == "/api/roles" and method == "GET":
                self._require_admin(user)
                self._send_json(200, {"roles": db.list_roles()})
                return

            if path == "/api/roles" and method == "POST":
                self._require_admin(user)
                body = self._read_json_body()
                created = db.create_role(
                    str(body.get("name", "")), str(body.get("description", ""))
                )
                if isinstance(body.get("permissions"), dict):
                    db.set_role_permissions(int(created["id"]), body["permissions"])
                db.add_audit_log(actor, "rbac", f"Created role '{created['name']}'")
                self._send_json(201, {"role": created})
                return

            if path.startswith("/api/roles/") and method in ("PUT", "DELETE"):
                self._require_admin(user)
                rid = int(path[len("/api/roles/"):].strip("/"))
                if method == "DELETE":
                    db.delete_role(rid)
                    db.add_audit_log(actor, "rbac", f"Deleted role #{rid}")
                    self._send_json(200, {"deleted": rid})
                    return
                body = self._read_json_body()
                if "name" in body or "description" in body:
                    db.update_role_meta(
                        rid,
                        name=str(body["name"]) if "name" in body else None,
                        description=str(body["description"]) if "description" in body else None,
                    )
                if isinstance(body.get("permissions"), dict):
                    db.set_role_permissions(rid, body["permissions"])
                db.add_audit_log(actor, "rbac", f"Updated role #{rid}")
                self._send_json(200, {"ok": True})
                return

            # System & Java
            if path == "/api/system/stats" and method == "GET":
                is_admin = user.get("role") == "admin"
                servers = SRV_MGR.list_servers()
                visible_ids = {
                    s["id"]
                    for s in servers
                    if is_admin or db.get_effective_permissions(user, s["id"]) is not None
                }
                server_names = {s["id"]: s["name"] for s in servers if s["id"] in visible_ids}
                stats = runtime_mgr.get_system_stats()
                storage = runtime_mgr.get_storage_breakdown(server_names)
                if not is_admin:
                    storage = dict(storage)
                    storage["servers"] = [s for s in storage.get("servers", []) if s["id"] in visible_ids]
                stats["storage"] = storage
                net = dict(tunnel_mgr.get_network_info())
                tun = dict(TUN_MGR.get_status())
                if not is_admin:
                    net.pop("public_ip", None)
                    net["zerotier"] = {"installed": False, "active": False, "ips": []}
                    tun["claim_url"] = ""
                    tun["secret_configured"] = False
                stats["network"] = net
                stats["tunnel"] = tun
                bore_st = dict(TUN_MGR.bore.get_status())
                if not is_admin:
                    vis_ports = {int(s["port"]) for s in servers if s["id"] in visible_ids}
                    filt_tuns = [
                        {k: v for k, v in t.items() if k != "logs"}
                        for t in bore_st.get("tunnels", [])
                        if int(t.get("port", 0)) in vis_ports
                    ]
                    bore_st = {
                        "running": bool(filt_tuns),
                        "address": filt_tuns[0]["address"] if filt_tuns else "",
                        "local_port": filt_tuns[0]["port"] if filt_tuns else 0,
                        "tunnels": filt_tuns,
                        "port_map": {str(t["port"]): t["address"] for t in filt_tuns if t.get("address")},
                        "binary_ready": bore_st.get("binary_ready", False),
                    }
                stats["bore"] = bore_st
                stats["curseforge_configured"] = bool(db.get_setting("curseforge_api_key", ""))
                stats["ai_provider"] = db.get_setting("ai_provider", "builtin")
                stats["panel_name"] = _brand_name()
                stats["version"] = _brand_version()
                stats["channel"] = "beta"
                stats["active_port"] = int(_SERVER_CTRL["port"])
                cb_prov = db.get_setting("cloud_backup_provider", "none")
                stats["cloud_backup_enabled"] = cb_prov != "none"
                stats["cloud_backup_provider"] = cb_prov
                stats["cloud_backup_auto_sync"] = db.get_setting("cloud_backup_auto_sync", "0") == "1"
                stats["global_backup_enabled"] = db.get_setting("global_backup_enabled", "0") == "1"
                stats["global_backup_interval_hours"] = int(db.get_setting("global_backup_interval_hours", "24") or 24)
                stats["default_theme"] = db.get_setting("default_theme", "dark")
                stats["theme_updated_at"] = db.get_setting("theme_updated_at", "")
                stats["cat_aesthetics"] = db.get_setting("cat_aesthetics", "off")
                stats["cat_updated_at"] = db.get_setting("cat_updated_at", "")
                self._send_json(200, stats)
                return

            if path == "/api/system/portable-bundle" and method == "GET":
                self._require_admin(user)
                TMP_DIR.mkdir(parents=True, exist_ok=True)
                bundle_path = TMP_DIR / f"sanourah-portable-{secrets.token_hex(4)}.tar.gz"
                include_bins = qparam("include_bins", "false").lower() == "true"

                def _tar_filter(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
                    if "__pycache__" in ti.name or ti.name.endswith(".pyc"):
                        return None
                    return ti

                try:
                    with tarfile.open(bundle_path, "w:gz", compresslevel=5) as tf:
                        for pyf in sorted(BASE_DIR.glob("*.py")):
                            tf.add(pyf, arcname=f"sanourah/{pyf.name}")
                        for aux in (
                            sorted(BASE_DIR.glob("*.sh"))
                            + sorted(BASE_DIR.glob("*.bat"))
                            + sorted(BASE_DIR.glob("*.md"))
                        ):
                            tf.add(aux, arcname=f"sanourah/{aux.name}")
                        if (BASE_DIR / "games").is_dir():
                            tf.add(BASE_DIR / "games", arcname="sanourah/games", filter=_tar_filter)
                        if (BASE_DIR / "static").is_dir():
                            tf.add(BASE_DIR / "static", arcname="sanourah/static")
                        mc_cli = BASE_DIR / "bin" / "mc"
                        if mc_cli.is_file():
                            tf.add(mc_cli, arcname="sanourah/bin/mc")
                        if include_bins and (BASE_DIR / "bin").is_dir():
                            for b in (BASE_DIR / "bin").iterdir():
                                if b.name != "mc" and not b.is_symlink():
                                    tf.add(b, arcname=f"sanourah/bin/{b.name}", filter=_tar_filter)
                    db.add_audit_log(actor, "system", f"Downloaded portable {_brand_name()} installer bundle")
                    self._stream_file_download(bundle_path, "sanourah-portable.tar.gz")
                finally:
                    bundle_path.unlink(missing_ok=True)
                return

            if path == "/api/java/install" and method == "POST":
                self._require_admin(user)
                major = int(self._read_json_body().get("major", 0))
                jbin = runtime_mgr.ensure_java(major)
                db.add_audit_log(actor, "system", f"Installed portable Java {major} JRE")
                self._send_json(200, {"major": major, "path": str(jbin)})
                return

            if path.startswith("/api/java/") and method == "DELETE":
                self._require_admin(user)
                major = int(path.split("/")[-1])
                if SRV_MGR.is_java_in_use(major):
                    self._send_error_json(409, f"Java {major} is in use by a running server.")
                    return
                runtime_mgr.remove_java(major)
                db.add_audit_log(actor, "system", f"Removed portable Java {major} JRE")
                self._send_json(200, {"removed": major})
                return

            # Minecraft versions, Java hint & Modrinth/CurseForge Discover
            if path == "/api/mc/versions" and method == "GET":
                sw = qparam("software", "paper")
                self._send_json(200, {"software": sw, "versions": mc_api.list_versions(sw)})
                return

            if path == "/api/mc/java-hint" and method == "GET":
                ver = qparam("version")
                sw = qparam("software")
                self._send_json(
                    200,
                    {"mc_version": ver, "software": sw, "java_major": mc_api.get_required_java_major(ver, sw)},
                )
                return

            if path == "/api/modrinth/tags" and method == "GET":
                self._send_json(200, mc_api.get_modrinth_tags())
                return

            if path == "/api/modrinth/search" and method == "GET":
                res = mc_api.search_modrinth_catalog(
                    query=qparam("q"),
                    project_type=qparam("project_type", "mod"),
                    mc_version=qparam("mc_version"),
                    loaders=qlist("loaders"),
                    categories=qlist("categories"),
                    environment=qparam("environment"),
                    open_source=qparam("open_source") == "true",
                    sort=qparam("sort", "downloads"),
                    limit=int(qparam("limit", "20")),
                    offset=int(qparam("offset", "0")),
                )
                self._send_json(200, res)
                return

            if path.startswith("/api/modrinth/project/") and path.endswith("/versions") and method == "GET":
                pid = urllib.parse.unquote(path.split("/")[4])
                versions = mc_api.get_modrinth_project_versions(
                    pid, loaders=qlist("loaders"), mc_version=qparam("mc_version")
                )
                self._send_json(200, {"versions": versions})
                return

            if path.startswith("/api/modpacks/modrinth/") and path.endswith("/versions") and method == "GET":
                pid = urllib.parse.unquote(path.split("/")[4])
                self._send_json(200, {"versions": mc_api.get_modrinth_pack_versions(pid)})
                return

            if path == "/api/curseforge/tags" and method == "GET":
                key = db.get_setting("curseforge_api_key", "")
                self._send_json(200, mc_api.get_curseforge_tags(key))
                return

            if path == "/api/curseforge/search" and method == "GET":
                key = db.get_setting("curseforge_api_key", "")
                res = mc_api.search_curseforge_catalog(
                    key,
                    query=qparam("q"),
                    class_id=int(qparam("class_id", "4471")),
                    mc_version=qparam("mc_version"),
                    loader=qparam("loader"),
                    category_id=int(qparam("category_id", "0")),
                    sort_field=int(qparam("sort", "2")),
                    limit=int(qparam("limit", "20")),
                    index=int(qparam("offset", "0")),
                )
                self._send_json(200, res)
                return

            if path.startswith("/api/modpacks/curseforge/") and path.endswith("/files") and method == "GET":
                key = db.get_setting("curseforge_api_key", "")
                mid = int(path.split("/")[4])
                self._send_json(200, {"files": mc_api.get_curseforge_files(key, mid)})
                return

            # Tunnel endpoints (Admin only)
            if path == "/api/tunnel/status" and method == "GET":
                self._require_admin(user)
                src = qparam("source", "all")
                self._send_json(
                    200,
                    {
                        "tunnel": TUN_MGR.get_status(),
                        "bore": TUN_MGR.bore.get_status(),
                        "network": tunnel_mgr.get_network_info(),
                        "logs": TUN_MGR.get_logs(src),
                    },
                )
                return

            if path == "/api/tunnel/logs" and method == "GET":
                self._require_admin(user)
                src = qparam("source", "all")
                self._send_json(200, {"source": src, "logs": TUN_MGR.get_logs(src)})
                return

            if path == "/api/tunnel/autostart" and method == "PUT":
                self._require_admin(user)
                enabled = bool(self._read_json_body().get("enabled", True))
                res_flag = TUN_MGR.set_auto_restore(enabled)
                db.add_audit_log(actor, "tunnel", f"Set tunnel auto-restore on boot to {res_flag}")
                self._send_json(200, {"auto_restore": res_flag})
                return

            if path == "/api/tunnel/start" and method == "POST":
                self._require_admin(user)
                st = TUN_MGR.start()
                db.add_audit_log(actor, "tunnel", "Started playit.gg daemon")
                self._send_json(200, {"tunnel": st})
                return

            if path == "/api/tunnel/stop" and method == "POST":
                self._require_admin(user)
                st = TUN_MGR.stop()
                db.add_audit_log(actor, "tunnel", "Stopped playit.gg daemon")
                self._send_json(200, {"tunnel": st})
                return

            if path == "/api/tunnel/reset" and method == "POST":
                self._require_admin(user)
                st = TUN_MGR.reset_secret()
                db.add_audit_log(actor, "tunnel", "Reset playit.gg secret")
                self._send_json(200, {"tunnel": st})
                return

            if path == "/api/tunnel/address" and method == "POST":
                self._require_admin(user)
                saved = TUN_MGR.set_public_address(str(self._read_json_body().get("address", "")))
                db.add_audit_log(actor, "tunnel", f"Updated public address to '{saved}'")
                self._send_json(200, {"public_address": saved})
                return

            if path == "/api/tunnel/bore/install" and method == "POST":
                self._require_admin(user)
                bst = TUN_MGR.bore.install_binary()
                db.add_audit_log(actor, "tunnel", "Installed bore.pub tunnel binary")
                self._send_json(200, {"bore": bst})
                return

            if path == "/api/tunnel/bore/start" and method == "POST":
                self._require_admin(user)
                port = int(self._read_json_body().get("port", 25565))
                bst = TUN_MGR.bore.start(port)
                db.add_audit_log(actor, "tunnel", f"Started bore.pub tunnel on port {port}")
                self._send_json(200, {"bore": bst})
                return

            if path == "/api/tunnel/bore/stop" and method == "POST":
                self._require_admin(user)
                body = self._read_json_body()
                raw_port = body.get("port")
                port = int(raw_port) if raw_port not in (None, "") else None
                bst = TUN_MGR.bore.stop(port)
                db.add_audit_log(
                    actor,
                    "tunnel",
                    f"Stopped bore.pub tunnel ({'port ' + str(port) if port else 'all ports'})",
                )
                self._send_json(200, {"bore": bst})
                return

            if path == "/api/tunnel/stream" and method == "GET":
                self._require_admin(user)
                history, q = TUN_MGR.subscribe_logs()

                def _tun_sse_auth() -> bool:
                    u_now = self._current_user()
                    return bool(u_now and u_now.get("role") == "admin")

                self._stream_sse(
                    history,
                    q,
                    TUN_MGR.unsubscribe_logs,
                    sequenced=False,
                    auth_check_fn=_tun_sse_auth,
                )
                return

            if path == "/api/games/catalog" and method == "GET":
                self._send_json(
                    200,
                    {
                        "games": games.get_catalog_for_ui(BASE_DIR),
                        "cgroups_available": runtime_mgr.has_systemd_user_cgroups(),
                    },
                )
                return

            if path == "/api/games/factorio/mods/search" and method == "GET":
                self._send_json(
                    200,
                    {
                        "results": games.factorio.search_factorio_mod_portal(
                            qparam("q"),
                            page_size=int(qparam("limit", "20") or 20),
                        )
                    },
                )
                return

            if path == "/api/templates" and method == "GET":
                self._send_json(200, {"templates": db.list_templates()})
                return

            if path == "/api/templates" and method == "POST":
                self._require_admin(user)
                created = SRV_MGR.create_server_from_template(self._read_json_body(), actor=actor)
                created["my_permissions"] = db.get_effective_permissions(user, created["id"])
                _attach_tunnel_meta(created)
                self._send_json(201, {"server": created})
                return

            if path.startswith("/api/templates/") and method == "DELETE":
                self._require_admin(user)
                tid = urllib.parse.unquote(path.split("/", 3)[3]).strip("/")
                if not tid or not db.delete_template(tid):
                    raise FileNotFoundError("Template not found.")
                db.add_audit_log(actor, "system", f"Deleted server template '{tid}'")
                self._send_json(200, {"deleted": tid})
                return

            # Servers collection & Imports
            if path == "/api/servers/next-port" and method == "GET":
                self._require_admin(user)
                sw = qparam("software", "").strip().lower()
                ad = games.get_adapter(sw)
                start_port = ad.default_port if ad else 25565
                self._send_json(200, {"port": db.get_next_available_port(start_port)})
                return

            if path == "/api/servers/bulk" and method == "POST":
                self._require_admin(user)
                body = self._read_json_body()
                res = SRV_MGR.bulk_action(str(body.get("action", "")), actor=actor)
                self._send_json(200, res)
                return

            if path == "/api/servers" and method == "GET":
                all_srvs = SRV_MGR.list_servers()
                visible = []
                for s in all_srvs:
                    perms = db.get_effective_permissions(user, s["id"])
                    if perms is not None:
                        s["my_permissions"] = perms
                        _attach_tunnel_meta(s)
                        if user.get("role") != "admin":
                            s.pop("action_token", None)
                        visible.append(s)
                self._send_json(200, {"servers": visible})
                return

            if path == "/api/servers" and method == "POST":
                self._require_admin(user)
                created = SRV_MGR.create_server(self._read_json_body(), actor=actor)
                created["my_permissions"] = db.get_effective_permissions(user, created["id"])
                _attach_tunnel_meta(created)
                self._send_json(201, {"server": created})
                return

            if path == "/api/servers/import-modrinth" and method == "POST":
                self._require_admin(user)
                created = SRV_MGR.create_from_modrinth_pack(self._read_json_body(), actor=actor)
                created["my_permissions"] = db.get_effective_permissions(user, created["id"])
                _attach_tunnel_meta(created)
                self._send_json(201, {"server": created})
                return

            if path == "/api/servers/import-curseforge" and method == "POST":
                self._require_admin(user)
                created = SRV_MGR.create_from_curseforge_pack(self._read_json_body(), actor=actor)
                created["my_permissions"] = db.get_effective_permissions(user, created["id"])
                _attach_tunnel_meta(created)
                self._send_json(201, {"server": created})
                return

            if path == "/api/servers/import-local" and method == "POST":
                self._require_admin(user)
                created = SRV_MGR.import_local_folder(self._read_json_body(), actor=actor)
                created["my_permissions"] = db.get_effective_permissions(user, created["id"])
                _attach_tunnel_meta(created)
                self._send_json(201, {"server": created})
                return

            if path == "/api/servers/import-url" and method == "POST":
                self._require_admin(user)
                body = self._read_json_body()
                created = SRV_MGR.import_server_archive(
                    body, source_url=str(body.get("url", "")), actor=actor
                )
                created["my_permissions"] = db.get_effective_permissions(user, created["id"])
                _attach_tunnel_meta(created)
                self._send_json(201, {"server": created})
                return

            if path == "/api/servers/import-upload" and method == "POST":
                self._require_admin(user)
                tmp_path = self._stream_body_to_temp_file(MAX_STREAM_UPLOAD)
                try:
                    payload = {
                        "name": qparam("name", "Imported Server"),
                        "software": qparam("software", "auto"),
                        "port": int(qparam("port", "25565")),
                        "memory_mb": int(qparam("memory_mb", "4096")),
                        "java_major": int(qparam("java_major", "21")),
                        "online_mode": qparam("online_mode", "true").lower() == "true",
                        "eula_accepted": qparam("eula_accepted", "false").lower() == "true",
                    }
                    created = SRV_MGR.import_server_archive(
                        payload,
                        local_file_path=tmp_path,
                        filename=qparam("filename", "server.zip"),
                        actor=actor,
                    )
                    created["my_permissions"] = db.get_effective_permissions(user, created["id"])
                    _attach_tunnel_meta(created)
                    self._send_json(201, {"server": created})
                except Exception:
                    tmp_path.unlink(missing_ok=True)
                    raise
                return

            # Individual server routes
            if path.startswith("/api/servers/"):
                rest = path[len("/api/servers/"):]
                parts = [p for p in rest.split("/") if p]
                if not parts:
                    self._send_error_json(404, "Not found")
                    return
                sid = urllib.parse.unquote(parts[0])
                sub = "/" + "/".join(parts[1:]) if len(parts) > 1 else ""

                if sub == "" and method == "GET":
                    perms = self._require_server_perm(user, sid)
                    srv = SRV_MGR.get_server(sid)
                    srv["my_permissions"] = perms
                    _attach_tunnel_meta(srv)
                    if user.get("role") != "admin":
                        srv.pop("action_token", None)
                    self._send_json(200, {"server": srv})
                    return

                if sub == "/icon" and method == "GET":
                    self._require_server_perm(user, sid)
                    ipath = SRV_MGR.get_server_icon_path(sid)
                    self._send_bytes(200, ipath.read_bytes(), "image/png", {"Cache-Control": "no-cache"})
                    return

                if sub == "/icon" and method == "POST":
                    self._require_admin(user)
                    tmp_path = self._stream_body_to_temp_file(2 * 1024 * 1024)
                    try:
                        res = SRV_MGR.save_server_icon(sid, tmp_path, actor=actor)
                        self._send_json(200, res)
                    except Exception:
                        tmp_path.unlink(missing_ok=True)
                        raise
                    return

                if sub == "/regenerate-token" and method == "POST":
                    self._require_admin(user)
                    SRV_MGR._require_server(sid)
                    new_tok = secrets.token_urlsafe(20)
                    db.update_server_fields(sid, action_token=new_tok)
                    db.add_audit_log(actor, "hook", f"Regenerated external token for '{sid}'")
                    self._send_json(200, {"action_token": new_tok})
                    return

                if sub == "/save-template" and method == "POST":
                    self._require_admin(user)
                    body = self._read_json_body()
                    tpl = SRV_MGR.save_server_as_template(sid, str(body.get("name", "")), actor=actor)
                    self._send_json(201, {"template": tpl})
                    return

                if sub == "/game-update/check" and method == "GET":
                    self._require_admin(user)
                    self._send_json(200, SRV_MGR.check_game_update(sid))
                    return

                if sub == "/game-update/apply" and method == "POST":
                    self._require_admin(user)
                    res = SRV_MGR.apply_game_update(sid, actor=actor)
                    if isinstance(res, dict) and isinstance(res.get("server"), dict):
                        res["server"]["my_permissions"] = db.get_effective_permissions(user, sid)
                        _attach_tunnel_meta(res["server"])
                    self._send_json(200, res)
                    return

                if sub == "/palworld/update-check" and method == "GET":
                    self._require_admin(user)
                    self._send_json(200, SRV_MGR.check_palworld_updates(sid))
                    return

                if sub == "/palworld/update" and method == "POST":
                    self._require_admin(user)
                    srv = SRV_MGR.request_palworld_update(sid, actor=actor)
                    srv["my_permissions"] = db.get_effective_permissions(user, sid)
                    _attach_tunnel_meta(srv)
                    self._send_json(200, {"server": srv})
                    return

                if sub == "/reinstall" and method == "POST":
                    self._require_admin(user)
                    body = self._read_json_body()
                    srv = SRV_MGR.reinstall_server(
                        sid,
                        software=body.get("software"),
                        mc_version=body.get("mc_version"),
                        actor=actor,
                    )
                    srv["my_permissions"] = db.get_effective_permissions(user, sid)
                    _attach_tunnel_meta(srv)
                    self._send_json(200, {"server": srv})
                    return

                if sub == "/clone" and method == "POST":
                    self._require_admin(user)
                    body = self._read_json_body()
                    cloned = SRV_MGR.clone_server(
                        sid, str(body.get("name", "")), int(body.get("port", 25565)), actor=actor
                    )
                    cloned["my_permissions"] = db.get_effective_permissions(user, cloned["id"])
                    _attach_tunnel_meta(cloned)
                    self._send_json(201, {"server": cloned})
                    return

                if sub == "/reset-world" and method == "POST":
                    self._require_admin(user)
                    body = self._read_json_body()
                    dim = str(body.get("dimension", "all"))
                    self._send_json(200, SRV_MGR.reset_world(sid, dimension=dim, actor=actor))
                    return

                if sub == "/metrics" and method == "GET":
                    self._require_server_perm(user, sid)
                    self._send_json(200, SRV_MGR.get_server_metrics(sid))
                    return

                if sub == "/configs" and method == "GET":
                    self._require_server_perm(user, sid, "can_files")
                    self._send_json(200, {"configs": SRV_MGR.list_quick_configs(sid)})
                    return

                if sub == "/logs/share" and method == "POST":
                    self._require_server_perm(user, sid, "can_console")
                    body = self._read_json_body()
                    res = SRV_MGR.share_log_mclogs(sid, str(body.get("crash_report", "")))
                    db.add_audit_log(actor, "server", f"Shared log to mclo.gs for '{sid}'")
                    self._send_json(200, res)
                    return

                # Archived Logs Viewer & Cross-Archive Search (requires can_console)
                if sub == "/archived-logs" and method == "GET":
                    self._require_server_perm(user, sid, "can_console")
                    self._send_json(200, {"files": SRV_MGR.list_archived_logs(sid)})
                    return

                if sub == "/archived-logs/view" and method == "GET":
                    self._require_server_perm(user, sid, "can_console")
                    res = SRV_MGR.read_archived_log(
                        sid,
                        qparam("file", "latest.log"),
                        query=qparam("q"),
                        level=qparam("level"),
                        limit=int(qparam("limit", "500") or 500),
                        tail=qparam("tail", "true").lower() != "false",
                    )
                    self._send_json(200, res)
                    return

                if sub == "/archived-logs/search" and method == "GET":
                    self._require_server_perm(user, sid, "can_console")
                    res = SRV_MGR.search_archived_logs(
                        sid,
                        query=qparam("q"),
                        level=qparam("level"),
                        max_matches=int(qparam("limit", "200") or 200),
                    )
                    self._send_json(200, res)
                    return

                if sub == "/archived-logs/download" and method == "GET":
                    self._require_server_perm(user, sid, "can_console")
                    fpath = SRV_MGR.get_archived_log_path(sid, qparam("file", "latest.log"))
                    self._stream_file_download(fpath, fpath.name)
                    return

                # In-Place Modpack Updater
                if sub == "/modpack/updates" and method == "GET":
                    self._require_server_perm(user, sid, "can_mods")
                    self._send_json(200, SRV_MGR.check_modpack_updates(sid))
                    return

                if sub == "/modpack/link" and method == "POST":
                    self._require_admin(user)
                    body = self._read_json_body()
                    srv = SRV_MGR.link_modpack(
                        sid,
                        str(body.get("pack_source", "")),
                        str(body.get("pack_id", "")),
                        str(body.get("pack_version_id", "")),
                        str(body.get("pack_version_name", "")),
                        actor=actor,
                    )
                    self._send_json(200, {"server": _sanitize_server_for_user(srv, user)})
                    return

                if sub == "/modpack/update" and method == "POST":
                    self._require_admin(user)
                    body = self._read_json_body()
                    srv = SRV_MGR.update_modpack(
                        sid,
                        version_id=str(body.get("version_id", "")),
                        preserve_configs=bool(body.get("preserve_configs", True)),
                        pack_source=str(body.get("pack_source", "")),
                        pack_id=str(body.get("pack_id", "")),
                        actor=actor,
                    )
                    self._send_json(200, {"server": _sanitize_server_for_user(srv, user)})
                    return

                # Custom Scheduled Tasks (Crafty / Apex / Pterodactyl style)
                if sub == "/schedules" and method == "GET":
                    self._require_server_perm(user, sid)
                    self._send_json(200, {"schedules": db.list_schedules(sid)})
                    return

                if sub == "/schedules" and method == "POST":
                    self._require_admin(user)
                    SRV_MGR.get_server(sid)
                    body = self._read_json_body()
                    created = db.create_schedule(
                        sid,
                        name=str(body.get("name", "")),
                        action=str(body.get("action", "command")),
                        payload=str(body.get("payload", "")),
                        schedule_type=str(body.get("schedule_type", "interval")),
                        interval_minutes=int(body.get("interval_minutes") or 60),
                        run_time=str(body.get("run_time", "04:00")),
                        enabled=bool(body.get("enabled", True)),
                    )
                    db.add_audit_log(actor, "scheduler", f"Created scheduled task '{created['name']}' on '{sid}'")
                    self._send_json(201, {"schedule": created})
                    return

                if sub.startswith("/schedules/") and len(parts) >= 3:
                    self._require_admin(user)
                    sched_id = int(parts[2])
                    sact = parts[3] if len(parts) > 3 else ""
                    existing = db.get_schedule(sched_id)
                    if not existing or existing["server_id"] != sid:
                        raise FileNotFoundError("Scheduled task not found.")
                    if sact == "run" and method == "POST":
                        self._send_json(200, SRV_MGR.run_schedule_now(sid, sched_id, actor=actor))
                        return
                    if sact == "" and method == "PUT":
                        updated = db.update_schedule(sched_id, self._read_json_body())
                        db.add_audit_log(actor, "scheduler", f"Updated scheduled task '{updated['name']}' on '{sid}'")
                        self._send_json(200, {"schedule": updated})
                        return
                    if sact == "" and method == "DELETE":
                        db.delete_schedule(sched_id)
                        db.add_audit_log(actor, "scheduler", f"Deleted scheduled task '{existing['name']}' on '{sid}'")
                        self._send_json(200, {"deleted": sched_id})
                        return

                # World Manager (Apex Hosting & Aternos style)
                if sub == "/worlds" and method == "GET":
                    self._require_server_perm(user, sid, "can_files")
                    self._send_json(200, SRV_MGR.list_worlds(sid))
                    return

                if sub == "/worlds/download" and method == "GET":
                    self._require_server_perm(user, sid, "can_files")
                    zip_path, dl_name = SRV_MGR.zip_world(sid, qparam("name"))
                    try:
                        self._stream_file_download(zip_path, dl_name)
                    finally:
                        zip_path.unlink(missing_ok=True)
                    return

                if sub == "/worlds/upload" and method == "POST":
                    self._require_admin(user)
                    tmp_path = self._stream_body_to_temp_file(MAX_STREAM_UPLOAD)
                    try:
                        res = SRV_MGR.upload_world(
                            sid,
                            qparam("name", "uploaded_world"),
                            tmp_path,
                            make_active=qparam("active", "true").lower() == "true",
                            actor=actor,
                        )
                        self._send_json(200, res)
                    finally:
                        tmp_path.unlink(missing_ok=True)
                    return

                if sub == "/worlds/switch" and method == "POST":
                    self._require_admin(user)
                    body = self._read_json_body()
                    self._send_json(200, SRV_MGR.switch_world(sid, str(body.get("name", "")), actor=actor))
                    return

                if sub == "/worlds/reset" and method == "POST":
                    self._require_admin(user)
                    body = self._read_json_body()
                    dim = str(body.get("dimension", "all"))
                    self._send_json(200, SRV_MGR.reset_world(sid, dimension=dim, actor=actor))
                    return

                if sub == "" and method == "DELETE":
                    self._require_admin(user)
                    SRV_MGR.delete_server(sid, actor=actor)
                    self._send_json(200, {"deleted": sid})
                    return

                if sub == "/config" and method == "PUT":
                    self._require_admin(user)
                    srv = SRV_MGR.update_server_config(sid, self._read_json_body(), actor=actor)
                    srv["my_permissions"] = db.get_effective_permissions(user, sid)
                    _attach_tunnel_meta(srv)
                    self._send_json(200, {"server": srv})
                    return

                if sub == "/backup-schedule" and method == "PUT":
                    self._require_server_perm(user, sid, "can_backups")
                    body = self._read_json_body()
                    allowed = {
                        k: body[k]
                        for k in ("backup_enabled", "backup_interval_hours", "backup_keep_count", "backup_nas_mode")
                        if k in body
                    }
                    srv = SRV_MGR.update_server_config(sid, allowed, actor=actor)
                    srv["my_permissions"] = db.get_effective_permissions(user, sid)
                    _sanitize_server_for_user(srv, user)
                    self._send_json(200, {"server": srv})
                    return

                if sub == "/detect-launch" and method == "POST":
                    self._require_admin(user)
                    srv = SRV_MGR.detect_and_save_launch(sid, actor=actor)
                    srv["my_permissions"] = db.get_effective_permissions(user, sid)
                    _sanitize_server_for_user(srv, user)
                    self._send_json(200, {"server": srv})
                    return

                if sub == "/start" and method == "POST":
                    self._require_server_perm(user, sid, "can_start_stop")
                    self._send_json(200, {"server": _sanitize_server_for_user(SRV_MGR.start_server(sid, actor=actor), user)})
                    return

                if sub == "/stop" and method == "POST":
                    self._require_server_perm(user, sid, "can_start_stop")
                    self._send_json(200, {"server": _sanitize_server_for_user(SRV_MGR.stop_server(sid, actor=actor), user)})
                    return

                if sub == "/restart" and method == "POST":
                    self._require_server_perm(user, sid, "can_start_stop")
                    self._send_json(200, {"server": _sanitize_server_for_user(SRV_MGR.restart_server(sid, actor=actor), user)})
                    return

                if sub == "/kill" and method == "POST":
                    self._require_server_perm(user, sid, "can_start_stop")
                    self._send_json(200, {"server": _sanitize_server_for_user(SRV_MGR.kill_server(sid, actor=actor), user)})
                    return

                if sub == "/command" and method == "POST":
                    self._require_server_perm(user, sid, "can_console")
                    SRV_MGR.send_command(sid, str(self._read_json_body().get("command", "")))
                    self._send_json(200, {"ok": True})
                    return

                if sub == "/console" and method == "GET":
                    self._require_server_perm(user, sid, "can_console")
                    self._send_json(200, {"lines": SRV_MGR.get_console_snapshot(sid)})
                    return

                if sub == "/console/clear" and method == "POST":
                    self._require_server_perm(user, sid, "can_console")
                    SRV_MGR.clear_console(sid)
                    self._send_json(200, {"ok": True})
                    return

                if sub == "/console/download" and method == "GET":
                    self._require_server_perm(user, sid, "can_console")
                    raw_log, dl_name = SRV_MGR.get_latest_log_bytes(sid)
                    safe_dl = os.path.basename(dl_name).replace('"', "")
                    self._send_bytes(
                        200,
                        raw_log,
                        "text/plain; charset=utf-8",
                        {"Content-Disposition": f'attachment; filename="{safe_dl}"'},
                    )
                    return

                if sub == "/console/stream" and method == "GET":
                    self._require_server_perm(user, sid, "can_console")
                    since_raw = self.headers.get("Last-Event-ID") or qparam("since", "0")
                    try:
                        since_seq = max(0, int(since_raw))
                    except ValueError:
                        since_seq = 0
                    history, q = SRV_MGR.subscribe_console(sid, since_seq=since_seq)

                    def _console_sse_auth() -> bool:
                        u_now = self._current_user()
                        if not u_now:
                            return False
                        p_now = db.get_effective_permissions(u_now, sid)
                        return bool(p_now and p_now.get("can_console"))

                    self._stream_sse(
                        history,
                        q,
                        lambda q_item: SRV_MGR.unsubscribe_console(sid, q_item),
                        sequenced=True,
                        auth_check_fn=_console_sse_auth,
                    )
                    return

                if sub == "/crash-reports" and method == "GET":
                    self._require_server_perm(user, sid, "can_console")
                    self._send_json(200, {"reports": SRV_MGR.list_crash_reports(sid)})
                    return

                # AI Assistant
                if sub == "/ai/diagnose" and method == "POST":
                    perms = self._require_server_perm(user, sid, "can_console")
                    srv = SRV_MGR.get_server(sid)
                    lines = SRV_MGR.get_console_snapshot(sid)
                    body = self._read_json_body()
                    crash_rep = str(body.get("crash_report", ""))
                    self._send_json(
                        200,
                        ai_mgr.diagnose_server(
                            srv,
                            lines,
                            server_dir=SRV_MGR.server_dir(sid),
                            crash_report_name=crash_rep,
                            include_files=bool(perms.get("can_files")),
                            include_mods=bool(perms.get("can_mods")),
                        ),
                    )
                    return

                if sub == "/ai/chat" and method == "POST":
                    perms = self._require_server_perm(user, sid, "can_console")
                    srv = SRV_MGR.get_server(sid)
                    lines = SRV_MGR.get_console_snapshot(sid)
                    body = self._read_json_body()
                    prompt = str(body.get("prompt", ""))
                    crash_rep = str(body.get("crash_report", ""))
                    hist = body.get("history") if isinstance(body.get("history"), list) else None
                    self._send_json(
                        200,
                        ai_mgr.ask_ai(
                            srv,
                            lines,
                            prompt,
                            server_dir=SRV_MGR.server_dir(sid),
                            history=hist,
                            crash_report_name=crash_rep,
                            include_files=bool(perms.get("can_files")),
                            include_mods=bool(perms.get("can_mods")),
                        ),
                    )
                    return

                if sub == "/properties" and method == "GET":
                    self._require_server_perm(user, sid, "can_files")
                    self._send_json(200, SRV_MGR.read_properties(sid))
                    return

                if sub == "/properties" and method == "PUT":
                    self._require_server_perm(user, sid, "can_files")
                    is_admin = user.get("role") == "admin"
                    self._send_json(
                        200,
                        SRV_MGR.write_properties(sid, self._read_json_body(), actor=actor, is_admin=is_admin),
                    )
                    return

                if sub == "/players" and method == "GET":
                    self._require_server_perm(user, sid, "can_console")
                    self._send_json(200, SRV_MGR.read_players(sid))
                    return

                if sub == "/players/action" and method == "POST":
                    self._require_server_perm(user, sid, "can_console")
                    body = self._read_json_body()
                    cmd = SRV_MGR.player_action(
                        sid,
                        str(body.get("action", "")),
                        str(body.get("player", "")),
                        str(body.get("reason", "")),
                        actor=actor,
                    )
                    self._send_json(200, {"ok": True, "command": cmd})
                    return

                # Addons (Mods / Plugins / Datapacks / Resourcepacks / Shaders)
                if sub == "/addons" and method == "GET":
                    self._require_server_perm(user, sid, "can_mods")
                    self._send_json(200, SRV_MGR.list_addons(sid))
                    return

                if sub == "/addons" and method == "DELETE":
                    self._require_server_perm(user, sid, "can_mods")
                    fname = qparam("filename")
                    SRV_MGR.delete_addon(sid, fname, actor=actor)
                    self._send_json(200, {"deleted": fname})
                    return

                if sub == "/addons/download" and method == "GET":
                    self._require_server_perm(user, sid, "can_mods")
                    fpath = SRV_MGR.get_addon_path(sid, qparam("filename"))
                    self._stream_file_download(fpath, fpath.name)
                    return

                if sub == "/addons/download-all" and method == "GET":
                    self._require_server_perm(user, sid, "can_mods")
                    zip_path, dl_name = SRV_MGR.build_addons_zip(sid)
                    try:
                        self._stream_file_download(zip_path, dl_name)
                    finally:
                        zip_path.unlink(missing_ok=True)
                    return

                if sub == "/addons/install" and method == "POST":
                    self._require_server_perm(user, sid, "can_mods")
                    body = self._read_json_body()
                    res = SRV_MGR.install_modrinth_addon(
                        sid,
                        str(body.get("project_id", "")),
                        version_id=str(body.get("version_id", "")),
                        project_type=str(body.get("project_type", "")),
                        install_deps=bool(body.get("install_deps", True)),
                        actor=actor,
                    )
                    self._send_json(200, res)
                    return

                if sub == "/addons/check-updates" and method == "POST":
                    self._require_server_perm(user, sid, "can_mods")
                    self._send_json(200, SRV_MGR.check_modrinth_addon_updates(sid))
                    return

                if sub == "/addons/apply-update" and method == "POST":
                    self._require_server_perm(user, sid, "can_mods")
                    body = self._read_json_body()
                    res = SRV_MGR.apply_modrinth_addon_update(
                        sid,
                        str(body.get("old_filename", "")),
                        str(body.get("project_id", "")),
                        str(body.get("version_id", "")),
                        actor=actor,
                    )
                    self._send_json(200, res)
                    return

                if sub == "/addons/curseforge/search" and method == "GET":
                    self._require_server_perm(user, sid, "can_mods")
                    srv = SRV_MGR.get_server(sid)
                    key = db.get_setting("curseforge_api_key", "")
                    default_cls = 5 if srv["software"] in ("paper", "purpur", "velocity") else 6
                    cls_id = int(qparam("class_id") or default_cls)
                    sw = qparam("loader") or (
                        srv["software"]
                        if cls_id == 6 and srv["software"] in ("fabric", "neoforge", "forge")
                        else ""
                    )
                    mc_v = qparam("mc_version")
                    if not mc_v and cls_id in (5, 6) and srv["software"] != "velocity" and srv["mc_version"] != "custom":
                        mc_v = srv["mc_version"]
                    cat = mc_api.search_curseforge_catalog(
                        key,
                        query=qparam("q"),
                        class_id=cls_id,
                        mc_version=mc_v,
                        loader=sw,
                        category_id=int(qparam("category_id", "0")),
                        sort_field=int(qparam("sort", "2")),
                        limit=int(qparam("limit", "20")),
                        index=int(qparam("offset", "0")),
                    )
                    self._send_json(200, {"results": cat["hits"], "total_hits": cat["total_hits"]})
                    return

                if sub == "/addons/curseforge/install" and method == "POST":
                    self._require_server_perm(user, sid, "can_mods")
                    body = self._read_json_body()
                    mid = int(body.get("mod_id", 0))
                    fid = int(body["file_id"]) if body.get("file_id") else None
                    cls_id = int(body.get("class_id", 0) or 0)
                    self._send_json(
                        200,
                        SRV_MGR.install_curseforge_addon(sid, mid, fid, class_id=cls_id, actor=actor),
                    )
                    return

                if sub == "/addons/toggle" and method == "POST":
                    self._require_server_perm(user, sid, "can_mods")
                    fname = str(self._read_json_body().get("filename", ""))
                    self._send_json(200, SRV_MGR.toggle_addon(sid, fname, actor=actor))
                    return

                if sub == "/addons/upload" and method == "POST":
                    self._require_server_perm(user, sid, "can_mods")
                    tmp_path = self._stream_body_to_temp_file(250 * 1024 * 1024)
                    try:
                        res = SRV_MGR.save_uploaded_addon(
                            sid, qparam("filename"), tmp_path, actor=actor, target_subdir=qparam("target", "")
                        )
                        self._send_json(200, res)
                    except Exception:
                        tmp_path.unlink(missing_ok=True)
                        raise
                    return

                if sub == "/addons/url" and method == "POST":
                    self._require_server_perm(user, sid, "can_mods")
                    body = self._read_json_body()
                    res = SRV_MGR.install_palworld_mod_url(
                        sid,
                        str(body.get("url", "")),
                        target_subdir=str(body.get("target", "")),
                        actor=actor,
                    )
                    self._send_json(200, res)
                    return

                # Backups
                if sub == "/backups" and method == "GET":
                    self._require_server_perm(user, sid, "can_backups")
                    self._send_json(200, {"backups": SRV_MGR.list_backups(sid)})
                    return

                if sub == "/backups" and method == "POST":
                    self._require_server_perm(user, sid, "can_backups")
                    self._send_json(201, {"backup": SRV_MGR.create_backup(sid, actor=actor)})
                    return

                if sub == "/backups/upload" and method == "POST":
                    # Admin-only: uploaded .tar.gz archives can replace server JARs/scripts/mods
                    self._require_admin(user)
                    tmp_path = self._stream_body_to_temp_file(MAX_STREAM_UPLOAD)
                    try:
                        res = SRV_MGR.save_uploaded_backup(sid, qparam("filename", "backup.tar.gz"), tmp_path, actor=actor)
                        self._send_json(201, {"backup": res})
                    except Exception:
                        tmp_path.unlink(missing_ok=True)
                        raise
                    return

                if sub.startswith("/backups/") and len(parts) >= 3:
                    self._require_server_perm(user, sid, "can_backups")
                    bname = urllib.parse.unquote(parts[2])
                    baction = parts[3] if len(parts) > 3 else ""
                    if baction == "download" and method == "GET":
                        bpath = SRV_MGR.get_backup_path(sid, bname)
                        self._stream_file_download(bpath, bpath.name)
                        return
                    if baction == "sync" and method == "POST":
                        self._require_admin(user)
                        bpath = SRV_MGR.get_backup_path(sid, bname)
                        self._send_json(200, cloud_backup.upload_backup(sid, bpath, actor=actor))
                        return
                    if baction == "restore" and method == "POST":
                        self._require_admin(user)
                        body = self._read_json_body()
                        create_snap = bool(body.get("create_snapshot", True))
                        res = SRV_MGR.restore_backup(sid, bname, actor=actor, create_snapshot=create_snap)
                        self._send_json(200, res)
                        return
                    if baction == "" and method == "DELETE":
                        SRV_MGR.delete_backup(sid, bname, actor=actor)
                        self._send_json(200, {"deleted": bname})
                        return

                # Files
                if sub == "/files" and method == "GET":
                    self._require_server_perm(user, sid, "can_files")
                    self._send_json(200, SRV_MGR.list_files(sid, qparam("path")))
                    return

                if sub == "/files" and method == "DELETE":
                    self._require_server_perm(user, sid, "can_files")
                    rel = qparam("path")
                    SRV_MGR.delete_path(sid, rel, is_admin=(user.get("role") == "admin"))
                    self._send_json(200, {"deleted": rel})
                    return

                if sub == "/files/content" and method == "GET":
                    self._require_server_perm(user, sid, "can_files")
                    self._send_json(200, SRV_MGR.read_text_file(sid, qparam("path")))
                    return

                if sub == "/files/content" and method == "PUT":
                    self._require_server_perm(user, sid, "can_files")
                    body = self._read_json_body()
                    SRV_MGR.write_text_file(
                        sid,
                        str(body.get("path", "")),
                        str(body.get("content", "")),
                        is_admin=(user.get("role") == "admin"),
                    )
                    self._send_json(200, {"ok": True})
                    return

                if sub == "/files/create" and method == "POST":
                    self._require_server_perm(user, sid, "can_files")
                    body = self._read_json_body()
                    created = SRV_MGR.create_text_file(
                        sid,
                        str(body.get("dir", "")),
                        str(body.get("name", "")),
                        str(body.get("content", "")),
                        is_admin=(user.get("role") == "admin"),
                    )
                    self._send_json(201, created)
                    return

                if sub == "/files/upload" and method == "POST":
                    self._require_server_perm(user, sid, "can_files")
                    tmp_path = self._stream_body_to_temp_file(MAX_STREAM_UPLOAD)
                    try:
                        res = SRV_MGR.save_uploaded_file(
                            sid,
                            qparam("dir"),
                            qparam("filename"),
                            tmp_path,
                            is_admin=(user.get("role") == "admin"),
                        )
                        self._send_json(200, res)
                    except Exception:
                        tmp_path.unlink(missing_ok=True)
                        raise
                    return

                if sub == "/files/download" and method == "GET":
                    self._require_server_perm(user, sid, "can_files")
                    fpath = SRV_MGR.get_file_download_path(sid, qparam("path"))
                    self._stream_file_download(fpath, fpath.name)
                    return

                if sub == "/files/mkdir" and method == "POST":
                    self._require_server_perm(user, sid, "can_files")
                    body = self._read_json_body()
                    SRV_MGR.create_dir(sid, str(body.get("dir", "")), str(body.get("name", "")))
                    self._send_json(200, {"ok": True})
                    return

                if sub == "/files/rename" and method == "POST":
                    self._require_server_perm(user, sid, "can_files")
                    body = self._read_json_body()
                    SRV_MGR.rename_path(
                        sid,
                        str(body.get("path", "")),
                        str(body.get("new_name", "")),
                        is_admin=(user.get("role") == "admin"),
                    )
                    self._send_json(200, {"ok": True})
                    return

                if sub == "/files/unzip" and method == "POST":
                    self._require_server_perm(user, sid, "can_files")
                    body = self._read_json_body()
                    count = SRV_MGR.unzip_file(
                        sid, str(body.get("path", "")), is_admin=(user.get("role") == "admin")
                    )
                    self._send_json(200, {"extracted": count})
                    return

                if sub == "/files/zip" and method == "POST":
                    self._require_server_perm(user, sid, "can_files")
                    body = self._read_json_body()
                    res = SRV_MGR.zip_path(sid, str(body.get("path", "")))
                    self._send_json(200, res)
                    return

                if sub == "/clean-logs" and method == "POST":
                    self._require_server_perm(user, sid, "can_files")
                    self._send_json(200, SRV_MGR.clean_logs(sid))
                    return

            self._send_error_json(404, "API endpoint not found.")

        except FileNotFoundError as exc:
            self._send_error_json(404, str(exc))
        except PermissionError as exc:
            self._send_error_json(403, str(exc))
        except (ValueError, RuntimeError, TypeError) as exc:
            self._send_error_json(400, str(exc))
        except Exception as exc:
            print(f"[{_brand_name()} Beta] Unhandled error on {method} {path}: {exc}", file=sys.stderr)
            try:
                self._send_error_json(500, "Internal server error.")
            except Exception:
                pass


def main() -> None:
    db.init_db()
    if not db.get_setting("theme_updated_at", ""):
        db.set_setting("theme_updated_at", str(int(time.time() * 1000)))
    if not db.get_setting("cat_updated_at", ""):
        db.set_setting("cat_updated_at", str(int(time.time() * 1000)))
    host = os.environ.get("SANOURAH_HOST") or os.environ.get("CRAFTY_NEKO_HOST", "0.0.0.0")
    port = int(
        os.environ.get("SANOURAH_PORT")
        or os.environ.get("CRAFTY_NEKO_PORT")
        or db.get_setting("panel_port", "8081")
        or 8081
    )
    last_good_port = port
    shutdown_once = threading.Event()

    def _shutdown_watcher() -> None:
        shutdown_once.wait()
        print(f"[{_brand_name()} Beta] Shutting down tunnels and servers...", flush=True)
        with _SERVER_CTRL["lock"]:
            _SERVER_CTRL["stopping"] = True
            _SERVER_CTRL["rebind_port"] = None
            cur_srv = _SERVER_CTRL.get("server")
        try:
            TUN_MGR.stop_all()
        except Exception:
            pass
        try:
            SRV_MGR.stop_all()
        except Exception:
            pass
        if cur_srv is not None:
            threading.Thread(target=cur_srv.shutdown, daemon=True).start()

    threading.Thread(target=_shutdown_watcher, daemon=True).start()

    def _graceful_shutdown(*_args: Any) -> None:
        # Async-signal-safe: only wake up the dedicated shutdown watcher thread.
        shutdown_once.set()

    try:
        signal.signal(signal.SIGTERM, _graceful_shutdown)
    except Exception:
        pass
    signal.signal(signal.SIGINT, _graceful_shutdown)

    while True:
        with _SERVER_CTRL["lock"]:
            if _SERVER_CTRL["stopping"]:
                break
            _SERVER_CTRL["rebind_port"] = None
            try:
                server = SanourahHTTPServer((host, port), SanourahHandler)
            except OSError as exc:
                if port != last_good_port:
                    print(
                        f"[{_brand_name()} Beta] Failed to bind port {port} ({exc}); reverting to {last_good_port}...",
                        file=sys.stderr,
                        flush=True,
                    )
                    port = last_good_port
                    db.set_setting("panel_port", str(last_good_port))
                    server = SanourahHTTPServer((host, port), SanourahHandler)
                else:
                    raise
            last_good_port = port
            _SERVER_CTRL["host"] = host
            _SERVER_CTRL["port"] = port
            _SERVER_CTRL["server"] = server

        print(f"[{_brand_name()} v{_brand_version()} Beta] Listening on http://{host}:{port}", flush=True)
        try:
            server.serve_forever()
        finally:
            try:
                server.server_close()
            except Exception:
                pass

        with _SERVER_CTRL["lock"]:
            _SERVER_CTRL["server"] = None
            next_port = _SERVER_CTRL.get("rebind_port")
            if _SERVER_CTRL["stopping"] or not next_port:
                break
            port = int(next_port)
            _SERVER_CTRL["rebind_port"] = None
        print(f"[{_brand_name()} Beta] Switching HTTP listener live to port {port}...", flush=True)


if __name__ == "__main__":
    main()
