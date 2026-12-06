"""Local NAS & Offsite cloud backup syncing for Crafty Neko (Mounted NAS, SFTP/SSH, WebDAV, S3/R2/B2, rclone)."""

from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import hmac
import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import db
import runtime_mgr
import webhooks

ALLOWED_PROVIDERS = ("none", "local_dir", "sftp", "webdav", "s3", "rclone")
_BUCKET_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
_REGION_RE = re.compile(r"^[a-zA-Z0-9._-]{1,40}$")
_RCLONE_REMOTE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}:[A-Za-z0-9._/\- ]{0,200}$")
_SFTP_HOST_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]{1,253}$")
_SFTP_USER_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_CLOUD_UPLOAD_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="crafty-cloud")


def _url_origin_key(url: str) -> tuple[str, str, int]:
    clean = (url or "").strip()
    if not clean:
        return ("", "", 0)
    p = urllib.parse.urlparse(clean)
    scheme = (p.scheme or "").lower()
    host = (p.hostname or "").lower().rstrip(".")
    try:
        port = p.port or (443 if scheme == "https" else 80)
    except ValueError:
        port = 0
    return (scheme, host, port)


def _validate_rclone_remote(remote: str) -> str:
    clean = (remote or "").strip().rstrip("/")
    if not clean:
        return ""
    if clean.startswith("-") or not _RCLONE_REMOTE_RE.fullmatch(clean):
        raise ValueError(
            "Invalid rclone remote. Expected '<remote_name>:<subpath>' (e.g. gdrive:crafty-neko-backups)."
        )
    _, subpath = clean.split(":", 1)
    parts = [seg for seg in subpath.split("/") if seg]
    if any(seg in (".", "..") or seg.startswith("-") for seg in parts):
        raise ValueError("Invalid path segment in rclone remote.")
    return clean


def _clean_err_snippet(text: str, limit: int = 160) -> str:
    compact = re.sub(r"\s+", " ", (text or "").strip())
    return compact[:limit]


def _mask(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 4:
        return "*" * len(val)
    return f"{'*' * (len(val) - 4)}{val[-4:]}"


def _validate_local_nas_dir(raw_path: str, require_exists: bool = False) -> Path:
    clean = (raw_path or "").strip()
    if not clean or any(c in clean for c in ("\r", "\n", "\x00")):
        raise ValueError("NAS folder path is required.")
    if not os.path.isabs(clean):
        raise ValueError("NAS folder path must be an absolute path (e.g. /mnt/nas/crafty-backups).")
    raw_p = Path(clean)
    # Reject symlinks anywhere along the configured path
    for cand in [raw_p, *raw_p.parents]:
        if cand == Path("/"):
            break
        if cand.is_symlink():
            raise ValueError(f"NAS folder path cannot contain symlinks: {cand}")
    real = raw_p.resolve(strict=False)
    blocked_exact = {
        Path("/"),
        Path("/mnt"),
        Path("/media"),
        Path("/home"),
        Path.home().resolve(),
    }
    if real in blocked_exact:
        raise ValueError(f"Choose a dedicated subfolder inside {real} for NAS backups (e.g. {real}/crafty-backups).")
    blocked_prefixes = (
        Path("/bin"),
        Path("/sbin"),
        Path("/usr"),
        Path("/lib"),
        Path("/lib64"),
        Path("/etc"),
        Path("/proc"),
        Path("/sys"),
        Path("/dev"),
        Path("/boot"),
        Path("/run"),
        (Path.home() / ".ssh").resolve(),
        db.BASE_DIR.resolve(),
    )
    for pref in blocked_prefixes:
        if real == pref or str(real).startswith(str(pref).rstrip("/") + os.sep):
            raise ValueError(f"NAS folder path cannot point inside '{pref}'.")
    if require_exists:
        real.mkdir(parents=True, exist_ok=True)
        if not real.is_dir():
            raise ValueError(f"NAS folder '{real}' is not a directory.")
    return real


def _validate_sftp_key_path(raw_path: str) -> Path | None:
    clean = (raw_path or "").strip()
    if not clean:
        return None
    if clean.startswith("-") or any(c in clean for c in ("\r", "\n", "\x00")):
        raise ValueError("Invalid SFTP SSH key path.")
    expanded = Path(os.path.expanduser(clean))
    if not expanded.is_absolute():
        raise ValueError("SFTP SSH key path must be absolute or start with ~/.ssh/.")
    allowed_roots = ((Path.home() / ".ssh").resolve(), db.DATA_DIR.resolve())
    resolved = expanded.resolve(strict=False)
    if not any(resolved == r or str(resolved).startswith(str(r) + os.sep) for r in allowed_roots):
        raise ValueError("SFTP SSH key must be located inside ~/.ssh/ or Crafty Neko data/.")
    if expanded.is_symlink():
        if not any(resolved == r or str(resolved).startswith(str(r) + os.sep) for r in allowed_roots):
            raise ValueError("SFTP SSH key symlink points outside allowed directories.")
    if not resolved.is_file():
        raise ValueError(f"SFTP SSH key file not found: {resolved}")
    return resolved


def _normalize_sftp_remote_dir(raw_dir: str) -> str:
    clean = (raw_dir or "").strip() or "crafty-neko-backups"
    if any(c in clean for c in ("\r", "\n", "\x00", '"', "\\")):
        raise ValueError("Invalid characters in SFTP remote directory.")
    is_abs = clean.startswith("/")
    parts = [p for p in clean.split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise ValueError("SFTP remote directory cannot contain '..'.")
    if not parts:
        return "/" if is_abs else "crafty-neko-backups"
    joined = "/".join(parts)
    return f"/{joined}" if is_abs else joined


def _sftp_mkdir_lines(remote_dir: str) -> tuple[str, list[str]]:
    norm = _normalize_sftp_remote_dir(remote_dir)
    if norm == "/":
        return norm, []
    is_abs = norm.startswith("/")
    parts = [p for p in norm.split("/") if p]
    lines: list[str] = []
    acc = ""
    for part in parts:
        acc = f"{acc}/{part}" if (acc or is_abs) else part
        lines.append(f'-mkdir "{acc}"')
    return norm, lines


def _run_sftp_batch(cfg: dict[str, Any], batch_lines: list[str], timeout: int = 120) -> str:
    sftp_bin = shutil.which("sftp")
    if not sftp_bin:
        raise RuntimeError("`sftp` CLI is not installed on this host.")
    host = str(cfg.get("sftp_host") or "").strip()
    user = str(cfg.get("sftp_user") or "").strip()
    port = int(cfg.get("sftp_port") or 22)
    sftp_pass = str(cfg.get("sftp_pass") or "")
    key_raw = str(cfg.get("sftp_key_path") or "").strip()
    if not host or host.startswith("-") or not _SFTP_HOST_RE.fullmatch(host):
        raise ValueError("Valid SFTP NAS host/IP is required.")
    if not user or user.startswith("-") or not _SFTP_USER_RE.fullmatch(user):
        raise ValueError("Valid SFTP username is required.")
    if port < 1 or port > 65535:
        raise ValueError("SFTP port must be between 1 and 65535.")
    key_path = _validate_sftp_key_path(key_raw) if key_raw else None

    with tempfile.TemporaryDirectory(prefix="crafty-sftp-") as tmpdir:
        os.chmod(tmpdir, 0o700)
        batch_file = Path(tmpdir) / "batch.txt"
        batch_file.write_text("\n".join(batch_lines) + "\n", encoding="utf-8")
        os.chmod(batch_file, 0o600)

        env = os.environ.copy()
        env["LC_ALL"] = "C"
        cmd = [
            sftp_bin,
            "-P",
            str(port),
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ConnectTimeout=12",
            "-o",
            "ServerAliveInterval=15",
            "-b",
            str(batch_file),
        ]
        if key_path is not None:
            cmd.extend(["-i", str(key_path)])
        if sftp_pass:
            askpass_file = Path(tmpdir) / "askpass.sh"
            askpass_file.write_text('#!/bin/sh\nprintf \'%s\\n\' "$CRAFTY_SFTP_PASS"\n', encoding="utf-8")
            os.chmod(askpass_file, 0o700)
            env["CRAFTY_SFTP_PASS"] = sftp_pass
            env["SSH_ASKPASS"] = str(askpass_file)
            env["SSH_ASKPASS_REQUIRE"] = "force"
            env["DISPLAY"] = "crafty:0"
            cmd.extend(["-o", "NumberOfPasswordPrompts=1"])
            if key_path is None:
                cmd.extend(["-o", "PreferredAuthentications=keyboard-interactive,password,publickey"])
        else:
            cmd.extend(["-o", "BatchMode=yes"])
        cmd.append(f"{user}@{host}")

        proc = subprocess.run(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            start_new_session=True,
        )
        if proc.returncode != 0:
            err_txt = (proc.stderr or proc.stdout or "").strip()
            if sftp_pass:
                err_txt = err_txt.replace(sftp_pass, "***")
            raise RuntimeError(f"SFTP NAS error: {_clean_err_snippet(err_txt, 260)}")
        return proc.stdout


def get_config(mask_secrets: bool = True) -> dict[str, Any]:
    s3_secret = db.get_setting("cloud_s3_secret_key", "")
    wd_pass = db.get_setting("cloud_webdav_pass", "")
    sftp_pass = db.get_setting("cloud_sftp_pass", "")
    cfg: dict[str, Any] = {
        "provider": db.get_setting("cloud_backup_provider", "none"),
        "auto_sync": db.get_setting("cloud_backup_auto_sync", "0") == "1",
        "keep_count": max(0, int(db.get_setting("cloud_keep_count", "0") or 0)),
        "global_backup_enabled": db.get_setting("global_backup_enabled", "0") == "1",
        "global_backup_interval_hours": max(1, int(db.get_setting("global_backup_interval_hours", "24") or 24)),
        "global_backup_keep_count": max(1, int(db.get_setting("global_backup_keep_count", "3") or 3)),
        "global_backup_only_online": db.get_setting("global_backup_only_online", "0") == "1",
        "global_last_backup_at": db.get_setting("global_last_backup_at", ""),
        "local_path": db.get_setting("cloud_local_path", ""),
        "sftp_host": db.get_setting("cloud_sftp_host", ""),
        "sftp_port": max(1, int(db.get_setting("cloud_sftp_port", "22") or 22)),
        "sftp_user": db.get_setting("cloud_sftp_user", ""),
        "sftp_key_path": db.get_setting("cloud_sftp_key_path", ""),
        "sftp_remote_dir": db.get_setting("cloud_sftp_remote_dir", "crafty-neko-backups"),
        "sftp_pass_configured": bool(sftp_pass),
        "sftp_pass_masked": _mask(sftp_pass),
        "sftp_installed": shutil.which("sftp") is not None,
        "s3_endpoint": db.get_setting("cloud_s3_endpoint", ""),
        "s3_bucket": db.get_setting("cloud_s3_bucket", ""),
        "s3_region": db.get_setting("cloud_s3_region", "auto") or "auto",
        "s3_prefix": db.get_setting("cloud_s3_prefix", "crafty-neko-backups"),
        "s3_access_key": db.get_setting("cloud_s3_access_key", ""),
        "s3_secret_configured": bool(s3_secret),
        "s3_secret_masked": _mask(s3_secret),
        "webdav_url": db.get_setting("cloud_webdav_url", ""),
        "webdav_user": db.get_setting("cloud_webdav_user", ""),
        "webdav_pass_configured": bool(wd_pass),
        "webdav_pass_masked": _mask(wd_pass),
        "rclone_remote": db.get_setting("cloud_rclone_remote", ""),
        "rclone_installed": shutil.which("rclone") is not None,
    }
    if not mask_secrets:
        cfg["s3_secret_key"] = s3_secret
        cfg["webdav_pass"] = wd_pass
        cfg["sftp_pass"] = sftp_pass
    return cfg


def save_config(payload: dict[str, Any]) -> dict[str, Any]:
    if "provider" in payload:
        prov = str(payload["provider"] or "none").strip().lower()
        if prov not in ALLOWED_PROVIDERS:
            raise ValueError(f"Unsupported backup sync provider '{prov}'.")
        db.set_setting("cloud_backup_provider", prov)

    if "auto_sync" in payload:
        db.set_setting("cloud_backup_auto_sync", "1" if payload["auto_sync"] else "0")

    if "keep_count" in payload:
        kc = int(payload["keep_count"] or 0)
        if kc < 0 or kc > 100:
            raise ValueError("Remote NAS retention count must be between 0 and 100.")
        db.set_setting("cloud_keep_count", str(kc))

    if "global_backup_enabled" in payload:
        db.set_setting("global_backup_enabled", "1" if payload["global_backup_enabled"] else "0")

    if "global_backup_interval_hours" in payload:
        ih = int(payload["global_backup_interval_hours"] or 24)
        if ih < 1 or ih > 168:
            raise ValueError("Whole-app backup interval must be between 1 and 168 hours.")
        db.set_setting("global_backup_interval_hours", str(ih))

    if "global_backup_keep_count" in payload:
        gk = int(payload["global_backup_keep_count"] or 3)
        if gk < 1 or gk > 50:
            raise ValueError("Whole-app keep backups count must be between 1 and 50.")
        db.set_setting("global_backup_keep_count", str(gk))

    if "global_backup_only_online" in payload:
        db.set_setting("global_backup_only_online", "1" if payload["global_backup_only_online"] else "0")

    if "local_path" in payload:
        lp = str(payload["local_path"] or "").strip()
        if lp:
            lp = str(_validate_local_nas_dir(lp, require_exists=False))
        db.set_setting("cloud_local_path", lp)

    old_sftp_host = db.get_setting("cloud_sftp_host", "")
    old_sftp_user = db.get_setting("cloud_sftp_user", "")
    new_sftp_host = old_sftp_host
    new_sftp_user = old_sftp_user
    if "sftp_host" in payload:
        shost = str(payload["sftp_host"] or "").strip()
        if shost and (shost.startswith("-") or not _SFTP_HOST_RE.fullmatch(shost)):
            raise ValueError("Invalid SFTP host or IP address.")
        db.set_setting("cloud_sftp_host", shost)
        new_sftp_host = shost

    if "sftp_port" in payload:
        sport = int(payload["sftp_port"] or 22)
        if sport < 1 or sport > 65535:
            raise ValueError("SFTP port must be between 1 and 65535.")
        db.set_setting("cloud_sftp_port", str(sport))

    if "sftp_user" in payload:
        suser = str(payload["sftp_user"] or "").strip()
        if suser and (suser.startswith("-") or not _SFTP_USER_RE.fullmatch(suser)):
            raise ValueError("Invalid SFTP username.")
        db.set_setting("cloud_sftp_user", suser)
        new_sftp_user = suser

    if "sftp_remote_dir" in payload:
        sdir = _normalize_sftp_remote_dir(str(payload["sftp_remote_dir"] or ""))
        db.set_setting("cloud_sftp_remote_dir", sdir)

    if "sftp_key_path" in payload:
        skp = str(payload["sftp_key_path"] or "").strip()
        if skp:
            skp = str(_validate_sftp_key_path(skp))
        db.set_setting("cloud_sftp_key_path", skp)

    new_sftp_pass = str(payload.get("sftp_pass") or "").strip()
    if payload.get("sftp_clear_pass"):
        db.set_setting("cloud_sftp_pass", "")
    elif new_sftp_pass:
        if any(c in new_sftp_pass for c in ("\r", "\n", "\x00")):
            raise ValueError("Invalid characters in SFTP password.")
        db.set_setting("cloud_sftp_pass", new_sftp_pass)
    elif (
        ("sftp_host" in payload and old_sftp_host and new_sftp_host.lower() != old_sftp_host.lower())
        or ("sftp_user" in payload and old_sftp_user and new_sftp_user != old_sftp_user)
    ):
        db.set_setting("cloud_sftp_pass", "")

    old_s3_ep = db.get_setting("cloud_s3_endpoint", "")
    new_s3_ep = old_s3_ep
    if "s3_endpoint" in payload:
        ep = str(payload["s3_endpoint"] or "").strip().rstrip("/")
        if ep:
            runtime_mgr.validate_http_url(ep, allow_private=True, resolve_dns=False)
        db.set_setting("cloud_s3_endpoint", ep)
        new_s3_ep = ep

    if "s3_bucket" in payload:
        bucket = str(payload["s3_bucket"] or "").strip()
        if bucket and not _BUCKET_RE.fullmatch(bucket):
            raise ValueError("Invalid S3 bucket name.")
        db.set_setting("cloud_s3_bucket", bucket)

    if "s3_region" in payload:
        reg = str(payload["s3_region"] or "auto").strip() or "auto"
        if not _REGION_RE.fullmatch(reg):
            raise ValueError("Invalid S3 region identifier.")
        db.set_setting("cloud_s3_region", reg[:40])

    if "s3_prefix" in payload:
        pref = str(payload["s3_prefix"] or "").strip().strip("/")
        if any(c in pref for c in ("\r", "\n", "\x00")) or ".." in pref.split("/"):
            raise ValueError("Invalid S3 key prefix.")
        db.set_setting("cloud_s3_prefix", pref[:120])

    if "s3_access_key" in payload:
        ak = str(payload["s3_access_key"] or "").strip()
        if any(c in ak for c in ("\r", "\n", "\x00")):
            raise ValueError("Invalid characters in S3 access key.")
        db.set_setting("cloud_s3_access_key", ak)

    new_s3_secret = str(payload.get("s3_secret_key") or "").strip()
    if payload.get("s3_clear_secret"):
        db.set_setting("cloud_s3_secret_key", "")
    elif new_s3_secret:
        db.set_setting("cloud_s3_secret_key", new_s3_secret)
    elif "s3_endpoint" in payload and old_s3_ep and _url_origin_key(new_s3_ep) != _url_origin_key(old_s3_ep):
        # Prevent exfiltrating stored S3 secret key when switching to a different endpoint host
        db.set_setting("cloud_s3_secret_key", "")

    old_wd_url = db.get_setting("cloud_webdav_url", "")
    new_wd_url = old_wd_url
    if "webdav_url" in payload:
        wurl = str(payload["webdav_url"] or "").strip().rstrip("/")
        if wurl:
            runtime_mgr.validate_http_url(wurl, allow_private=True, resolve_dns=False)
        db.set_setting("cloud_webdav_url", wurl)
        new_wd_url = wurl

    if "webdav_user" in payload:
        wu = str(payload["webdav_user"] or "").strip()
        if any(c in wu for c in ("\r", "\n", "\x00")):
            raise ValueError("Invalid characters in WebDAV username.")
        db.set_setting("cloud_webdav_user", wu)

    new_wd_pass = str(payload.get("webdav_pass") or "").strip()
    if payload.get("webdav_clear_pass"):
        db.set_setting("cloud_webdav_pass", "")
    elif new_wd_pass:
        db.set_setting("cloud_webdav_pass", new_wd_pass)
    elif "webdav_url" in payload and old_wd_url and _url_origin_key(new_wd_url) != _url_origin_key(old_wd_url):
        # Prevent exfiltrating stored WebDAV password when switching to a different host
        db.set_setting("cloud_webdav_pass", "")

    if "rclone_remote" in payload:
        remote = _validate_rclone_remote(str(payload["rclone_remote"] or ""))
        db.set_setting("cloud_rclone_remote", remote)

    return get_config(mask_secrets=True)


def _sha256_file_hex(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            chunk = fh.read(256 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _sign_hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _s3_request(
    method: str,
    endpoint: str,
    bucket: str,
    obj_key: str,
    region: str,
    access_key: str,
    secret_key: str,
    file_path: Path | None = None,
    timeout: int = 120,
) -> tuple[int, str]:
    clean_ep = runtime_mgr.validate_http_url(endpoint, allow_private=True).rstrip("/")
    bucket_clean = (bucket or "").strip()
    region_clean = (region or "auto").strip() or "auto"
    ak_clean = (access_key or "").strip()
    sk_clean = (secret_key or "").strip()
    if not bucket_clean or not ak_clean or not sk_clean:
        raise ValueError("S3 endpoint, bucket, access key, and secret key are required.")
    if not _BUCKET_RE.fullmatch(bucket_clean):
        raise ValueError("Invalid S3 bucket name.")
    if not _REGION_RE.fullmatch(region_clean):
        raise ValueError("Invalid S3 region identifier.")
    if any(c in ak_clean or c in sk_clean for c in ("\r", "\n", "\x00")):
        raise ValueError("Invalid control characters in S3 credentials.")

    conn, parsed = runtime_mgr.open_pinned_http_connection(
        clean_ep, timeout=timeout, allow_private=True
    )
    raw_host = parsed.hostname or ""
    host_fmt = f"[{raw_host}]" if ":" in raw_host else raw_host
    default_port = 443 if parsed.scheme == "https" else 80
    host = (
        host_fmt
        if (parsed.port is None or parsed.port == default_port)
        else f"{host_fmt}:{parsed.port}"
    )
    base_path = parsed.path.rstrip("/")
    rel = f"/{bucket_clean}/{obj_key.lstrip('/')}" if obj_key else f"/{bucket_clean}"
    raw_uri = (base_path + rel) if base_path else rel
    canonical_uri = urllib.parse.quote(raw_uri, safe="/~-_.")

    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    payload_hash = _sha256_file_hex(file_path) if file_path else hashlib.sha256(b"").hexdigest()
    headers_lower = {
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    signed_headers = ";".join(sorted(headers_lower.keys()))
    canonical_headers = "".join(f"{k}:{headers_lower[k]}\n" for k in sorted(headers_lower.keys()))
    canonical_req = "\n".join(
        [method.upper(), canonical_uri, "", canonical_headers, signed_headers, payload_hash]
    )

    scope = f"{date_stamp}/{region_clean}/s3/aws4_request"
    str_to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical_req.encode("utf-8")).hexdigest()]
    )
    k_date = _sign_hmac(f"AWS4{sk_clean}".encode("utf-8"), date_stamp)
    k_region = _sign_hmac(k_date, region_clean)
    k_service = _sign_hmac(k_region, "s3")
    k_signing = _sign_hmac(k_service, "aws4_request")
    sig = hmac.new(k_signing, str_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={ak_clean}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={sig}"
    )

    try:
        req_headers = {
            "Host": host,
            "x-amz-date": amz_date,
            "x-amz-content-sha256": payload_hash,
            "Authorization": auth_header,
            "User-Agent": "CraftyNeko-CloudBackup/1.09",
        }
        if file_path is not None:
            size = file_path.stat().st_size
            req_headers["Content-Length"] = str(size)
            req_headers["Content-Type"] = "application/gzip"
            conn.putrequest(method.upper(), canonical_uri, skip_host=True, skip_accept_encoding=True)
            for k, v in req_headers.items():
                conn.putheader(k, v)
            conn.endheaders()
            with open(file_path, "rb") as fh:
                while True:
                    chunk = fh.read(256 * 1024)
                    if not chunk:
                        break
                    conn.send(chunk)
        else:
            conn.request(method.upper(), canonical_uri, headers=req_headers)
        resp = conn.getresponse()
        body_txt = resp.read(2048).decode("utf-8", errors="replace")
        return resp.status, body_txt
    finally:
        conn.close()


def _webdav_request(
    method: str,
    full_url: str,
    user: str,
    password: str,
    file_path: Path | None = None,
    timeout: int = 120,
) -> tuple[int, str]:
    clean = runtime_mgr.validate_http_url(full_url, allow_private=True)
    if any(c in (user or "") or c in (password or "") for c in ("\r", "\n", "\x00")):
        raise ValueError("Invalid control characters in WebDAV credentials.")
    conn, parsed = runtime_mgr.open_pinned_http_connection(
        clean, timeout=timeout, allow_private=True
    )
    target_path = parsed.path or "/"
    if parsed.query:
        target_path += "?" + parsed.query
    try:
        req_headers = {"User-Agent": "CraftyNeko-CloudBackup/1.09"}
        if user or password:
            token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
            req_headers["Authorization"] = f"Basic {token}"
        if file_path is not None:
            req_headers["Content-Length"] = str(file_path.stat().st_size)
            req_headers["Content-Type"] = "application/gzip"
            conn.putrequest(method.upper(), target_path)
            for k, v in req_headers.items():
                conn.putheader(k, v)
            conn.endheaders()
            with open(file_path, "rb") as fh:
                while True:
                    chunk = fh.read(256 * 1024)
                    if not chunk:
                        break
                    conn.send(chunk)
        else:
            conn.request(method.upper(), target_path, headers=req_headers)
        resp = conn.getresponse()
        body_txt = resp.read(2048).decode("utf-8", errors="replace")
        return resp.status, body_txt
    finally:
        conn.close()


def _effective_config(override: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = get_config(mask_secrets=False)
    stored_s3_ep = cfg.get("s3_endpoint", "")
    stored_wd_url = cfg.get("webdav_url", "")
    stored_sftp_host = cfg.get("sftp_host", "")
    stored_sftp_user = cfg.get("sftp_user", "")
    if override:
        for k in (
            "provider",
            "local_path",
            "sftp_host",
            "sftp_port",
            "sftp_user",
            "sftp_pass",
            "sftp_key_path",
            "sftp_remote_dir",
            "keep_count",
            "s3_endpoint",
            "s3_bucket",
            "s3_region",
            "s3_prefix",
            "s3_access_key",
            "s3_secret_key",
            "webdav_url",
            "webdav_user",
            "webdav_pass",
            "rclone_remote",
        ):
            val = override.get(k)
            if val is not None and str(val).strip():
                cfg[k] = str(val).strip()

        ov_s3_ep = str(override.get("s3_endpoint") or "").strip()
        ov_s3_sk = str(override.get("s3_secret_key") or "").strip()
        if (
            ov_s3_ep
            and stored_s3_ep
            and _url_origin_key(ov_s3_ep) != _url_origin_key(stored_s3_ep)
            and not ov_s3_sk
            and cfg.get("s3_secret_key")
        ):
            raise ValueError("Re-enter the S3 secret key when testing a different S3 endpoint host.")

        ov_wd_url = str(override.get("webdav_url") or "").strip()
        ov_wd_pw = str(override.get("webdav_pass") or "").strip()
        if (
            ov_wd_url
            and stored_wd_url
            and _url_origin_key(ov_wd_url) != _url_origin_key(stored_wd_url)
            and not ov_wd_pw
            and cfg.get("webdav_pass")
        ):
            raise ValueError("Re-enter the WebDAV password when testing a different WebDAV URL host.")

        ov_sftp_host = str(override.get("sftp_host") or "").strip()
        ov_sftp_user = str(override.get("sftp_user") or "").strip()
        ov_sftp_pw = str(override.get("sftp_pass") or "").strip()
        if (
            (
                (ov_sftp_host and stored_sftp_host and ov_sftp_host.lower() != stored_sftp_host.lower())
                or (ov_sftp_user and stored_sftp_user and ov_sftp_user != stored_sftp_user)
            )
            and not ov_sftp_pw
            and cfg.get("sftp_pass")
        ):
            raise ValueError("Re-enter the SFTP password when testing a different NAS host or username.")

    if cfg.get("s3_bucket") and not _BUCKET_RE.fullmatch(cfg["s3_bucket"]):
        raise ValueError("Invalid S3 bucket name.")
    if cfg.get("s3_region") and not _REGION_RE.fullmatch(cfg["s3_region"]):
        raise ValueError("Invalid S3 region identifier.")
    if cfg.get("rclone_remote"):
        cfg["rclone_remote"] = _validate_rclone_remote(cfg["rclone_remote"])
    return cfg


def _local_dir_test(cfg: dict[str, Any]) -> dict[str, Any]:
    dest_root = _validate_local_nas_dir(cfg.get("local_path", ""), require_exists=True)
    probe = dest_root / f".crafty-neko-probe-{os.getpid()}.tmp"
    try:
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise RuntimeError(f"NAS folder '{dest_root}' is not writable: {exc}") from exc
    free_gb = round(shutil.disk_usage(dest_root).free / (1024 ** 3), 1)
    return {"ok": True, "message": f"Connected to NAS folder {dest_root} ({free_gb} GB free)!"}


def _local_dir_upload_file(local_file: Path, server_id: str, filename: str, cfg: dict[str, Any]) -> str:
    if not _SAFE_NAME_RE.fullmatch(server_id) or not _SAFE_NAME_RE.fullmatch(filename):
        raise ValueError("Invalid server ID or backup filename.")
    dest_root = _validate_local_nas_dir(cfg.get("local_path", ""), require_exists=True)
    srv_dir = dest_root / server_id
    if srv_dir.is_symlink():
        raise ValueError(f"Destination server folder '{srv_dir}' cannot be a symlink.")
    srv_dir.mkdir(parents=True, exist_ok=True)
    final_dest = srv_dir / filename
    tmp_part = srv_dir / f".{filename}.part"
    try:
        shutil.copy2(str(local_file), str(tmp_part))
        os.replace(tmp_part, final_dest)
    except Exception:
        tmp_part.unlink(missing_ok=True)
        raise
    keep = max(0, int(cfg.get("keep_count") or 0))
    if keep > 0:
        normal_bkps = sorted(
            [p for p in srv_dir.glob("backup-*.tar.gz") if not p.is_symlink() and p.is_file()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in normal_bkps[keep:]:
            old.unlink(missing_ok=True)
    return str(final_dest)


def _sftp_test(cfg: dict[str, Any]) -> dict[str, Any]:
    norm_dir, mkdir_lines = _sftp_mkdir_lines(cfg.get("sftp_remote_dir", ""))
    lines = mkdir_lines + [f'cd "{norm_dir}"', "pwd"]
    _run_sftp_batch(cfg, lines, timeout=20)
    return {
        "ok": True,
        "message": f"Connected to SFTP NAS {cfg['sftp_user']}@{cfg['sftp_host']}:{cfg.get('sftp_port', 22)} ({norm_dir})!",
    }


def _sftp_upload_file(local_file: Path, server_id: str, filename: str, cfg: dict[str, Any]) -> str:
    if not _SAFE_NAME_RE.fullmatch(server_id) or not _SAFE_NAME_RE.fullmatch(filename):
        raise ValueError("Invalid server ID or backup filename.")
    norm_dir = _normalize_sftp_remote_dir(cfg.get("sftp_remote_dir", ""))
    target_dir = f"{norm_dir.rstrip('/')}/{server_id}" if norm_dir != "/" else f"/{server_id}"
    _, mkdir_lines = _sftp_mkdir_lines(target_dir)
    part_path = f"{target_dir}/.{filename}.part"
    final_path = f"{target_dir}/{filename}"
    lines = mkdir_lines + [
        f'put "{local_file}" "{part_path}"',
        f'-rm "{final_path}"',
        f'rename "{part_path}" "{final_path}"',
    ]
    _run_sftp_batch(cfg, lines, timeout=600)

    keep = max(0, int(cfg.get("keep_count") or 0))
    if keep > 0:
        try:
            ls_out = _run_sftp_batch(cfg, [f'ls -1 "{target_dir}"'], timeout=25)
            found = sorted(
                {
                    os.path.basename(line.strip())
                    for line in ls_out.splitlines()
                    if re.fullmatch(r"backup-[A-Za-z0-9._-]+\.tar\.gz", os.path.basename(line.strip()))
                },
                reverse=True,
            )
            if len(found) > keep:
                rm_lines = [f'-rm "{target_dir}/{old_fn}"' for old_fn in found[keep:]]
                _run_sftp_batch(cfg, rm_lines, timeout=30)
        except Exception:
            pass
    return f"sftp://{cfg['sftp_host']}:{cfg.get('sftp_port', 22)}/{target_dir.lstrip('/')}/{filename}"


def test_connection(override: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = _effective_config(override)
    prov = (cfg.get("provider") or "none").lower()
    if prov == "none":
        raise ValueError("Select a NAS or cloud backup provider first.")

    if prov == "local_dir":
        return _local_dir_test(cfg)

    if prov == "sftp":
        return _sftp_test(cfg)

    if prov == "s3":
        status, body = _s3_request(
            "HEAD",
            cfg["s3_endpoint"],
            cfg["s3_bucket"],
            "",
            cfg.get("s3_region") or "auto",
            cfg["s3_access_key"],
            cfg.get("s3_secret_key", ""),
            file_path=None,
            timeout=15,
        )
        if not (200 <= status < 300):
            raise RuntimeError(f"S3 bucket check returned HTTP {status}: {_clean_err_snippet(body)}")
        return {"ok": True, "message": f"Connected to S3 bucket '{cfg['s3_bucket']}' (HTTP {status})."}

    if prov == "webdav":
        wurl = cfg.get("webdav_url", "").rstrip("/")
        if not wurl:
            raise ValueError("WebDAV URL is required.")
        status, body = _webdav_request(
            "OPTIONS", wurl + "/", cfg.get("webdav_user", ""), cfg.get("webdav_pass", ""), timeout=15
        )
        if status == 405:
            status, body = _webdav_request(
                "HEAD", wurl + "/", cfg.get("webdav_user", ""), cfg.get("webdav_pass", ""), timeout=15
            )
        if not (200 <= status < 300):
            raise RuntimeError(f"WebDAV endpoint returned HTTP {status}: {_clean_err_snippet(body)}")
        return {"ok": True, "message": f"Connected to WebDAV endpoint (HTTP {status})."}

    if prov == "rclone":
        if not shutil.which("rclone"):
            raise RuntimeError("`rclone` CLI is not installed on this host.")
        remote = _validate_rclone_remote(cfg.get("rclone_remote", ""))
        if not remote:
            raise ValueError("rclone remote path is required (e.g. gdrive:crafty-neko-backups).")
        res = subprocess.run(["rclone", "lsd", "--", remote], capture_output=True, text=True, timeout=20)
        if res.returncode != 0:
            raise RuntimeError(f"rclone check failed: {_clean_err_snippet(res.stderr or res.stdout, 200)}")
        return {"ok": True, "message": f"rclone remote '{remote}' is reachable."}

    raise ValueError(f"Unsupported provider: {prov}")


def upload_backup(server_id: str, file_path: Path, actor: str = "panel") -> dict[str, Any]:
    if not file_path.is_file() or file_path.is_symlink():
        raise FileNotFoundError(f"Backup archive not found: {file_path.name}")
    cfg = _effective_config()
    prov = (cfg.get("provider") or "none").lower()
    if prov == "none":
        raise ValueError("Offsite cloud backup provider is disabled (set to None).")

    fname = file_path.name
    if prov == "local_dir":
        dest_lbl = _local_dir_upload_file(file_path, server_id, fname, cfg)
    elif prov == "sftp":
        dest_lbl = _sftp_upload_file(file_path, server_id, fname, cfg)
    elif prov == "s3":
        prefix = (cfg.get("s3_prefix") or "").strip("/")
        key = "/".join(p for p in (prefix, server_id, fname) if p)
        status, body = _s3_request(
            "PUT",
            cfg["s3_endpoint"],
            cfg["s3_bucket"],
            key,
            cfg.get("s3_region") or "auto",
            cfg["s3_access_key"],
            cfg.get("s3_secret_key", ""),
            file_path=file_path,
            timeout=300,
        )
        if not (200 <= status < 300):
            raise RuntimeError(f"S3 upload failed (HTTP {status}): {_clean_err_snippet(body)}")
        dest_lbl = f"s3://{cfg['s3_bucket']}/{key}"
    elif prov == "webdav":
        base = cfg.get("webdav_url", "").rstrip("/")
        if not base:
            raise ValueError("WebDAV URL is not configured.")
        folder_url = f"{base}/{urllib.parse.quote(server_id, safe='')}"
        mk_status, _ = _webdav_request(
            "MKCOL", folder_url, cfg.get("webdav_user", ""), cfg.get("webdav_pass", ""), timeout=20
        )
        if not (200 <= mk_status < 300 or mk_status in (405, 409)):
            raise RuntimeError(f"WebDAV directory creation failed (HTTP {mk_status}).")
        target_url = f"{folder_url}/{urllib.parse.quote(fname, safe='')}"
        status, body = _webdav_request(
            "PUT",
            target_url,
            cfg.get("webdav_user", ""),
            cfg.get("webdav_pass", ""),
            file_path=file_path,
            timeout=300,
        )
        if not (200 <= status < 300):
            raise RuntimeError(f"WebDAV upload failed (HTTP {status}): {_clean_err_snippet(body)}")
        dest_lbl = target_url
    elif prov == "rclone":
        if not shutil.which("rclone"):
            raise RuntimeError("`rclone` CLI is not installed on this host.")
        remote = _validate_rclone_remote(cfg.get("rclone_remote", ""))
        if not remote:
            raise ValueError("rclone remote is not configured.")
        target = _validate_rclone_remote(f"{remote}/{server_id}")
        res = subprocess.run(
            ["rclone", "copy", "--", str(file_path), target],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if res.returncode != 0:
            raise RuntimeError(f"rclone copy failed: {_clean_err_snippet(res.stderr or res.stdout, 200)}")
        dest_lbl = f"{target}/{fname}"
    else:
        raise ValueError(f"Unsupported cloud backup provider: {prov}")

    db.add_audit_log(actor, "backup", f"Synced backup '{fname}' for '{server_id}' to {dest_lbl}")
    return {"ok": True, "provider": prov, "destination": dest_lbl, "filename": fname}


def upload_backup_async(server_id: str, file_path: Path, actor: str = "panel") -> None:
    def _worker() -> None:
        try:
            upload_backup(server_id, file_path, actor=actor)
        except Exception as exc:
            db.add_audit_log(actor, "backup", f"Offsite cloud sync failed for '{file_path.name}': {exc}")
            srv = db.get_server(server_id)
            webhooks.dispatch_event(
                "backup",
                server_id,
                srv["name"] if srv else server_id,
                f"Offsite cloud backup sync failed for `{file_path.name}`: {exc}",
            )

    try:
        _CLOUD_UPLOAD_POOL.submit(_worker)
    except RuntimeError:
        pass
