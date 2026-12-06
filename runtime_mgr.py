"""Cross-platform system telemetry, per-process metrics, storage guardrails, and Adoptium JRE manager."""

from __future__ import annotations

import ctypes
import hashlib
import http.client
import ipaddress
import json
import os
import platform
import secrets
import shutil
import socket
import ssl
import subprocess
import tarfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from collections import deque
from pathlib import Path
from typing import Any, Callable

import version

BASE_DIR = Path(__file__).resolve().parent
JAVA_DIR = BASE_DIR / "java"
SERVERS_DIR = BASE_DIR / "servers"
BACKUPS_DIR = BASE_DIR / "backups"
BIN_DIR = BASE_DIR / "bin"
DATA_DIR = BASE_DIR / "data"
TMP_DIR = DATA_DIR / "tmp"

SUPPORTED_JAVA_MAJORS = (8, 17, 21, 25)
DEPOTDOWNLOADER_DIR = BIN_DIR / "depotdownloader"
STEAM_SDK_DIR = BIN_DIR / "steam_sdk"
DEPOTDOWNLOADER_LATEST_API = "https://api.github.com/repos/SteamRE/DepotDownloader/releases/latest"
DEPOTDOWNLOADER_FALLBACK_VER = "3.4.0"
USER_AGENT = version.USER_AGENT
IS_WINDOWS = os.name == "nt"
_CGROUPS_PROBE: bool | None = None


def has_systemd_user_cgroups() -> bool:
    """Check once whether systemd --user --scope resource limits work on this host."""
    global _CGROUPS_PROBE
    if IS_WINDOWS:
        return False
    if _CGROUPS_PROBE is not None:
        return _CGROUPS_PROBE
    try:
        res = subprocess.run(
            ["systemd-run", "--user", "--scope", "--quiet", "-p", "MemoryMax=256M", "--", "true"],
            capture_output=True,
            timeout=5,
        )
        _CGROUPS_PROBE = res.returncode == 0
    except Exception:
        _CGROUPS_PROBE = False
    return _CGROUPS_PROBE

_CPU_LOCK = threading.Lock()
_PREV_CPU: tuple[int, int] | None = None
_PROC_CPU_LOCK = threading.Lock()
_PREV_PROC_CPU: dict[int, tuple[float, float, float]] = {}

_HISTORY_LOCK = threading.Lock()
_SYS_HISTORY: deque[dict[str, Any]] = deque(maxlen=60)
_SAMPLER_STARTED = False

_JAVA_LOCKS_GUARD = threading.Lock()
_JAVA_LOCKS: dict[int, threading.Lock] = {}
_DEPOT_LOCK = threading.Lock()
_STEAM_SDK_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_DIR_SIZE_CACHE: dict[str, tuple[float, int]] = {}
_JAVA_VER_CACHE: dict[int, tuple[int, float, str]] = {}
_STORAGE_CACHE: tuple[float, dict[str, Any]] = (0.0, {})


_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "instance-data",
        "169.254.169.254",
        "100.100.100.200",
        "fd00:ec2::254",
    }
)
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_ALIBABA_IMDS_IP = ipaddress.ip_address("100.100.100.200")
_AWS_IPV6_IMDS_NET = ipaddress.ip_network("fd00:ec2::/32")
_NAT64_NET = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_NET = ipaddress.ip_network("64:ff9b:1::/48")
_SENSITIVE_REDIRECT_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "proxy-authorization",
        "x-api-key",
        "x-goog-api-key",
    }
)


def _is_forbidden_ip(ip_str: str, allow_private: bool = False) -> tuple[bool, str]:
    clean_ip = (ip_str or "").strip().strip("[]").split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(clean_ip)
    except ValueError:
        return True, "unparseable IP address"

    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _AWS_IPV6_IMDS_NET:
            return True, "cloud metadata address"
        embedded_v4: list[ipaddress.IPv4Address] = []
        if ip.ipv4_mapped:
            embedded_v4.append(ip.ipv4_mapped)
        if ip.sixtofour:
            embedded_v4.append(ip.sixtofour)
        if ip.teredo:
            embedded_v4.extend([ip.teredo[0], ip.teredo[1]])
        if ip in _NAT64_NET or ip in _NAT64_LOCAL_NET:
            embedded_v4.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        for v4 in embedded_v4:
            bad, reason = _is_forbidden_ip(str(v4), allow_private=allow_private)
            if bad:
                return True, reason

    if ip == _ALIBABA_IMDS_IP:
        return True, "cloud metadata address"
    # Always block link-local / cloud instance metadata (169.254.0.0/16, fe80::/10) and multicast/unspecified
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return True, "link-local, multicast, or unspecified address"
    if not allow_private:
        if (
            not ip.is_global
            or ip.is_private
            or ip.is_loopback
            or ip.is_reserved
            or (isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET)
        ):
            return True, "non-public, private, CGNAT, or loopback address"
    return False, ""


def resolve_and_validate_url(
    url: str,
    allow_private: bool = False,
    require_https: bool = False,
    resolve_dns: bool = True,
) -> tuple[str, str, int, list[str]]:
    """Validate an http(s) URL, block SSRF targets, and return (clean_url, host, port, pinned_ips)."""
    clean = (url or "").strip()
    if any(ch in clean for ch in ("\r", "\n", "\x00", "\t")):
        raise ValueError("URL contains invalid control characters.")
    parsed = urllib.parse.urlparse(clean)
    allowed_schemes = ("https",) if require_https else ("http", "https")
    if parsed.scheme not in allowed_schemes or not parsed.hostname:
        req_lbl = "https://" if require_https else "http:// or https://"
        raise ValueError(f"URL must start with {req_lbl} and include a valid hostname.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URLs with embedded user:password credentials are not allowed.")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError("URL contains an invalid port number.") from exc
    if not (1 <= port <= 65535):
        raise ValueError("URL port out of range.")

    host = parsed.hostname.strip().lower().rstrip(".")
    if host in _BLOCKED_METADATA_HOSTS or host.endswith(".internal"):
        raise ValueError("Access to internal metadata hostnames is blocked.")

    clean_host_ip = host.split("%", 1)[0]
    try:
        parsed_ip = ipaddress.ip_address(clean_host_ip)
        is_ip = True
    except ValueError:
        parsed_ip = None
        is_ip = False

    pinned_ips: list[str] = []
    if is_ip and parsed_ip is not None:
        if "%" in host:
            raise ValueError("IPv6 zone identifiers are not allowed in URLs.")
        bad, reason = _is_forbidden_ip(str(parsed_ip), allow_private=allow_private)
        if bad:
            raise ValueError(f"Blocked URL targeting {reason} ({host}).")
        pinned_ips.append(str(parsed_ip))
    else:
        if not allow_private and (
            host in ("localhost", "ip6-localhost", "ip6-loopback")
            or host.endswith(".localhost")
            or host.endswith(".local")
        ):
            raise ValueError("Blocked URL targeting local hostname.")
        if resolve_dns:
            try:
                infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            except socket.gaierror as exc:
                raise ValueError(f"Could not resolve hostname '{host}'.") from exc
            if not infos:
                raise ValueError(f"Hostname '{host}' returned no addresses.")
            for info in infos:
                ip_addr = info[4][0]
                bad, reason = _is_forbidden_ip(ip_addr, allow_private=allow_private)
                if bad:
                    raise ValueError(f"Blocked URL '{host}' resolving to {reason} ({ip_addr}).")
                if ip_addr not in pinned_ips:
                    pinned_ips.append(ip_addr)
    return clean, host, port, pinned_ips


def validate_http_url(
    url: str,
    allow_private: bool = False,
    require_https: bool = False,
    resolve_dns: bool = True,
) -> str:
    """Validate an http(s) URL and block SSRF to cloud metadata, loopback, and private networks."""
    clean, _, _, _ = resolve_and_validate_url(
        url,
        allow_private=allow_private,
        require_https=require_https,
        resolve_dns=resolve_dns,
    )
    return clean


def _connect_pinned_socket(
    pinned_ips: list[str],
    port: int,
    timeout: float | None,
    source_address: tuple[str, int] | None = None,
) -> socket.socket:
    last_exc: OSError | None = None
    for ip in pinned_ips:
        try:
            return socket.create_connection((ip, port), timeout, source_address)
        except OSError as exc:
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    raise OSError("No validated IP addresses available for connection.")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, pinned_ips: list[str], **kwargs: Any) -> None:
        super().__init__(host, **kwargs)
        self._pinned_ips = pinned_ips

    def connect(self) -> None:
        self.sock = _connect_pinned_socket(
            self._pinned_ips, self.port, self.timeout, self.source_address
        )
        if self._tunnel_host:
            self._tunnel()


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, pinned_ips: list[str], **kwargs: Any) -> None:
        super().__init__(host, **kwargs)
        self._pinned_ips = pinned_ips

    def connect(self) -> None:
        raw_sock = _connect_pinned_socket(
            self._pinned_ips, self.port, self.timeout, self.source_address
        )
        server_hostname = self._tunnel_host if self._tunnel_host else self.host
        if self._tunnel_host:
            self.sock = raw_sock
            self._tunnel()
            raw_sock = self.sock
        self.sock = self._context.wrap_socket(raw_sock, server_hostname=server_hostname)


def open_pinned_http_connection(
    url: str,
    timeout: int = 30,
    allow_private: bool = False,
    require_https: bool = False,
) -> tuple[http.client.HTTPConnection, urllib.parse.SplitResult]:
    """Validate URL + DNS and return a DNS-pinned HTTP(S)Connection immune to DNS rebinding."""
    clean, host, port, pinned_ips = resolve_and_validate_url(
        url, allow_private=allow_private, require_https=require_https, resolve_dns=True
    )
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme == "https":
        ctx = ssl.create_default_context()
        conn: http.client.HTTPConnection = _PinnedHTTPSConnection(
            host, pinned_ips, port=port, timeout=timeout, context=ctx
        )
    else:
        conn = _PinnedHTTPConnection(host, pinned_ips, port=port, timeout=timeout)
    return conn, parsed


class _SafeHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, allow_private: bool = False, require_https: bool = False) -> None:
        super().__init__()
        self._allow_private = allow_private
        self._require_https = require_https

    def http_open(self, req: urllib.request.Request) -> Any:
        _, _, _, pinned_ips = resolve_and_validate_url(
            req.full_url,
            allow_private=self._allow_private,
            require_https=self._require_https,
            resolve_dns=True,
        )

        def _factory(host: str, **kwargs: Any) -> _PinnedHTTPConnection:
            return _PinnedHTTPConnection(host, pinned_ips, **kwargs)

        return self.do_open(_factory, req)


class _SafeHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, allow_private: bool = False, require_https: bool = False) -> None:
        ctx = ssl.create_default_context()
        super().__init__(context=ctx)
        self._allow_private = allow_private
        self._require_https = require_https

    def https_open(self, req: urllib.request.Request) -> Any:
        _, _, _, pinned_ips = resolve_and_validate_url(
            req.full_url,
            allow_private=self._allow_private,
            require_https=self._require_https,
            resolve_dns=True,
        )

        def _factory(host: str, **kwargs: Any) -> _PinnedHTTPSConnection:
            return _PinnedHTTPSConnection(host, pinned_ips, **kwargs)

        return self.do_open(_factory, req, context=self._context)


def _url_origin_tuple(url: str) -> tuple[str, str, int]:
    p = urllib.parse.urlparse(url)
    scheme = (p.scheme or "").lower()
    host = (p.hostname or "").lower().rstrip(".")
    try:
        port = p.port or (443 if scheme == "https" else 80)
    except ValueError:
        port = 443 if scheme == "https" else 80
    return (scheme, host, port)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_private: bool = False, require_https: bool = False) -> None:
        super().__init__()
        self._allow_private = allow_private
        self._require_https = require_https

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        target = urllib.parse.urljoin(req.full_url, newurl)
        validate_http_url(
            target,
            allow_private=self._allow_private,
            require_https=self._require_https,
            resolve_dns=True,
        )
        new_req = super().redirect_request(req, fp, code, msg, headers, target)
        if new_req is not None and _url_origin_tuple(req.full_url) != _url_origin_tuple(target):
            for hdr_dict in (new_req.headers, new_req.unredirected_hdrs):
                for k in list(hdr_dict.keys()):
                    if k.lower() in _SENSITIVE_REDIRECT_HEADERS:
                        hdr_dict.pop(k, None)
        return new_req


def safe_urlopen(
    req: urllib.request.Request | str,
    timeout: int = 30,
    allow_private: bool = False,
    require_https: bool = False,
) -> Any:
    """Open an http(s) request with DNS-pinned sockets and SSRF-checked redirects."""
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    validate_http_url(url, allow_private=allow_private, require_https=require_https, resolve_dns=True)
    opener = urllib.request.build_opener(
        _SafeHTTPHandler(allow_private=allow_private, require_https=require_https),
        _SafeHTTPSHandler(allow_private=allow_private, require_https=require_https),
        _SafeRedirectHandler(allow_private=allow_private, require_https=require_https),
    )
    return opener.open(req, timeout=timeout)


def _ensure_sampler() -> None:
    global _SAMPLER_STARTED
    with _HISTORY_LOCK:
        if _SAMPLER_STARTED:
            return
        _SAMPLER_STARTED = True

    def _loop() -> None:
        while True:
            cpu = _sample_cpu_percent()
            mem = _read_meminfo_mb()
            tot = mem.get("total_mb") or 1
            ram_pct = round((mem.get("used_mb", 0) / tot) * 100.0, 1)
            point = {
                "ts": int(time.time()),
                "cpu": cpu,
                "ram_pct": ram_pct,
                "ram_used_mb": mem.get("used_mb", 0),
            }
            with _HISTORY_LOCK:
                _SYS_HISTORY.append(point)
            time.sleep(4)

    threading.Thread(target=_loop, daemon=True).start()


def _java_lock(major: int) -> threading.Lock:
    with _JAVA_LOCKS_GUARD:
        lock = _JAVA_LOCKS.get(major)
        if lock is None:
            lock = threading.Lock()
            _JAVA_LOCKS[major] = lock
        return lock


def get_disk_info() -> dict[str, Any]:
    usage = shutil.disk_usage(BASE_DIR)
    total_mb = round(usage.total / (1024 * 1024), 1)
    used_mb = round(usage.used / (1024 * 1024), 1)
    free_mb = round(usage.free / (1024 * 1024), 1)
    percent = round((usage.used / usage.total) * 100, 1) if usage.total else 0.0
    return {
        "total_gb": round(usage.total / (1024**3), 2),
        "used_gb": round(usage.used / (1024**3), 2),
        "free_gb": round(usage.free / (1024**3), 2),
        "total_mb": total_mb,
        "used_mb": used_mb,
        "free_mb": free_mb,
        "percent": percent,
        "low_warning": free_mb < 1024,
        "critical": free_mb < 350,
    }


def require_free_disk_mb(min_mb: int = 350) -> None:
    info = get_disk_info()
    if info["free_mb"] < min_mb:
        raise RuntimeError(
            f"Low disk space: only {info['free_mb']:.0f} MB free "
            f"(at least {min_mb} MB required)."
        )


def _sample_cpu_percent_windows() -> float:
    global _PREV_CPU
    try:
        class _FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

        idle_ft, kernel_ft, user_ft = _FILETIME(), _FILETIME(), _FILETIME()
        ok = ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle_ft), ctypes.byref(kernel_ft), ctypes.byref(user_ft)
        )
        if not ok:
            return 0.0
        idle = (idle_ft.dwHighDateTime << 32) | idle_ft.dwLowDateTime
        kernel = (kernel_ft.dwHighDateTime << 32) | kernel_ft.dwLowDateTime
        user = (user_ft.dwHighDateTime << 32) | user_ft.dwLowDateTime
        total = kernel + user
        with _CPU_LOCK:
            prev = _PREV_CPU
            _PREV_CPU = (total, idle)
        if prev is None:
            return 0.0
        dt = total - prev[0]
        di = idle - prev[1]
        if dt <= 0:
            return 0.0
        return round(max(0.0, min(100.0, ((dt - di) / dt) * 100.0)), 1)
    except Exception:
        return 0.0


def _sample_cpu_percent() -> float:
    global _PREV_CPU
    if IS_WINDOWS:
        return _sample_cpu_percent_windows()
    try:
        with open("/proc/stat", "r", encoding="utf-8") as fh:
            line = fh.readline()
        parts = [int(x) for x in line.split()[1:9]]
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        total = sum(parts)
        with _CPU_LOCK:
            prev = _PREV_CPU
            _PREV_CPU = (total, idle)
        if prev is None:
            return 0.0
        dt = total - prev[0]
        di = idle - prev[1]
        if dt <= 0:
            return 0.0
        return round(max(0.0, min(100.0, ((dt - di) / dt) * 100.0)), 1)
    except Exception:
        return 0.0


def _read_meminfo_mb_windows() -> dict[str, int]:
    try:
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_uint32),
                ("dwMemoryLoad", ctypes.c_uint32),
                ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64),
            ]

        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            total = int(stat.ullTotalPhys // (1024 * 1024))
            avail = int(stat.ullAvailPhys // (1024 * 1024))
            used = max(0, total - avail)
            return {"total_mb": total, "used_mb": used, "available_mb": avail}
    except Exception:
        pass
    return {"total_mb": 0, "used_mb": 0, "available_mb": 0}


def _read_meminfo_mb() -> dict[str, int]:
    if IS_WINDOWS:
        return _read_meminfo_mb_windows()
    info: dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                key, rest = line.split(":", 1)
                val_kb = int(rest.strip().split()[0])
                info[key] = val_kb // 1024
    except Exception:
        pass
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", info.get("MemFree", 0))
    used = max(0, total - avail)
    return {"total_mb": total, "used_mb": used, "available_mb": avail}


def _collect_linux_tree_pids(root_pid: int, max_nodes: int = 32) -> list[int]:
    pids: list[int] = []
    seen: set[int] = set()
    queue = [int(root_pid)]
    used_children_file = False
    while queue and len(pids) < max_nodes:
        cur = queue.pop(0)
        if cur <= 0 or cur in seen:
            continue
        seen.add(cur)
        pids.append(cur)
        try:
            task_dir = f"/proc/{cur}/task"
            for tid in os.listdir(task_dir):
                cfile = f"{task_dir}/{tid}/children"
                with open(cfile, "r", encoding="utf-8") as fh:
                    used_children_file = True
                    for tok in fh.read().split():
                        if tok.isdigit():
                            cpid = int(tok)
                            if cpid not in seen:
                                queue.append(cpid)
        except OSError:
            pass

    if not used_children_file and len(pids) == 1:
        # Fallback for kernels built without CONFIG_PROC_CHILDREN
        try:
            children_map: dict[int, list[int]] = {}
            for name in os.listdir("/proc"):
                if not name.isdigit():
                    continue
                p = int(name)
                try:
                    with open(f"/proc/{p}/stat", "r", encoding="utf-8") as fh:
                        raw = fh.read(512)
                    rp = raw.rfind(")")
                    if rp != -1:
                        ppid = int(raw[rp + 2 :].split()[1])
                        children_map.setdefault(ppid, []).append(p)
                except (OSError, ValueError, IndexError):
                    pass
            bfs = list(children_map.get(int(root_pid), []))
            while bfs and len(pids) < max_nodes:
                cp = bfs.pop(0)
                if cp not in seen:
                    seen.add(cp)
                    pids.append(cp)
                    bfs.extend(children_map.get(cp, []))
        except OSError:
            pass
    return pids


def read_process_stats(pid: int) -> tuple[float, float]:
    """Return (rss_mb, cpu_percent) for a running process tree across Linux & Windows."""
    if not pid or pid <= 0:
        return 0.0, 0.0

    if IS_WINDOWS:
        rss_mb = 0.0
        cpu_pct = 0.0
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            hproc = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if hproc:
                try:
                    class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                        _fields_ = [
                            ("cb", ctypes.c_uint32),
                            ("PageFaultCount", ctypes.c_uint32),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t),
                        ]

                    pmc = _PROCESS_MEMORY_COUNTERS()
                    pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
                    if ctypes.windll.psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb):
                        rss_mb = round(pmc.WorkingSetSize / (1024 * 1024), 1)

                    class _FT(ctypes.Structure):
                        _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

                    ct, et, kt, ut = _FT(), _FT(), _FT(), _FT()
                    if ctypes.windll.kernel32.GetProcessTimes(
                        hproc, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)
                    ):
                        proc_sec = (((kt.dwHighDateTime << 32) | kt.dwLowDateTime) + ((ut.dwHighDateTime << 32) | ut.dwLowDateTime)) / 1e7
                        now = time.monotonic()
                        cores = os.cpu_count() or 1
                        with _PROC_CPU_LOCK:
                            prev = _PREV_PROC_CPU.get(pid)
                            if prev is None:
                                _PREV_PROC_CPU[pid] = (now, proc_sec, 0.0)
                            elif (now - prev[0]) >= 0.2:
                                cpu_pct = round(max(0.0, min(100.0 * cores, ((proc_sec - prev[1]) / (now - prev[0])) * 100.0)), 1)
                                _PREV_PROC_CPU[pid] = (now, proc_sec, cpu_pct)
                            else:
                                cpu_pct = prev[2]
                finally:
                    ctypes.windll.kernel32.CloseHandle(hproc)
        except Exception:
            pass
        return rss_mb, cpu_pct

    # Linux /proc — sum RSS & CPU across wrapper shell + child JVM processes
    tree_pids = _collect_linux_tree_pids(pid)
    total_kb = 0
    total_cpu = 0.0
    hz = float(os.sysconf(os.sysconf_names["SC_CLK_TCK"]))
    now = time.monotonic()

    for p in tree_pids:
        try:
            with open(f"/proc/{p}/status", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        total_kb += int(line.split()[1])
                        break
        except Exception:
            pass

        try:
            with open(f"/proc/{p}/stat", "r", encoding="utf-8") as fh:
                raw = fh.read()
            rparen = raw.rfind(")")
            if rparen != -1:
                fields = raw[rparen + 2 :].split()
                utime = int(fields[11])
                stime = int(fields[12])
                proc_sec = (utime + stime) / hz
                with _PROC_CPU_LOCK:
                    prev = _PREV_PROC_CPU.get(p)
                    if prev is None:
                        _PREV_PROC_CPU[p] = (now, proc_sec, 0.0)
                        p_cpu = 0.0
                    elif (now - prev[0]) >= 0.2:
                        p_cpu = max(0.0, ((proc_sec - prev[1]) / (now - prev[0])) * 100.0)
                        _PREV_PROC_CPU[p] = (now, proc_sec, p_cpu)
                    else:
                        p_cpu = prev[2]
                    while len(_PREV_PROC_CPU) > 256:
                        _PREV_PROC_CPU.pop(next(iter(_PREV_PROC_CPU)))
                total_cpu += p_cpu
        except Exception:
            pass

    return round(total_kb / 1024.0, 1), round(total_cpu, 1)


def forget_process_cpu(pid: int | None) -> None:
    if pid:
        with _PROC_CPU_LOCK:
            _PREV_PROC_CPU.pop(pid, None)


def get_recommended_max_ram_mb() -> int:
    mem = _read_meminfo_mb()
    total = mem.get("total_mb", 0)
    if total <= 0:
        total = 8192
    return max(2048, int(total))


def get_dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def invalidate_size_cache(path: Path | None = None) -> None:
    global _STORAGE_CACHE
    with _CACHE_LOCK:
        _STORAGE_CACHE = (0.0, {})
        if path is None:
            _DIR_SIZE_CACHE.clear()
        else:
            _DIR_SIZE_CACHE.pop(str(path), None)


def get_dir_size_bytes_cached(path: Path, ttl_sec: float = 45.0) -> int:
    """Fast TTL-cached directory size lookup so stats polls never stall on large worlds."""
    key = str(path)
    now = time.time()
    with _CACHE_LOCK:
        hit = _DIR_SIZE_CACHE.get(key)
        if hit and (now - hit[0]) < ttl_sec:
            return hit[1]
    val = get_dir_size_bytes(path)
    with _CACHE_LOCK:
        _DIR_SIZE_CACHE[key] = (time.time(), val)
    return val


def get_java_bin(major: int) -> Path | None:
    exe = "java.exe" if IS_WINDOWS else "java"
    candidate = JAVA_DIR / str(major) / "bin" / exe
    if candidate.is_file() and (IS_WINDOWS or os.access(candidate, os.X_OK)):
        return candidate
    return None


def _get_java_version_cached(major: int, jbin: Path) -> str:
    try:
        mtime_ns = jbin.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    with _CACHE_LOCK:
        cached = _JAVA_VER_CACHE.get(major)
        if cached and cached[0] == mtime_ns and (time.time() - cached[1]) < 300:
            return cached[2]
    ver_str = f"Java {major}"
    try:
        proc = subprocess.run(
            [str(jbin), "-version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        first = (proc.stderr or proc.stdout).splitlines()
        if first:
            ver_str = first[0]
    except Exception:
        pass
    with _CACHE_LOCK:
        _JAVA_VER_CACHE[major] = (mtime_ns, time.time(), ver_str)
    return ver_str


def list_installed_javas() -> list[dict[str, Any]]:
    result = []
    for major in SUPPORTED_JAVA_MAJORS:
        jdir = JAVA_DIR / str(major)
        jbin = get_java_bin(major)
        installed = jbin is not None
        size_mb = (
            round(get_dir_size_bytes_cached(jdir, ttl_sec=120.0) / (1024 * 1024), 1)
            if jdir.exists()
            else 0.0
        )
        ver_str = _get_java_version_cached(major, jbin) if jbin else ""
        result.append(
            {
                "major": major,
                "installed": installed,
                "path": str(jbin) if jbin else "",
                "size_mb": size_mb,
                "version_str": ver_str,
            }
        )
    return result


def get_storage_breakdown(server_names: dict[str, str] | None = None) -> dict[str, Any]:
    global _STORAGE_CACHE
    now = time.time()
    with _CACHE_LOCK:
        ts, cached = _STORAGE_CACHE
        if cached and (now - ts) < 15.0:
            out = dict(cached)
            if server_names:
                out["servers"] = [
                    {**s, "name": server_names.get(s["id"], s["name"])}
                    for s in cached.get("servers", [])
                ]
            return out

    disk = get_disk_info()
    panel_code_bytes = sum(
        p.stat().st_size for p in BASE_DIR.glob("*.py") if p.is_file()
    ) + get_dir_size_bytes_cached(BASE_DIR / "static", ttl_sec=60.0)
    bin_bytes = get_dir_size_bytes_cached(BIN_DIR, ttl_sec=120.0)
    data_bytes = get_dir_size_bytes_cached(DATA_DIR, ttl_sec=45.0)
    java_bytes = get_dir_size_bytes_cached(JAVA_DIR, ttl_sec=120.0)
    backups_bytes = get_dir_size_bytes_cached(BACKUPS_DIR, ttl_sec=45.0)

    servers_list = []
    servers_total_bytes = 0
    if SERVERS_DIR.exists():
        for entry in sorted(SERVERS_DIR.iterdir()):
            if entry.is_dir() and not entry.is_symlink():
                sz = get_dir_size_bytes_cached(entry, ttl_sec=45.0)
                servers_total_bytes += sz
                servers_list.append(
                    {
                        "id": entry.name,
                        "name": (server_names or {}).get(entry.name, entry.name),
                        "size_mb": round(sz / (1024 * 1024), 1),
                    }
                )

    crafty_neko_total_mb = round(
        (panel_code_bytes + bin_bytes + data_bytes + java_bytes + servers_total_bytes + backups_bytes)
        / (1024 * 1024),
        1,
    )
    res = {
        "disk": disk,
        "panel_code_mb": round(panel_code_bytes / (1024 * 1024), 2),
        "bin_mb": round(bin_bytes / (1024 * 1024), 1),
        "data_mb": round(data_bytes / (1024 * 1024), 1),
        "java_mb": round(java_bytes / (1024 * 1024), 1),
        "backups_mb": round(backups_bytes / (1024 * 1024), 1),
        "servers_mb": round(servers_total_bytes / (1024 * 1024), 1),
        "sanourah_total_mb": crafty_neko_total_mb,
        "crafty_neko_total_mb": crafty_neko_total_mb,
        "servers": servers_list,
    }
    with _CACHE_LOCK:
        _STORAGE_CACHE = (now, res)
    return res


def get_system_stats() -> dict[str, Any]:
    _ensure_sampler()
    mem = _read_meminfo_mb()
    disk = get_disk_info()
    try:
        load1, load5, load15 = os.getloadavg()
    except (OSError, AttributeError):
        load1 = load5 = load15 = 0.0
    with _HISTORY_LOCK:
        hist = list(_SYS_HISTORY)
    cpu = hist[-1]["cpu"] if hist else _sample_cpu_percent()
    return {
        "os": platform.system().lower(),
        "arch": platform.machine(),
        "cpu_percent": cpu,
        "cpu_cores": os.cpu_count() or 1,
        "load_avg": [round(load1, 2), round(load5, 2), round(load15, 2)],
        "memory": mem,
        "recommended_max_ram_mb": get_recommended_max_ram_mb(),
        "disk": disk,
        "javas": list_installed_javas(),
        "history": hist,
    }


def download_file(
    url: str,
    dest_path: Path,
    min_free_after_mb: int = 300,
    progress_cb: Callable[[int, int], None] | None = None,
    headers: dict[str, str] | None = None,
    allow_private: bool = False,
    require_https: bool = False,
    max_bytes: int = 4 * 1024 * 1024 * 1024,
) -> Path:
    """Stream download an http(s) URL to dest_path, enforcing SSRF checks, byte caps & free disk space."""
    clean_url = validate_http_url(url, allow_private=allow_private, require_https=require_https)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_name(f".{dest_path.name}.{os.getpid()}.{secrets.token_hex(4)}.part")
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(clean_url, headers=req_headers)
    try:
        with safe_urlopen(req, timeout=120, allow_private=allow_private, require_https=require_https) as resp:
            try:
                total = int(resp.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0
            if total > max_bytes:
                raise ValueError(
                    f"Remote file ({total // (1024 * 1024)} MB) exceeds maximum allowed download size "
                    f"({max_bytes // (1024 * 1024)} MB)."
                )
            if total > 0:
                needed_mb = int(total / (1024 * 1024)) + min_free_after_mb
                require_free_disk_mb(needed_mb)
            else:
                require_free_disk_mb(min_free_after_mb)

            downloaded = 0
            next_disk_check = 16 * 1024 * 1024
            with open(tmp_path, "wb") as out:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        raise RuntimeError(
                            f"Download exceeded maximum allowed size ({max_bytes // (1024 * 1024)} MB)."
                        )
                    out.write(chunk)
                    if downloaded >= next_disk_check:
                        require_free_disk_mb(min_free_after_mb)
                        next_disk_check = downloaded + (16 * 1024 * 1024)
                    if progress_cb:
                        progress_cb(downloaded, total)
        os.replace(tmp_path, dest_path)
        return dest_path
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def ensure_java(major: int) -> Path:
    """Ensure portable Adoptium JRE for the given major version is installed."""
    if major not in SUPPORTED_JAVA_MAJORS:
        raise ValueError(
            f"Unsupported Java version {major}. Supported: {SUPPORTED_JAVA_MAJORS}"
        )

    existing = get_java_bin(major)
    if existing:
        return existing

    with _java_lock(major):
        existing = get_java_bin(major)
        if existing:
            return existing

        require_free_disk_mb(350)
        JAVA_DIR.mkdir(parents=True, exist_ok=True)
        TMP_DIR.mkdir(parents=True, exist_ok=True)

        mach = platform.machine().lower()
        adopt_arch = "aarch64" if mach in ("aarch64", "arm64") else "x64"
        adopt_os = "windows" if IS_WINDOWS else "linux"
        api_url = (
            f"https://api.adoptium.net/v3/assets/latest/{major}/hotspot"
            f"?architecture={adopt_arch}&image_type=jre&os={adopt_os}&vendor=eclipse"
        )
        req = urllib.request.Request(api_url, headers={"User-Agent": USER_AGENT})
        with safe_urlopen(req, timeout=20, allow_private=False, require_https=True) as resp:
            assets = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))
        if not assets:
            raise RuntimeError(f"No Adoptium JRE {major} asset found for {adopt_os}/{adopt_arch}.")

        pkg = assets[0]["binary"]["package"]
        pkg_url = pkg["link"]
        expected_sha = str(pkg.get("checksum") or "").strip().lower()
        is_zip = pkg_url.lower().endswith(".zip") or IS_WINDOWS
        archive_path = TMP_DIR / f"jre-{major}-{secrets.token_hex(4)}.{'zip' if is_zip else 'tar.gz'}"
        extract_tmp = JAVA_DIR / f".tmp-{major}"
        target_dir = JAVA_DIR / str(major)

        try:
            download_file(
                pkg_url,
                archive_path,
                min_free_after_mb=300,
                require_https=True,
                max_bytes=600 * 1024 * 1024,
            )
            if len(expected_sha) == 64:
                h = hashlib.sha256()
                with open(archive_path, "rb") as fh:
                    while True:
                        blk = fh.read(512 * 1024)
                        if not blk:
                            break
                        h.update(blk)
                if h.hexdigest().lower() != expected_sha:
                    raise RuntimeError("Adoptium JRE SHA-256 checksum mismatch; aborting installation.")

            if extract_tmp.exists():
                shutil.rmtree(extract_tmp)
            extract_tmp.mkdir(parents=True, exist_ok=True)
            base_resolved = extract_tmp.resolve()
            max_uncompressed = 1500 * 1024 * 1024
            total_uncompressed = 0

            if is_zip:
                with zipfile.ZipFile(archive_path, "r") as zf:
                    infos = zf.infolist()
                    if len(infos) > 10000:
                        raise RuntimeError("Unsafe JRE archive: too many entries.")
                    for info in infos:
                        total_uncompressed += max(0, int(info.file_size))
                        if total_uncompressed > max_uncompressed:
                            raise RuntimeError("Unsafe JRE archive: uncompressed size limit exceeded.")
                        member_path = (extract_tmp / info.filename).resolve()
                        if not (
                            member_path == base_resolved
                            or str(member_path).startswith(str(base_resolved) + os.sep)
                        ):
                            raise RuntimeError(f"Unsafe zip path detected: {info.filename}")
                    zf.extractall(extract_tmp)
            else:
                with tarfile.open(archive_path, "r:gz") as tf:
                    members = tf.getmembers()
                    if len(members) > 10000:
                        raise RuntimeError("Unsafe JRE archive: too many entries.")
                    for member in members:
                        if member.isdev() or member.isfifo() or member.ischr() or member.isblk():
                            raise RuntimeError(f"Unsafe device/FIFO tar entry detected: {member.name}")
                        if hasattr(member, "issparse") and member.issparse():
                            raise RuntimeError(f"Unsafe sparse tar entry detected: {member.name}")
                        total_uncompressed += max(0, int(member.size))
                        if total_uncompressed > max_uncompressed:
                            raise RuntimeError("Unsafe JRE archive: uncompressed size limit exceeded.")
                        if member.issym() or member.islnk():
                            link_target = (extract_tmp / Path(member.name).parent / member.linkname).resolve()
                            if not (
                                link_target == base_resolved
                                or str(link_target).startswith(str(base_resolved) + os.sep)
                            ):
                                raise RuntimeError(f"Unsafe tar symlink detected: {member.name}")
                        member_path = (extract_tmp / member.name).resolve()
                        if not (
                            member_path == base_resolved
                            or str(member_path).startswith(str(base_resolved) + os.sep)
                        ):
                            raise RuntimeError(f"Unsafe tar path detected: {member.name}")
                        # Strip any setuid/setgid/sticky bits
                        member.mode &= 0o777
                    if hasattr(tarfile, "data_filter"):
                        tf.extractall(extract_tmp, filter="data")
                    else:
                        tf.extractall(extract_tmp)

            children = [p for p in extract_tmp.iterdir() if p.is_dir()]
            if len(children) != 1:
                raise RuntimeError("Unexpected Adoptium archive directory layout.")

            if target_dir.exists():
                shutil.rmtree(target_dir)
            shutil.move(str(children[0]), str(target_dir))
        finally:
            archive_path.unlink(missing_ok=True)
            if extract_tmp.exists():
                shutil.rmtree(extract_tmp, ignore_errors=True)

        invalidate_size_cache(JAVA_DIR)
        jbin = get_java_bin(major)
        if not jbin:
            raise RuntimeError(f"Java {major} extraction completed but java binary is missing.")
        return jbin


def remove_java(major: int) -> None:
    if major not in SUPPORTED_JAVA_MAJORS:
        raise ValueError(f"Unsupported Java version {major}.")
    with _java_lock(major):
        target_dir = JAVA_DIR / str(major)
        if target_dir.exists():
            shutil.rmtree(target_dir)
    with _CACHE_LOCK:
        _JAVA_VER_CACHE.pop(major, None)
    invalidate_size_cache(JAVA_DIR / str(major))


def _depotdownloader_asset_name() -> str:
    sys_name = platform.system().lower()
    mach = platform.machine().lower()
    if mach in ("x86_64", "amd64"):
        arch = "x64"
    elif mach in ("aarch64", "arm64"):
        arch = "arm64"
    else:
        raise RuntimeError(f"Unsupported CPU architecture for DepotDownloader: {mach}")

    if sys_name == "windows" or IS_WINDOWS:
        return f"DepotDownloader-windows-{arch}.zip"
    if sys_name == "linux":
        return f"DepotDownloader-linux-{arch}.zip"
    if sys_name == "darwin":
        return f"DepotDownloader-macos-{arch}.zip"
    raise RuntimeError(f"Unsupported OS for DepotDownloader: {sys_name}")


def _resolve_depotdownloader_url(asset_name: str) -> str:
    fallback_url = (
        f"https://github.com/SteamRE/DepotDownloader/releases/download/"
        f"DepotDownloader_{DEPOTDOWNLOADER_FALLBACK_VER}/{asset_name}"
    )
    try:
        req = urllib.request.Request(
            DEPOTDOWNLOADER_LATEST_API,
            headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
        )
        with safe_urlopen(req, timeout=15, allow_private=False, require_https=True) as resp:
            data = json.loads(resp.read(1024 * 1024).decode("utf-8"))
        for asset in data.get("assets") or []:
            if asset.get("name") == asset_name and asset.get("browser_download_url"):
                return str(asset["browser_download_url"])
    except Exception:
        pass
    return fallback_url


def ensure_depotdownloader(log_cb: Callable[[str], None] | None = None) -> Path:
    """Ensure portable 64-bit SteamRE/DepotDownloader binary is installed under bin/depotdownloader."""
    bin_name = "DepotDownloader.exe" if IS_WINDOWS else "DepotDownloader"
    target_bin = DEPOTDOWNLOADER_DIR / bin_name

    with _DEPOT_LOCK:
        if target_bin.is_file() and not target_bin.is_symlink():
            if not IS_WINDOWS:
                try:
                    target_bin.chmod(target_bin.stat().st_mode | 0o111)
                except OSError:
                    pass
            return target_bin

        require_free_disk_mb(250)
        BIN_DIR.mkdir(parents=True, exist_ok=True)
        TMP_DIR.mkdir(parents=True, exist_ok=True)

        asset_name = _depotdownloader_asset_name()
        url = _resolve_depotdownloader_url(asset_name)
        if log_cb:
            log_cb(f"[Sanourah] Installing portable DepotDownloader ({asset_name})...")

        archive_path = TMP_DIR / f"depotdownloader-{secrets.token_hex(4)}.zip"
        extract_tmp = BIN_DIR / f".tmp-depotdownloader-{secrets.token_hex(3)}"
        try:
            download_file(
                url,
                archive_path,
                min_free_after_mb=200,
                require_https=True,
                max_bytes=200 * 1024 * 1024,
            )
            extract_tmp.mkdir(parents=True, exist_ok=True)
            base_resolved = extract_tmp.resolve()
            total_uncompressed = 0
            with zipfile.ZipFile(archive_path, "r") as zf:
                infos = zf.infolist()
                if len(infos) > 200:
                    raise RuntimeError("DepotDownloader archive has too many entries.")
                for info in infos:
                    if info.filename.startswith("/") or ".." in info.filename.replace("\\", "/").split("/"):
                        raise RuntimeError(f"Unsafe path in DepotDownloader archive: {info.filename}")
                    if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                        raise RuntimeError(f"Unsafe symlink in DepotDownloader archive: {info.filename}")
                    total_uncompressed += max(0, int(info.file_size))
                    if total_uncompressed > 300 * 1024 * 1024:
                        raise RuntimeError("DepotDownloader archive uncompressed size exceeds 300 MB limit.")
                    member_path = (extract_tmp / info.filename).resolve()
                    if member_path != base_resolved and not str(member_path).startswith(str(base_resolved) + os.sep):
                        raise RuntimeError(f"Unsafe zip path in DepotDownloader archive: {info.filename}")
                zf.extractall(extract_tmp)

            found_bin = (
                extract_tmp / bin_name
                if (extract_tmp / bin_name).is_file()
                else next(extract_tmp.rglob(bin_name), None)
            )
            if not found_bin or not found_bin.is_file():
                raise RuntimeError(f"{bin_name} binary was not found in extracted DepotDownloader archive.")

            source_root = found_bin.parent
            if DEPOTDOWNLOADER_DIR.exists():
                shutil.rmtree(DEPOTDOWNLOADER_DIR)
            shutil.move(str(source_root), str(DEPOTDOWNLOADER_DIR))
            if not IS_WINDOWS:
                target_bin.chmod(target_bin.stat().st_mode | 0o111)
        finally:
            archive_path.unlink(missing_ok=True)
            if extract_tmp.exists():
                shutil.rmtree(extract_tmp, ignore_errors=True)

        if not target_bin.is_file():
            raise RuntimeError("DepotDownloader installation completed but binary is missing.")
        if log_cb:
            log_cb("[Sanourah] DepotDownloader ready.")
        return target_bin


def ensure_steam_sdk64(log_cb: Callable[[str], None] | None = None) -> Path | None:
    """Ensure Steamworks SDK redistributable steamclient.so (AppID 1007) is installed for Linux dedicated servers."""
    if IS_WINDOWS:
        return None

    sdk_target = STEAM_SDK_DIR / "linux64" / "steamclient.so"
    home_sdk = Path.home() / ".steam" / "sdk64" / "steamclient.so"

    def _sync_home_sdk(src: Path) -> None:
        try:
            home_sdk.parent.mkdir(parents=True, exist_ok=True)
            if not home_sdk.exists() or home_sdk.stat().st_size != src.stat().st_size:
                part = home_sdk.parent / f".steamclient.so.{os.getpid()}.part"
                shutil.copy2(str(src), str(part))
                os.replace(part, home_sdk)
        except OSError:
            pass

    with _STEAM_SDK_LOCK:
        if sdk_target.is_file() and not sdk_target.is_symlink():
            _sync_home_sdk(sdk_target)
            return sdk_target

        dd_bin = ensure_depotdownloader(log_cb=log_cb)
        require_free_disk_mb(250)
        STEAM_SDK_DIR.mkdir(parents=True, exist_ok=True)
        TMP_DIR.mkdir(parents=True, exist_ok=True)

        if log_cb:
            log_cb("[Sanourah] Installing Steamworks SDK runtime (AppID 1007)...")

        env = os.environ.copy()
        env.setdefault("DOTNET_BUNDLE_EXTRACT_BASE_DIR", str(TMP_DIR / "dotnet_bundle"))
        res = subprocess.run(
            [str(dd_bin), "-app", "1007", "-os", "linux", "-dir", str(STEAM_SDK_DIR)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=300,
        )
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()[-400:]
            raise RuntimeError(f"Failed to download Steamworks SDK (exit {res.returncode}): {detail}")

        if not sdk_target.is_file():
            found = next(
                (p for p in STEAM_SDK_DIR.rglob("steamclient.so") if p.is_file() and "linux64" in p.as_posix()),
                None,
            ) or next((p for p in STEAM_SDK_DIR.rglob("steamclient.so") if p.is_file()), None)
            if not found:
                raise RuntimeError("Steamworks SDK download finished but steamclient.so was not found.")
            sdk_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(found), str(sdk_target))

        _sync_home_sdk(sdk_target)
        if log_cb:
            log_cb("[Sanourah] Steamworks SDK (steamclient.so) ready.")
        return sdk_target
