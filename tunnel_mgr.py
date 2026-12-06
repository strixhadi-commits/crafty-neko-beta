"""playit.gg v2, bore.pub TCP tunnel (with auto-installer), ZeroTier status, and LAN/public IP lookup."""

from __future__ import annotations

import io
import ipaddress
import json
import os
import platform
import queue
import re
import secrets
import shutil
import socket
import subprocess
import tarfile
import threading
import time
import urllib.request
import zipfile
from collections import deque
from pathlib import Path
from typing import Any

import db
import runtime_mgr

BASE_DIR = Path(__file__).resolve().parent
BIN_DIR = BASE_DIR / "bin"
DATA_DIR = BASE_DIR / "data"
IS_WINDOWS = os.name == "nt"

_EXT = ".exe" if IS_WINDOWS else ""
PLAYITD_BIN = BIN_DIR / f"playitd{_EXT}"
PLAYIT_CLI_BIN = BIN_DIR / f"playit{_EXT}"
BORE_BIN = BIN_DIR / f"bore{_EXT}"
SECRET_PATH = DATA_DIR / "playit.toml"
SOCKET_PATH = DATA_DIR / "playit.sock"

CLAIM_URL_RE = re.compile(r"https://playit\.gg/claim/[A-Za-z0-9_-]+")
TUNNEL_ADDR_RE = re.compile(
    r"\b([a-zA-Z0-9-]+\.(?:gl\.joinmc\.link|joinmc\.link|at\.ply\.gg|playit\.gg)(?::\d+)?)\b"
)
BORE_ADDR_RE = re.compile(r"listening at ([a-zA-Z0-9.-]+:\d+)")

_NET_LOCK = threading.Lock()
_PUBLIC_IP_CACHE: tuple[float, str] = (0.0, "")


def _resolve_bore_bin() -> Path | None:
    if BORE_BIN.is_file():
        return BORE_BIN
    found = shutil.which("bore")
    return Path(found) if found else None


def get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def get_public_ip(force: bool = False) -> str:
    global _PUBLIC_IP_CACHE
    now = time.time()
    with _NET_LOCK:
        ts, cached = _PUBLIC_IP_CACHE
        if not force and cached and (now - ts) < 1800:
            return cached
    try:
        req = urllib.request.Request(
            "https://api.ipify.org",
            headers={"User-Agent": runtime_mgr.USER_AGENT},
        )
        with runtime_mgr.safe_urlopen(req, timeout=4, allow_private=False, require_https=True) as resp:
            ip = resp.read(64).decode("utf-8").strip()
        if ip:
            ipaddress.ip_address(ip)
            with _NET_LOCK:
                _PUBLIC_IP_CACHE = (now, ip)
            return ip
    except Exception:
        pass
    with _NET_LOCK:
        return _PUBLIC_IP_CACHE[1]


_ZT_CACHE: tuple[float, dict[str, Any]] = (0.0, {})
_ZT_LOG_CACHE: tuple[float, list[str]] = (0.0, [])


def get_zerotier_info(force: bool = False) -> dict[str, Any]:
    """Detect installed zerotier-one daemon and any joined zt* IPv4 addresses (cached 6s)."""
    global _ZT_CACHE
    now = time.time()
    with _NET_LOCK:
        ts, cached = _ZT_CACHE
        if not force and cached and (now - ts) < 6.0:
            return cached

    if IS_WINDOWS:
        info = {"installed": bool(shutil.which("zerotier-cli")), "active": False, "ips": []}
        with _NET_LOCK:
            _ZT_CACHE = (now, info)
        return info

    installed = Path("/usr/sbin/zerotier-cli").is_file() or Path("/usr/bin/zerotier-cli").is_file()
    active = False
    if installed:
        try:
            res = subprocess.run(
                ["systemctl", "is-active", "zerotier-one"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            active = res.stdout.strip() == "active"
        except Exception:
            pass

    zt_ips: list[dict[str, str]] = []
    try:
        res = subprocess.run(
            ["ip", "-4", "-j", "addr"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if res.returncode == 0 and res.stdout.strip():
            ifaces = json.loads(res.stdout)
            for iface in ifaces:
                ifname = iface.get("ifname", "")
                if ifname.startswith("zt"):
                    for addr in iface.get("addr_info", []):
                        ip = addr.get("local")
                        if ip:
                            zt_ips.append({"iface": ifname, "ip": ip})
    except Exception:
        pass

    info = {
        "installed": installed,
        "active": active,
        "ips": zt_ips,
    }
    with _NET_LOCK:
        _ZT_CACHE = (now, info)
    return info


def get_zerotier_logs() -> list[str]:
    """Read recent zerotier-one systemd journal lines plus active interface summary."""
    global _ZT_LOG_CACHE
    now = time.time()
    with _NET_LOCK:
        ts, cached = _ZT_LOG_CACHE
        if cached and (now - ts) < 4.0:
            return list(cached)

    lines: list[str] = []
    if IS_WINDOWS:
        lines.append("[ZeroTier] Manage ZeroTier from the Windows system tray app or `zerotier-cli`.")
    else:
        zt = get_zerotier_info()
        if not zt.get("installed"):
            lines.append("[ZeroTier] zerotier-one is not installed on this VM.")
        else:
            state_lbl = "active (running)" if zt.get("active") else "inactive"
            ip_desc = ", ".join(f"{x['iface']}={x['ip']}" for x in zt.get("ips", [])) or "none joined yet"
            lines.append(f"[ZeroTier] Service: {state_lbl} | Managed IPs: {ip_desc}")
            try:
                proc = subprocess.run(
                    ["journalctl", "-u", "zerotier-one", "-n", "35", "--no-pager", "-o", "short-iso"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                for raw in proc.stdout.splitlines():
                    t = raw.strip()
                    if t and not t.startswith("-- "):
                        lines.append(f"[ZeroTier] {t}")
            except Exception as exc:
                lines.append(f"[ZeroTier] Journal read note: {exc}")
            if not zt.get("ips"):
                lines.append("[ZeroTier] Tip: Run `sudo zerotier-cli join <NETWORK_ID>` in VM shell to attach a ZeroTier network.")

    with _NET_LOCK:
        _ZT_LOG_CACHE = (now, lines)
    return list(lines)


def get_network_info() -> dict[str, Any]:
    return {
        "lan_ip": get_lan_ip(),
        "public_ip": get_public_ip(),
        "public_address": db.get_setting("public_address", ""),
        "zerotier": get_zerotier_info(),
    }


class BoreManager:
    """Zero-account free TCP tunnels using bore.pub (supports multiple simultaneous ports)."""

    def __init__(self, on_log: Any = None) -> None:
        self._lock = threading.RLock()
        self._tunnels: dict[int, dict[str, Any]] = {}
        self._recent_logs: deque[str] = deque(maxlen=250)
        self._on_log = on_log

    def _emit(self, port: int, text: str) -> None:
        tagged = f"[bore.pub :{port}] {text}"
        with self._lock:
            self._recent_logs.append(tagged)
        if self._on_log:
            try:
                self._on_log(tagged)
            except Exception:
                pass

    def _append_log(self, port: int, line: str) -> None:
        text = line.rstrip("\r\n")
        if not text:
            return
        m = BORE_ADDR_RE.search(text)
        with self._lock:
            entry = self._tunnels.get(port)
            if not entry:
                return
            if m:
                entry["address"] = m.group(1)
                if not db.get_setting("public_address", ""):
                    db.set_setting("public_address", entry["address"])
            entry["logs"].append(text)
        self._emit(port, text)

    def get_logs(self) -> list[str]:
        with self._lock:
            return list(self._recent_logs)

    def get_address_for_port(self, port: int) -> str:
        with self._lock:
            entry = self._tunnels.get(int(port))
            if entry and entry["proc"] is not None and entry["proc"].poll() is None:
                return entry.get("address", "")
        return ""

    def install_binary(self) -> dict[str, Any]:
        """Download latest bore binary from GitHub releases into bin/ for current OS & arch."""
        BIN_DIR.mkdir(parents=True, exist_ok=True)
        arch = platform.machine().lower()
        is_arm = arch in ("aarch64", "arm64")

        req = urllib.request.Request(
            "https://api.github.com/repos/ekzhang/bore/releases/latest",
            headers={"User-Agent": runtime_mgr.USER_AGENT},
        )
        with runtime_mgr.safe_urlopen(req, timeout=20, allow_private=False, require_https=True) as resp:
            rel = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))

        if IS_WINDOWS:
            needle = "x86_64-pc-windows-msvc.zip"
        else:
            needle = "aarch64-unknown-linux-musl.tar.gz" if is_arm else "x86_64-unknown-linux-musl.tar.gz"

        asset = next((a for a in rel.get("assets", []) if needle in a.get("name", "")), None)
        if not asset:
            raise RuntimeError(f"Could not locate bore release asset matching '{needle}'.")

        dl_req = urllib.request.Request(
            asset["browser_download_url"], headers={"User-Agent": runtime_mgr.USER_AGENT}
        )
        with runtime_mgr.safe_urlopen(dl_req, timeout=60, allow_private=False, require_https=True) as resp:
            raw = resp.read(64 * 1024 * 1024)

        tmp_bin = BIN_DIR / f".bore-{os.getpid()}-{secrets.token_hex(4)}.tmp"
        try:
            if needle.endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                    target = next((n for n in zf.namelist() if n.endswith("bore.exe")), None)
                    if not target:
                        raise RuntimeError("bore.exe not found inside release archive.")
                    info = zf.getinfo(target)
                    if info.file_size > 64 * 1024 * 1024:
                        raise RuntimeError("bore binary exceeds safe uncompressed size.")
                    tmp_bin.write_bytes(zf.read(target))
            else:
                with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
                    m = next((x for x in tf.getmembers() if x.name.endswith("/bore") or x.name == "bore"), None)
                    if not m or not m.isfile():
                        raise RuntimeError("bore binary not found inside release archive.")
                    if m.size > 64 * 1024 * 1024:
                        raise RuntimeError("bore binary exceeds safe uncompressed size.")
                    extracted = tf.extractfile(m)
                    if not extracted:
                        raise RuntimeError("Failed to read bore binary from archive.")
                    tmp_bin.write_bytes(extracted.read(64 * 1024 * 1024))
                    tmp_bin.chmod(0o755)
            os.replace(tmp_bin, BORE_BIN)
        finally:
            tmp_bin.unlink(missing_ok=True)

        self._emit(0, f"Installed bore binary to {BORE_BIN.name}.")
        return self.get_status()

    def _load_saved_ports(self) -> list[int]:
        try:
            raw = json.loads(db.get_setting("tunnel_bore_ports", "[]") or "[]")
            if isinstance(raw, list):
                return sorted({int(p) for p in raw if 1024 <= int(p) <= 65535})
        except Exception:
            pass
        return []

    def _save_ports(self) -> None:
        with self._lock:
            ports = sorted(
                p for p, e in self._tunnels.items()
                if e.get("proc") is not None and e["proc"].poll() is None
            )
        db.set_setting("tunnel_bore_ports", json.dumps(ports))

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            active_list: list[dict[str, Any]] = []
            dead_ports: list[int] = []
            for port, entry in sorted(self._tunnels.items()):
                proc = entry["proc"]
                running = proc is not None and proc.poll() is None
                if not running:
                    dead_ports.append(port)
                    continue
                active_list.append(
                    {
                        "port": port,
                        "running": True,
                        "address": entry["address"],
                        "uptime_sec": int(time.time() - entry["started_at"]) if entry["started_at"] else 0,
                        "logs": list(entry["logs"])[-15:],
                    }
                )
            for p in dead_ports:
                self._tunnels.pop(p, None)

            first = active_list[0] if active_list else None
            return {
                "running": bool(active_list),
                "address": first["address"] if first else "",
                "local_port": first["port"] if first else 25565,
                "tunnels": active_list,
                "saved_ports": self._load_saved_ports(),
                "port_map": {str(t["port"]): t["address"] for t in active_list if t["address"]},
                "binary_ready": _resolve_bore_bin() is not None,
            }

    def start(self, local_port: int = 25565) -> dict[str, Any]:
        bore_bin = _resolve_bore_bin()
        if not bore_bin:
            raise RuntimeError("bore binary is missing in bin/. Click 'Install bore Binary' in Public Access.")
        port = int(local_port)
        if port < 1024 or port > 65535:
            raise ValueError("Invalid local port.")
        with self._lock:
            existing = self._tunnels.get(port)
            if existing and existing["proc"] is not None and existing["proc"].poll() is None:
                return self.get_status()
            proc = subprocess.Popen(
                [str(bore_bin), "local", str(port), "--to", "bore.pub"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            start_msg = f"Starting bore.pub -> 127.0.0.1:{port}..."
            self._tunnels[port] = {
                "proc": proc,
                "address": "",
                "started_at": time.time(),
                "logs": deque([f"[Sanourah] {start_msg}"], maxlen=100),
            }
        self._save_ports()
        self._emit(port, start_msg)

        threading.Thread(target=self._read_proc, args=(port, proc), daemon=True).start()
        for _ in range(15):
            time.sleep(0.2)
            with self._lock:
                cur = self._tunnels.get(port)
                if not cur or cur["address"] or proc.poll() is not None:
                    break
        return self.get_status()

    def _read_proc(self, port: int, proc: subprocess.Popen[str]) -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                self._append_log(port, line)
        except Exception as exc:
            self._append_log(port, f"[Sanourah] bore reader error: {exc}")
        finally:
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass
            rc = proc.wait()
            with self._lock:
                cur = self._tunnels.get(port)
                if cur and cur["proc"] is proc:
                    cur["proc"] = None
                    cur["address"] = ""
                    cur["logs"].append(f"[Sanourah] bore ({port}) exited (code {rc}).")
            self._emit(port, f"bore ({port}) exited (code {rc}).")

    def stop(self, local_port: int | None = None, persist: bool = True) -> dict[str, Any]:
        port_key = int(local_port) if local_port is not None else None
        with self._lock:
            if port_key is not None:
                ent = self._tunnels.get(port_key)
                targets = [(port_key, ent.get("proc"))] if ent else []
            else:
                targets = [(p, e.get("proc")) for p, e in self._tunnels.items()]
        for _, proc in targets:
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=3)
                    except Exception:
                        pass
        with self._lock:
            for p, stopped_proc in targets:
                cur = self._tunnels.get(p)
                if cur and cur.get("proc") in (None, stopped_proc):
                    self._tunnels.pop(p, None)
        if persist:
            self._save_ports()
        return self.get_status()


class TunnelManager:
    def __init__(self, start_workers: bool = True) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if not IS_WINDOWS:
            try:
                os.chmod(DATA_DIR, 0o700)
                if SECRET_PATH.is_file():
                    os.chmod(SECRET_PATH, 0o600)
            except OSError:
                pass
        self._lock = threading.RLock()
        self._daemon: subprocess.Popen[str] | None = None
        self._setup_proc: subprocess.Popen[str] | None = None
        self._logs: deque[str] = deque(maxlen=400)
        self._all_logs: deque[str] = deque(maxlen=500)
        self._subscribers: list[queue.Queue[str]] = []
        self._claim_url: str = ""
        self._detected_address: str = db.get_setting("public_address", "")
        self._started_at: float | None = None
        self._cli_cache: tuple[float, dict[str, Any]] = (0.0, {})
        self.bore = BoreManager(on_log=self._emit_external_log)
        if start_workers:
            threading.Thread(target=self.restore_saved_tunnels, daemon=True).start()

    def set_auto_restore(self, enabled: bool) -> bool:
        val = "1" if enabled else "0"
        db.set_setting("tunnel_auto_restore", val)
        return enabled

    def restore_saved_tunnels(self) -> None:
        time.sleep(1.5)
        if db.get_setting("tunnel_auto_restore", "1") != "1":
            return
        if db.get_setting("tunnel_playit_autostart", "0") == "1":
            if PLAYITD_BIN.is_file() and PLAYIT_CLI_BIN.is_file():
                try:
                    self.start()
                    db.add_audit_log("boot", "tunnel", "Auto-restored playit.gg tunnel daemon")
                except Exception as exc:
                    self._append_log(f"[Crafty Neko] Auto-restore playit.gg skipped: {exc}")
        saved_ports = self.bore._load_saved_ports()
        if saved_ports and _resolve_bore_bin() is not None:
            for port in saved_ports:
                try:
                    self.bore.start(port)
                    db.add_audit_log("boot", "tunnel", f"Auto-restored bore.pub tunnel on port {port}")
                except Exception as exc:
                    self.bore._emit(port, f"Auto-restore failed: {exc}")

    def _broadcast_subscriber(self, line: str) -> None:
        dead: list[queue.Queue[str]] = []
        for q in self._subscribers:
            try:
                q.put_nowait(line)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(line)
                except Exception:
                    dead.append(q)
        for q in dead:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _emit_external_log(self, line: str) -> None:
        with self._lock:
            self._all_logs.append(line)
            self._broadcast_subscriber(line)

    def _append_log(self, line: str) -> None:
        text = line.rstrip("\r\n")
        if not text:
            return

        claim_match = CLAIM_URL_RE.search(text)
        addr_match = TUNNEL_ADDR_RE.search(text)
        tagged = f"[playit.gg] {text}"

        with self._lock:
            if claim_match:
                self._claim_url = claim_match.group(0)
            if addr_match:
                candidate = addr_match.group(1)
                if not candidate.startswith("playit.gg"):
                    self._detected_address = candidate
                    if not db.get_setting("public_address", ""):
                        db.set_setting("public_address", candidate)
            self._logs.append(text)
            self._all_logs.append(tagged)
            self._broadcast_subscriber(tagged)

    def _is_daemon_running(self) -> bool:
        return self._daemon is not None and self._daemon.poll() is None

    def _read_cli_status(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            running = self._is_daemon_running()
        if not running or not PLAYIT_CLI_BIN.is_file():
            return {}
        if not SOCKET_PATH.exists():
            return {}
        now = time.time()
        with self._lock:
            ts, cached = self._cli_cache
            if not force and cached and (now - ts) < 5.0:
                return dict(cached)
        try:
            proc = subprocess.run(
                [str(PLAYIT_CLI_BIN), "--socket-path", str(SOCKET_PATH), "status"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            info: dict[str, Any] = {}
            for line in proc.stdout.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    k = k.strip().lower().replace(" ", "_")
                    v = v.strip()
                    if k in ("phase", "secret_configured", "version", "uptime"):
                        info[k] = v
            with self._lock:
                self._cli_cache = (now, info)
            return info
        except Exception:
            return {}

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            running = self._is_daemon_running()
            pid = self._daemon.pid if running and self._daemon else None
            claim_url = self._claim_url
            detected_address = self._detected_address
            started_at = self._started_at
        secret_exists = SECRET_PATH.is_file() and SECRET_PATH.stat().st_size > 10
        cli_status = self._read_cli_status()
        phase = cli_status.get("phase") or ("running" if running else "stopped")
        if secret_exists and phase != "waiting for secret":
            claim_url = ""
        return {
            "running": running,
            "pid": pid,
            "phase": phase,
            "secret_configured": secret_exists or cli_status.get("secret_configured") == "true",
            "claim_url": claim_url,
            "public_address": db.get_setting("public_address", "") or detected_address,
            "detected_address": detected_address,
            "uptime_sec": int(time.time() - started_at) if running and started_at else 0,
            "binary_ready": PLAYITD_BIN.is_file() and PLAYIT_CLI_BIN.is_file(),
            "auto_restore": db.get_setting("tunnel_auto_restore", "1") == "1",
        }

    def start(self) -> dict[str, Any]:
        if not PLAYITD_BIN.is_file() or not PLAYIT_CLI_BIN.is_file():
            raise RuntimeError("playit binaries are missing in bin/. Run ./install.sh on Linux to download them.")

        with self._lock:
            if self._is_daemon_running():
                db.set_setting("tunnel_playit_autostart", "1")
                return self.get_status()
            if SOCKET_PATH.exists():
                SOCKET_PATH.unlink(missing_ok=True)

            self._claim_url = ""
            self._cli_cache = (0.0, {})
            db.set_setting("tunnel_playit_autostart", "1")
            self._append_log("[Crafty Neko] Starting playit.gg daemon...")
            proc = subprocess.Popen(
                [
                    str(PLAYITD_BIN),
                    "--secret-path",
                    str(SECRET_PATH),
                    "--socket-path",
                    str(SOCKET_PATH),
                ],
                cwd=str(DATA_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            self._daemon = proc
            self._started_at = time.time()

        threading.Thread(target=self._read_proc, args=(proc, "daemon"), daemon=True).start()

        if not (SECRET_PATH.is_file() and SECRET_PATH.stat().st_size > 10):
            threading.Thread(target=self._run_setup_helper, args=(proc,), daemon=True).start()

        return self.get_status()

    def _run_setup_helper(self, daemon_proc: subprocess.Popen[str]) -> None:
        for _ in range(30):
            if daemon_proc.poll() is not None:
                return
            if SOCKET_PATH.exists():
                break
            time.sleep(0.2)

        if not SOCKET_PATH.exists():
            self._append_log("[Crafty Neko] playitd IPC socket did not initialize in time.")
            return

        with self._lock:
            if daemon_proc.poll() is not None or self._daemon is not daemon_proc:
                return
            self._append_log("[Crafty Neko] Requesting playit.gg agent claim link...")
            setup_proc = subprocess.Popen(
                [str(PLAYIT_CLI_BIN), "--socket-path", str(SOCKET_PATH), "setup"],
                cwd=str(DATA_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            self._setup_proc = setup_proc

        try:
            assert setup_proc.stdout is not None
            for line in setup_proc.stdout:
                self._append_log(line)
        except Exception:
            pass
        finally:
            rc = setup_proc.wait()
            with self._lock:
                if self._setup_proc is setup_proc:
                    self._setup_proc = None
            if rc == 0 and SECRET_PATH.is_file():
                if not IS_WINDOWS:
                    try:
                        os.chmod(SECRET_PATH, 0o600)
                    except OSError:
                        pass
                with self._lock:
                    self._claim_url = ""
                self._append_log("[Sanourah] playit.gg agent claimed! Add a server tunnel on playit.gg and paste its address above.")

    def _read_proc(self, proc: subprocess.Popen[str], label: str) -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                self._append_log(line)
        except Exception as exc:
            self._append_log(f"[Sanourah] {label} reader error: {exc}")
        finally:
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass
            rc = proc.wait()
            with self._lock:
                if self._daemon is proc:
                    self._daemon = None
                    self._started_at = None
            self._append_log(f"[Sanourah] playitd exited (code {rc}).")

    def stop(self, persist: bool = True) -> dict[str, Any]:
        if persist:
            db.set_setting("tunnel_playit_autostart", "0")
        with self._lock:
            setup_proc = self._setup_proc
            daemon = self._daemon
            self._setup_proc = None
        if setup_proc and setup_proc.poll() is None:
            setup_proc.terminate()
            try:
                setup_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                setup_proc.kill()
                try:
                    setup_proc.wait(timeout=3)
                except Exception:
                    pass
        if daemon and daemon.poll() is None:
            self._append_log("[Sanourah] Stopping playit.gg daemon...")
            daemon.terminate()
            try:
                daemon.wait(timeout=8)
            except subprocess.TimeoutExpired:
                daemon.kill()
                try:
                    daemon.wait(timeout=3)
                except Exception:
                    pass
        with self._lock:
            self._daemon = None
            self._started_at = None
            self._claim_url = ""
            self._cli_cache = (0.0, {})
        SOCKET_PATH.unlink(missing_ok=True)
        return self.get_status()

    def stop_all(self) -> None:
        self.stop(persist=False)
        self.bore.stop(persist=False)

    def reset_secret(self) -> dict[str, Any]:
        self.stop()
        SECRET_PATH.unlink(missing_ok=True)
        self._append_log("[Sanourah] Cleared saved playit.gg secret. Click Start Tunnel to claim again.")
        return self.get_status()

    def set_public_address(self, address: str) -> str:
        clean = address.strip()
        db.set_setting("public_address", clean)
        with self._lock:
            self._detected_address = clean
        return clean

    def get_logs(self, source: str = "all") -> list[str]:
        src = (source or "all").strip().lower()
        if src == "playit":
            with self._lock:
                return [f"[playit.gg] {line}" for line in self._logs]
        if src == "bore":
            return self.bore.get_logs()
        if src == "zerotier":
            return get_zerotier_logs()
        zt = get_zerotier_logs()
        with self._lock:
            stream = list(self._all_logs)[-350:]
        return (zt[:8] + stream) if zt else stream

    def subscribe_logs(self) -> tuple[list[str], queue.Queue[str]]:
        q: queue.Queue[str] = queue.Queue(maxsize=250)
        history = self.get_logs("all")
        with self._lock:
            self._subscribers.append(q)
        return history, q

    def unsubscribe_logs(self, q: queue.Queue[str]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)
