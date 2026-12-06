"""SQLite persistence, non-destructive migrations, RBAC, 2FA TOTP, schedules, and webhooks."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import runtime_mgr
import version

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "panel.db"

_DB_LOCK = threading.RLock()
_CONN_CACHE: dict[str, Any] = {"path": "", "conn": None}

_ALLOWED_SERVER_FIELDS = frozenset(
    {
        "name",
        "game_id",
        "software",
        "mc_version",
        "loader_version",
        "port",
        "extra_ports_json",
        "game_config_json",
        "cpu_quota_pct",
        "mem_limit_mb",
        "memory_mb",
        "java_major",
        "launch_mode",
        "launch_target",
        "jvm_args",
        "auto_restart",
        "auto_start",
        "backup_enabled",
        "backup_interval_hours",
        "backup_keep_count",
        "backup_nas_mode",
        "last_backup_at",
        "idle_stop_minutes",
        "restart_interval_hours",
        "last_restart_at",
        "action_token",
        "install_state",
        "install_error",
        "pack_source",
        "pack_id",
        "pack_version_id",
        "pack_version_name",
    }
)

ALLOWED_SCHEDULE_ACTIONS = ("command", "restart", "backup", "start", "stop")
ALLOWED_WEBHOOK_TYPES = ("discord", "slack", "custom")
ALLOWED_WEBHOOK_EVENTS = ("start", "stop", "crash", "player_join", "player_leave", "backup")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tighten_secret_perms() -> None:
    """Restrict data/ (0700) and SQLite DB files (0600) on POSIX hosts so local users cannot read secrets."""
    if os.name == "nt":
        return
    try:
        os.chmod(DATA_DIR, 0o700)
    except OSError:
        pass
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(DB_PATH) + suffix)
        if p.exists():
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass


def init_db() -> None:
    """Create tables, run non-destructive migrations, and seed default settings."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _tighten_secret_perms()
    with get_conn() as conn:
        conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;

            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'admin',
                token_version INTEGER NOT NULL DEFAULT 1,
                totp_secret TEXT NOT NULL DEFAULT '',
                totp_enabled INTEGER NOT NULL DEFAULT 0,
                totp_last_step INTEGER NOT NULL DEFAULT -1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS revoked_sessions (
                token_sha256 TEXT PRIMARY KEY,
                expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_revoked_sessions_exp ON revoked_sessions(expires_at);

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS servers (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                software TEXT NOT NULL,
                mc_version TEXT NOT NULL,
                port INTEGER NOT NULL,
                memory_mb INTEGER NOT NULL,
                java_major INTEGER NOT NULL,
                install_state TEXT NOT NULL,
                install_error TEXT,
                created_at TEXT NOT NULL,
                loader_version TEXT NOT NULL DEFAULT '',
                launch_mode TEXT NOT NULL DEFAULT 'jar',
                launch_target TEXT NOT NULL DEFAULT 'server.jar',
                jvm_args TEXT NOT NULL DEFAULT '',
                auto_restart INTEGER NOT NULL DEFAULT 0,
                auto_start INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS server_permissions (
                username TEXT NOT NULL,
                server_id TEXT NOT NULL,
                can_start_stop INTEGER NOT NULL DEFAULT 1,
                can_console INTEGER NOT NULL DEFAULT 0,
                can_files INTEGER NOT NULL DEFAULT 0,
                can_mods INTEGER NOT NULL DEFAULT 0,
                can_backups INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (username, server_id),
                FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE,
                FOREIGN KEY (server_id) REFERENCES servers(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS roles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS role_permissions (
                role_id INTEGER NOT NULL,
                server_id TEXT NOT NULL,
                can_start_stop INTEGER NOT NULL DEFAULT 1,
                can_console INTEGER NOT NULL DEFAULT 0,
                can_files INTEGER NOT NULL DEFAULT 0,
                can_mods INTEGER NOT NULL DEFAULT 0,
                can_backups INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (role_id, server_id),
                FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE CASCADE,
                FOREIGN KEY (server_id) REFERENCES servers(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS user_roles (
                username TEXT NOT NULL,
                role_id INTEGER NOT NULL,
                PRIMARY KEY (username, role_id),
                FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE,
                FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS server_schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                server_id TEXT NOT NULL,
                name TEXT NOT NULL,
                action TEXT NOT NULL,
                payload TEXT NOT NULL DEFAULT '',
                schedule_type TEXT NOT NULL DEFAULT 'interval',
                interval_minutes INTEGER NOT NULL DEFAULT 60,
                run_time TEXT NOT NULL DEFAULT '04:00',
                enabled INTEGER NOT NULL DEFAULT 1,
                last_run_at TEXT NOT NULL DEFAULT '',
                last_status TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (server_id) REFERENCES servers(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_schedules_srv ON server_schedules(server_id);

            CREATE TABLE IF NOT EXISTS server_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                game_id TEXT NOT NULL,
                software TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                config_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS webhooks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                server_id TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                webhook_type TEXT NOT NULL DEFAULT 'discord',
                events TEXT NOT NULL DEFAULT '["start","stop","crash","backup"]',
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                actor TEXT NOT NULL,
                category TEXT NOT NULL,
                message TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_audit_logs_ts ON audit_logs(ts);
            CREATE INDEX IF NOT EXISTS idx_audit_logs_cat ON audit_logs(category);
            """
        )

        # Non-destructive column migrations for users
        user_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(users)").fetchall()
        }
        for col, col_def in (
            ("role", "TEXT NOT NULL DEFAULT 'admin'"),
            ("token_version", "INTEGER NOT NULL DEFAULT 1"),
            ("totp_secret", "TEXT NOT NULL DEFAULT ''"),
            ("totp_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("totp_last_step", "INTEGER NOT NULL DEFAULT -1"),
        ):
            if col not in user_cols:
                conn.execute(f"ALTER TABLE users ADD COLUMN {col} {col_def}")

        # Non-destructive column migrations for servers
        srv_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(servers)").fetchall()
        }
        for col, col_def in (
            ("loader_version", "TEXT NOT NULL DEFAULT ''"),
            ("launch_mode", "TEXT NOT NULL DEFAULT 'jar'"),
            ("launch_target", "TEXT NOT NULL DEFAULT 'server.jar'"),
            ("jvm_args", "TEXT NOT NULL DEFAULT ''"),
            ("auto_restart", "INTEGER NOT NULL DEFAULT 0"),
            ("auto_start", "INTEGER NOT NULL DEFAULT 0"),
            ("backup_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("backup_interval_hours", "INTEGER NOT NULL DEFAULT 24"),
            ("backup_keep_count", "INTEGER NOT NULL DEFAULT 3"),
            ("backup_nas_mode", "TEXT NOT NULL DEFAULT 'default'"),
            ("last_backup_at", "TEXT NOT NULL DEFAULT ''"),
            ("idle_stop_minutes", "INTEGER NOT NULL DEFAULT 0"),
            ("restart_interval_hours", "INTEGER NOT NULL DEFAULT 0"),
            ("last_restart_at", "TEXT NOT NULL DEFAULT ''"),
            ("action_token", "TEXT NOT NULL DEFAULT ''"),
            ("pack_source", "TEXT NOT NULL DEFAULT ''"),
            ("pack_id", "TEXT NOT NULL DEFAULT ''"),
            ("pack_version_id", "TEXT NOT NULL DEFAULT ''"),
            ("pack_version_name", "TEXT NOT NULL DEFAULT ''"),
            ("game_id", "TEXT NOT NULL DEFAULT ''"),
            ("extra_ports_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("game_config_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("cpu_quota_pct", "INTEGER NOT NULL DEFAULT 0"),
            ("mem_limit_mb", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in srv_cols:
                conn.execute(f"ALTER TABLE servers ADD COLUMN {col} {col_def}")

        # Backfill empty action_token values for existing servers
        missing_tokens = conn.execute(
            "SELECT id FROM servers WHERE action_token = ''"
        ).fetchall()
        for row in missing_tokens:
            conn.execute(
                "UPDATE servers SET action_token = ? WHERE id = ?",
                (secrets.token_urlsafe(20), row["id"]),
            )

        for secret_key, token_val in (
            ("session_secret", secrets.token_hex(32)),
            ("metrics_token", secrets.token_urlsafe(20)),
        ):
            cur = conn.execute("SELECT value FROM settings WHERE key = ?", (secret_key,))
            if cur.fetchone() is None:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)",
                    (secret_key, token_val),
                )

        defaults = {
            "panel_name": version.APP_NAME,
            "panel_version": version.VERSION,
            "public_address": "",
            "panel_port": "8081",
            "curseforge_api_key": "",
            "log_retention_days": "60",
            "default_backup_interval_hours": "24",
            "default_backup_keep_count": "3",
            "global_backup_enabled": "0",
            "global_backup_interval_hours": "24",
            "global_backup_keep_count": "3",
            "global_backup_only_online": "0",
            "global_last_backup_at": "",
            "default_theme": "dark",
            "theme_updated_at": "",
            "default_browse_view": "grid",
            "ai_provider": "builtin",
            "ai_api_key": "",
            "ai_model": "",
            "ai_base_url": "",
            "console_shortcuts": '[{"label":"list","cmd":"list"},{"label":"save-all","cmd":"save-all"},{"label":"tps","cmd":"tps"},{"label":"day","cmd":"time set day"},{"label":"clear weather","cmd":"weather clear"}]',
            "palworld_shortcuts": '[{"label":"info","cmd":"info"},{"label":"players","cmd":"players"},{"label":"metrics","cmd":"metrics"},{"label":"save","cmd":"save"},{"label":"settings","cmd":"settings"},{"label":"broadcast","cmd":"broadcast "},{"label":"shutdown 60","cmd":"shutdown 60 Server restarting soon!"}]',
            "tunnel_auto_restore": "1",
            "tunnel_playit_autostart": "0",
            "tunnel_bore_ports": "[]",
            "cloud_backup_provider": "none",
            "cloud_backup_auto_sync": "0",
            "cloud_keep_count": "0",
            "cloud_local_path": "",
            "cloud_sftp_host": "",
            "cloud_sftp_port": "22",
            "cloud_sftp_user": "",
            "cloud_sftp_pass": "",
            "cloud_sftp_key_path": "",
            "cloud_sftp_remote_dir": "sanourah-backups",
            "cloud_s3_endpoint": "",
            "cloud_s3_bucket": "",
            "cloud_s3_region": "auto",
            "cloud_s3_prefix": "sanourah-backups",
            "cloud_s3_access_key": "",
            "cloud_s3_secret_key": "",
            "cloud_webdav_url": "",
            "cloud_webdav_user": "",
            "cloud_webdav_pass": "",
            "cloud_rclone_remote": "",
            "about_owner_name": "Meow",
            "about_email": "YuumiFF15@proton.me",
            "about_contact": "Discord: @sanourah",
            "about_bio": "",
        }
        for key, val in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, val),
            )
        # Safe brand migration for existing databases
        conn.execute(
            "UPDATE settings SET value = ? WHERE key = 'panel_name' AND value = 'Crafty Neko'",
            (version.APP_NAME,),
        )
        conn.commit()
    _tighten_secret_perms()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    """Thread-safe SQLite connection context manager with connection reuse."""
    with _DB_LOCK:
        target_path = str(DB_PATH)
        conn = _CONN_CACHE.get("conn")
        if conn is None or _CONN_CACHE.get("path") != target_path:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            conn = sqlite3.connect(DB_PATH, timeout=15.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=15000;")
            _CONN_CACHE["path"] = target_path
            _CONN_CACHE["conn"] = conn
        yield conn


def get_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()


def user_count() -> int:
    with get_conn() as conn:
        row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
        return int(row["c"]) if row else 0


def _hash_password(password: str, salt_hex: str) -> str:
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt_hex),
        200_000,
    )
    return dk.hex()


def _resolve_username_conn(conn: sqlite3.Connection, username: str) -> str | None:
    clean = (username or "").strip()
    if not clean:
        return None
    row = conn.execute(
        "SELECT username FROM users WHERE LOWER(username) = LOWER(?) "
        "ORDER BY (username = ?) DESC, id ASC LIMIT 1",
        (clean, clean),
    ).fetchone()
    return row["username"] if row else None


def create_user(username: str, password: str, role: str = "admin") -> dict[str, Any]:
    username = username.strip()
    if not username or len(username) < 2 or len(username) > 32:
        raise ValueError("Username must be 2 to 32 characters.")
    if any(ch in username for ch in ("|", "/", "\\", "\n", "\r", "'", '"', "<", ">")):
        raise ValueError("Username contains invalid characters.")
    if len(password) < 6 or len(password) > 256:
        raise ValueError("Password must be 6 to 256 characters.")
    role = role.strip().lower()
    if role not in ("admin", "user"):
        raise ValueError("Role must be 'admin' or 'user'.")
    salt = secrets.token_hex(16)
    pw_hash = _hash_password(password, salt)
    created = utc_now_iso()
    with get_conn() as conn:
        if _resolve_username_conn(conn, username) is not None:
            raise ValueError(f"Username '{username}' already exists.")
        try:
            conn.execute(
                "INSERT INTO users (username, password_hash, salt, role, token_version, created_at) "
                "VALUES (?, ?, ?, ?, 1, ?)",
                (username, pw_hash, salt, role, created),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Username '{username}' already exists.") from exc
    return {"username": username, "role": role, "created_at": created}


def verify_user(username: str, password: str) -> bool:
    username = username.strip()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT password_hash, salt FROM users WHERE LOWER(username) = LOWER(?) "
            "ORDER BY (username = ?) DESC, id ASC LIMIT 1",
            (username, username),
        ).fetchone()
    if row is None:
        _hash_password(password, "00" * 16)
        return False
    expected = _hash_password(password, row["salt"])
    return hmac.compare_digest(expected, row["password_hash"])


def get_user(username: str) -> dict[str, Any] | None:
    clean = username.strip()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, username, role, token_version, totp_secret, totp_enabled, created_at "
            "FROM users WHERE LOWER(username) = LOWER(?) "
            "ORDER BY (username = ?) DESC, id ASC LIMIT 1",
            (clean, clean),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["totp_enabled"] = bool(d.get("totp_enabled"))
        return d


def create_initial_admin(username: str, password: str) -> dict[str, Any]:
    """Atomically create the initial administrator account only if zero users exist."""
    username = (username or "").strip()
    if not username or len(username) < 2 or len(username) > 32:
        raise ValueError("Username must be 2 to 32 characters.")
    if any(ch in username for ch in ("|", "/", "\\", "\n", "\r", "'", '"', "<", ">")):
        raise ValueError("Username contains invalid characters.")
    if len(password or "") < 6 or len(password or "") > 256:
        raise ValueError("Password must be 6 to 256 characters.")
    salt = secrets.token_hex(16)
    pw_hash = _hash_password(password, salt)
    created = utc_now_iso()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
        if row and int(row["c"]) > 0:
            conn.rollback()
            raise PermissionError("Initial setup has already been completed.")
        conn.execute(
            "INSERT INTO users (username, password_hash, salt, role, token_version, created_at) "
            "VALUES (?, ?, ?, 'admin', 1, ?)",
            (username, pw_hash, salt, created),
        )
        conn.commit()
    return {"username": username, "role": "admin", "created_at": created}


def set_user_totp(username: str, secret: str, enabled: bool) -> None:
    with get_conn() as conn:
        canon = _resolve_username_conn(conn, username)
        if not canon:
            raise FileNotFoundError(f"User '{username}' not found.")
        if enabled:
            conn.execute(
                "UPDATE users SET totp_secret = ?, totp_enabled = 1, token_version = token_version + 1 "
                "WHERE username = ?",
                (secret.strip(), canon),
            )
        else:
            conn.execute(
                "UPDATE users SET totp_secret = ?, totp_enabled = 0, totp_last_step = -1, "
                "token_version = token_version + 1 WHERE username = ?",
                (secret.strip(), canon),
            )
        conn.commit()


def try_consume_totp_step(username: str, step_val: int) -> bool:
    """Atomically record `step_val` if strictly newer than `totp_last_step` to block TOTP replay."""
    with get_conn() as conn:
        canon = _resolve_username_conn(conn, username)
        if not canon:
            return False
        cur = conn.execute(
            "UPDATE users SET totp_last_step = ? WHERE username = ? AND totp_last_step < ?",
            (int(step_val), canon, int(step_val)),
        )
        conn.commit()
        return cur.rowcount > 0


def set_user_pending_totp_secret(username: str, secret: str) -> None:
    with get_conn() as conn:
        canon = _resolve_username_conn(conn, username)
        if not canon:
            raise FileNotFoundError(f"User '{username}' not found.")
        conn.execute(
            "UPDATE users SET totp_secret = ? WHERE username = ?",
            (secret.strip(), canon),
        )
        conn.commit()


def list_users() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, username, role, totp_enabled, created_at FROM users ORDER BY id ASC"
        ).fetchall()
        users = [dict(r) for r in rows]
        for u in users:
            u["totp_enabled"] = bool(u.get("totp_enabled"))
            perms = conn.execute(
                "SELECT server_id, can_start_stop, can_console, can_files, can_mods, can_backups "
                "FROM server_permissions WHERE username = ?",
                (u["username"],),
            ).fetchall()
            u["permissions"] = {
                p["server_id"]: {
                    "can_start_stop": bool(p["can_start_stop"]),
                    "can_console": bool(p["can_console"]),
                    "can_files": bool(p["can_files"]),
                    "can_mods": bool(p["can_mods"]),
                    "can_backups": bool(p["can_backups"]),
                }
                for p in perms
            }
            role_rows = conn.execute(
                "SELECT r.id, r.name FROM user_roles ur JOIN roles r ON r.id = ur.role_id "
                "WHERE ur.username = ? ORDER BY r.name ASC",
                (u["username"],),
            ).fetchall()
            u["custom_roles"] = [{"id": r["id"], "name": r["name"]} for r in role_rows]
        return users


def list_roles() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, name, description, created_at FROM roles ORDER BY id ASC"
        ).fetchall()
        roles = [dict(r) for r in rows]
        for role in roles:
            perms = conn.execute(
                "SELECT server_id, can_start_stop, can_console, can_files, can_mods, can_backups "
                "FROM role_permissions WHERE role_id = ?",
                (role["id"],),
            ).fetchall()
            role["permissions"] = {
                p["server_id"]: {
                    "can_start_stop": bool(p["can_start_stop"]),
                    "can_console": bool(p["can_console"]),
                    "can_files": bool(p["can_files"]),
                    "can_mods": bool(p["can_mods"]),
                    "can_backups": bool(p["can_backups"]),
                }
                for p in perms
            }
        return roles


def create_role(name: str, description: str = "") -> dict[str, Any]:
    clean = name.strip()
    if not clean or len(clean) > 40:
        raise ValueError("Role name must be 1 to 40 characters.")
    created = utc_now_iso()
    with get_conn() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO roles (name, description, created_at) VALUES (?, ?, ?)",
                (clean, description.strip()[:160], created),
            )
            conn.commit()
            rid = cur.lastrowid
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Role '{clean}' already exists.") from exc
    return {
        "id": rid,
        "name": clean,
        "description": description.strip()[:160],
        "created_at": created,
        "permissions": {},
    }


def update_role_meta(role_id: int, name: str | None = None, description: str | None = None) -> None:
    with get_conn() as conn:
        row = conn.execute("SELECT name, description FROM roles WHERE id = ?", (role_id,)).fetchone()
        if not row:
            raise FileNotFoundError("Role not found.")
        new_name = row["name"] if name is None else name.strip()
        new_desc = row["description"] if description is None else description.strip()[:160]
        if not new_name or len(new_name) > 40:
            raise ValueError("Role name must be 1 to 40 characters.")
        try:
            conn.execute(
                "UPDATE roles SET name = ?, description = ? WHERE id = ?",
                (new_name, new_desc, role_id),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"Role '{new_name}' already exists.") from exc


def set_role_permissions(role_id: int, permissions: dict[str, dict[str, Any]]) -> None:
    with get_conn() as conn:
        exists = conn.execute("SELECT 1 FROM roles WHERE id = ?", (role_id,)).fetchone()
        if not exists:
            raise FileNotFoundError("Role not found.")
        valid_sids = {r["id"] for r in conn.execute("SELECT id FROM servers").fetchall()}
        conn.execute("DELETE FROM role_permissions WHERE role_id = ?", (role_id,))
        for sid, p in permissions.items():
            if sid not in valid_sids or not isinstance(p, dict):
                continue
            vals = (
                1 if p.get("can_start_stop") else 0,
                1 if p.get("can_console") else 0,
                1 if p.get("can_files") else 0,
                1 if p.get("can_mods") else 0,
                1 if p.get("can_backups") else 0,
            )
            if any(vals):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO role_permissions
                        (role_id, server_id, can_start_stop, can_console, can_files, can_mods, can_backups)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (role_id, sid, *vals),
                )
        conn.commit()


def delete_role(role_id: int) -> None:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM roles WHERE id = ?", (role_id,))
        if cur.rowcount == 0:
            raise FileNotFoundError("Role not found.")
        conn.commit()


def set_user_roles(username: str, role_ids: list[int]) -> None:
    user = get_user(username)
    if not user:
        raise FileNotFoundError(f"User '{username}' not found.")
    canon = user["username"]
    with get_conn() as conn:
        valid_rids = {int(r["id"]) for r in conn.execute("SELECT id FROM roles").fetchall()}
        conn.execute("DELETE FROM user_roles WHERE username = ?", (canon,))
        for rid in role_ids:
            rid_int = int(rid)
            if rid_int not in valid_rids:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO user_roles (username, role_id) VALUES (?, ?)",
                (canon, rid_int),
            )
        conn.commit()


def update_user_password(username: str, new_password: str) -> None:
    if len(new_password) < 6 or len(new_password) > 256:
        raise ValueError("Password must be 6 to 256 characters.")
    salt = secrets.token_hex(16)
    pw_hash = _hash_password(new_password, salt)
    with get_conn() as conn:
        canon = _resolve_username_conn(conn, username)
        if not canon:
            raise FileNotFoundError(f"User '{username}' not found.")
        conn.execute(
            "UPDATE users SET password_hash = ?, salt = ?, token_version = token_version + 1 WHERE username = ?",
            (pw_hash, salt, canon),
        )
        conn.commit()


def change_own_password(username: str, current_password: str, new_password: str) -> None:
    if not verify_user(username, current_password):
        raise PermissionError("Current password is incorrect.")
    if current_password == new_password:
        raise ValueError("New password must be different from your current password.")
    update_user_password(username, new_password)


def update_user_role(username: str, role: str) -> None:
    role = role.strip().lower()
    if role not in ("admin", "user"):
        raise ValueError("Role must be 'admin' or 'user'.")
    with get_conn() as conn:
        canon = _resolve_username_conn(conn, username)
        if not canon:
            raise FileNotFoundError(f"User '{username}' not found.")
        if role == "user":
            admins = conn.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin'").fetchone()["c"]
            target = conn.execute("SELECT role FROM users WHERE username = ?", (canon,)).fetchone()
            if target and target["role"] == "admin" and admins <= 1:
                raise ValueError("Cannot demote the last admin user.")
        conn.execute(
            "UPDATE users SET role = ?, token_version = token_version + 1 WHERE username = ?",
            (role, canon),
        )
        conn.commit()


def delete_user(username: str) -> None:
    with get_conn() as conn:
        canon = _resolve_username_conn(conn, username)
        if not canon:
            raise FileNotFoundError(f"User '{username}' not found.")
        target = conn.execute("SELECT role FROM users WHERE username = ?", (canon,)).fetchone()
        if not target:
            raise FileNotFoundError(f"User '{username}' not found.")
        if target["role"] == "admin":
            admins = conn.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin'").fetchone()["c"]
            if admins <= 1:
                raise ValueError("Cannot delete the last admin account.")
        conn.execute("DELETE FROM users WHERE username = ?", (canon,))
        conn.commit()


def set_user_server_permissions(
    username: str, permissions: dict[str, dict[str, Any]]
) -> None:
    user = get_user(username)
    if not user:
        raise FileNotFoundError(f"User '{username}' not found.")
    canon = user["username"]
    with get_conn() as conn:
        valid_sids = {r["id"] for r in conn.execute("SELECT id FROM servers").fetchall()}
        conn.execute("DELETE FROM server_permissions WHERE username = ?", (canon,))
        for sid, p in permissions.items():
            if sid not in valid_sids or not isinstance(p, dict):
                continue
            can_start = 1 if p.get("can_start_stop") else 0
            can_console = 1 if p.get("can_console") else 0
            can_files = 1 if p.get("can_files") else 0
            can_mods = 1 if p.get("can_mods") else 0
            can_backups = 1 if p.get("can_backups") else 0
            if any((can_start, can_console, can_files, can_mods, can_backups)):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO server_permissions
                        (username, server_id, can_start_stop, can_console, can_files, can_mods, can_backups)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (canon, sid, can_start, can_console, can_files, can_mods, can_backups),
                )
        conn.commit()


def get_effective_permissions(user: dict[str, Any], server_id: str) -> dict[str, bool] | None:
    if user.get("role") == "admin":
        return {
            "can_start_stop": True,
            "can_console": True,
            "can_files": True,
            "can_mods": True,
            "can_backups": True,
            "is_admin": True,
        }
    with get_conn() as conn:
        direct = conn.execute(
            "SELECT can_start_stop, can_console, can_files, can_mods, can_backups "
            "FROM server_permissions WHERE username = ? AND server_id = ?",
            (user["username"], server_id),
        ).fetchone()
        role_rows = conn.execute(
            "SELECT rp.can_start_stop, rp.can_console, rp.can_files, rp.can_mods, rp.can_backups "
            "FROM user_roles ur "
            "JOIN role_permissions rp ON rp.role_id = ur.role_id "
            "WHERE ur.username = ? AND rp.server_id = ?",
            (user["username"], server_id),
        ).fetchall()

    rows = ([direct] if direct else []) + list(role_rows)
    if not rows:
        return None
    return {
        "can_start_stop": any(bool(r["can_start_stop"]) for r in rows),
        "can_console": any(bool(r["can_console"]) for r in rows),
        "can_files": any(bool(r["can_files"]) for r in rows),
        "can_mods": any(bool(r["can_mods"]) for r in rows),
        "can_backups": any(bool(r["can_backups"]) for r in rows),
        "is_admin": False,
    }


def create_session_token(username: str, ttl_seconds: int = 7 * 86400) -> str:
    user = get_user(username)
    canon = user["username"] if user else username.strip()
    ver = int(user.get("token_version", 1)) if user else 1
    exp = int(time.time()) + ttl_seconds
    jti = secrets.token_hex(8)
    payload = f"{canon}|{exp}|{ver}|{jti}"
    secret = get_setting("session_secret").encode("utf-8")
    sig = hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}|{sig}"


def revoke_session_token(token: str) -> None:
    """Persistently revoke a stateless session token until its natural expiration."""
    if not token:
        return
    now = int(time.time())
    exp = now + 7 * 86400
    parts = token.split("|")
    if len(parts) >= 3:
        try:
            exp = min(now + 7 * 86400, max(now + 60, int(parts[1])))
        except ValueError:
            pass
    tok_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with get_conn() as conn:
        conn.execute("DELETE FROM revoked_sessions WHERE expires_at < ?", (now,))
        conn.execute(
            "INSERT OR REPLACE INTO revoked_sessions (token_sha256, expires_at) VALUES (?, ?)",
            (tok_hash, exp),
        )
        conn.commit()


def verify_session_token(token: str) -> dict[str, Any] | None:
    if not token:
        return None
    parts = token.split("|")
    if len(parts) == 5:
        username, exp_str, ver_str, jti, sig = parts
        try:
            exp = int(exp_str)
            ver = int(ver_str)
        except ValueError:
            return None
        payload = f"{username}|{exp_str}|{ver_str}|{jti}"
    elif len(parts) == 4:
        username, exp_str, ver_str, sig = parts
        try:
            exp = int(exp_str)
            ver = int(ver_str)
        except ValueError:
            return None
        payload = f"{username}|{exp_str}|{ver_str}"
    elif len(parts) == 3:
        username, exp_str, sig = parts
        try:
            exp = int(exp_str)
        except ValueError:
            return None
        ver = 1
        payload = f"{username}|{exp_str}"
    else:
        return None

    now = int(time.time())
    if exp < now:
        return None
    secret = get_setting("session_secret").encode("utf-8")
    expected_sig = hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    tok_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with get_conn() as conn:
        rev = conn.execute(
            "SELECT 1 FROM revoked_sessions WHERE token_sha256 = ? AND expires_at >= ?",
            (tok_hash, now),
        ).fetchone()
        if rev is not None:
            return None
    user = get_user(username)
    if not user or int(user.get("token_version", 1)) != ver:
        return None
    return user


# ---- Servers ----

def list_servers() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM servers ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_next_available_port(start: int = 25565) -> int:
    panel_port = int(get_setting("panel_port", "8081") or 8081)
    used = {int(s["port"]) for s in list_servers()}
    used.add(panel_port)
    port = max(1024, int(start))
    while port in used and port < 65535:
        port += 1
    return port


def get_server(server_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        return dict(row) if row else None


def insert_server(server: dict[str, Any]) -> None:
    def_interval = max(1, int(get_setting("default_backup_interval_hours", "24") or 24))
    def_keep = max(1, int(get_setting("default_backup_keep_count", "3") or 3))
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO servers
                (id, name, software, mc_version, port, memory_mb, java_major,
                 install_state, install_error, created_at,
                 loader_version, launch_mode, launch_target, jvm_args, auto_restart, auto_start,
                 backup_interval_hours, backup_keep_count, backup_nas_mode, action_token,
                 pack_source, pack_id, pack_version_id, pack_version_name,
                 game_id, extra_ports_json, game_config_json, cpu_quota_pct, mem_limit_mb)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                server["id"],
                server["name"],
                server["software"],
                server["mc_version"],
                server["port"],
                server["memory_mb"],
                server["java_major"],
                server["install_state"],
                server.get("install_error"),
                server["created_at"],
                server.get("loader_version", ""),
                server.get("launch_mode", "jar"),
                server.get("launch_target", "server.jar"),
                server.get("jvm_args", ""),
                1 if server.get("auto_restart") else 0,
                1 if server.get("auto_start") else 0,
                int(server.get("backup_interval_hours") or def_interval),
                int(server.get("backup_keep_count") or def_keep),
                str(server.get("backup_nas_mode") or "default"),
                server.get("action_token") or secrets.token_urlsafe(20),
                server.get("pack_source", ""),
                server.get("pack_id", ""),
                server.get("pack_version_id", ""),
                server.get("pack_version_name", ""),
                server.get("game_id", ""),
                server.get("extra_ports_json", "{}"),
                server.get("game_config_json", "{}"),
                int(server.get("cpu_quota_pct") or 0),
                int(server.get("mem_limit_mb") or 0),
            ),
        )
        conn.commit()


def update_server_install(server_id: str, state: str, error: str | None = None) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE servers SET install_state = ?, install_error = ? WHERE id = ?",
            (state, error, server_id),
        )
        conn.commit()


def update_server_fields(server_id: str, **fields: Any) -> None:
    if not fields:
        return
    assignments = []
    values = []
    for k, v in fields.items():
        if k not in _ALLOWED_SERVER_FIELDS:
            raise ValueError(f"Field '{k}' cannot be updated.")
        assignments.append(f"{k} = ?")
        values.append(v)
    values.append(server_id)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE servers SET {', '.join(assignments)} WHERE id = ?",
            tuple(values),
        )
        conn.commit()


def delete_server_record(server_id: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM webhooks WHERE server_id = ?", (server_id,))
        conn.execute("DELETE FROM servers WHERE id = ?", (server_id,))
        conn.commit()


# ---- Server Templates ----

def list_templates() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM server_templates ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_template(template_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM server_templates WHERE id = ?", (int(template_id),)).fetchone()
        return dict(row) if row else None


def create_template(name: str, game_id: str, software: str, description: str, config_json: str) -> dict[str, Any]:
    clean = (name or "").strip()
    if not clean or len(clean) > 64:
        raise ValueError("Template name must be 1 to 64 characters.")
    created = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO server_templates (name, game_id, software, description, config_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (clean, game_id, software, (description or "").strip()[:240], config_json, created),
        )
        conn.commit()
        tid = int(cur.lastrowid)
    return get_template(tid) or {"id": tid, "name": clean, "game_id": game_id, "software": software}


def delete_template(template_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM server_templates WHERE id = ?", (int(template_id),))
        conn.commit()
        return cur.rowcount > 0


def verify_server_action_token(server_id: str, token: str) -> dict[str, Any] | None:
    if not token:
        return None
    srv = get_server(server_id)
    if not srv:
        return None
    expected = srv.get("action_token") or ""
    if not expected or not hmac.compare_digest(expected, token.strip()):
        return None
    return srv


# ---- Custom Scheduled Tasks (Crafty / Apex / Pterodactyl Style) ----

def _row_to_schedule(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["enabled"] = bool(d.get("enabled"))
    return d


def list_schedules(server_id: str | None = None) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if server_id:
            rows = conn.execute(
                "SELECT * FROM server_schedules WHERE server_id = ? ORDER BY id ASC",
                (server_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM server_schedules ORDER BY id ASC").fetchall()
        return [_row_to_schedule(r) for r in rows]


def get_schedule(schedule_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM server_schedules WHERE id = ?", (int(schedule_id),)).fetchone()
        return _row_to_schedule(row) if row else None


def _parse_hhmm(raw: str) -> str:
    parts = (raw or "").strip().split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise ValueError("Daily run time must be HH:MM (24-hour format, e.g. 04:00).")
    hh, mm = int(parts[0]), int(parts[1])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError("Daily run time must be HH:MM (24-hour format, e.g. 04:00).")
    return f"{hh:02d}:{mm:02d}"


def create_schedule(
    server_id: str,
    name: str,
    action: str,
    payload: str = "",
    schedule_type: str = "interval",
    interval_minutes: int = 60,
    run_time: str = "04:00",
    enabled: bool = True,
) -> dict[str, Any]:
    clean_name = name.strip()[:60]
    if not clean_name:
        raise ValueError("Task name is required.")
    act = action.strip().lower()
    if act not in ALLOWED_SCHEDULE_ACTIONS:
        raise ValueError(f"Unsupported task action. Allowed: {', '.join(ALLOWED_SCHEDULE_ACTIONS)}")
    clean_payload = (payload or "").strip()[:250]
    if any(c in clean_payload for c in ("\r", "\n", "\x00")):
        raise ValueError("Command payload cannot contain newline or control characters.")
    if act == "command" and not clean_payload:
        raise ValueError("Command tasks require a console command.")
    stype = schedule_type.strip().lower()
    if stype not in ("interval", "daily"):
        raise ValueError("Schedule type must be 'interval' or 'daily'.")
    imin = max(1, min(int(interval_minutes or 60), 10080))
    rtime = run_time.strip() or "04:00"
    if stype == "daily":
        rtime = _parse_hhmm(rtime)

    created = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO server_schedules
                (server_id, name, action, payload, schedule_type, interval_minutes, run_time, enabled, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (server_id, clean_name, act, clean_payload, stype, imin, rtime, 1 if enabled else 0, created),
        )
        conn.commit()
        sid = cur.lastrowid
    return get_schedule(int(sid))  # type: ignore[return-value]


def update_schedule(schedule_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    existing = get_schedule(schedule_id)
    if not existing:
        raise FileNotFoundError("Scheduled task not found.")
    updates: dict[str, Any] = {}
    if "name" in fields:
        n = str(fields["name"]).strip()[:60]
        if not n:
            raise ValueError("Task name cannot be empty.")
        updates["name"] = n
    if "action" in fields:
        act = str(fields["action"]).strip().lower()
        if act not in ALLOWED_SCHEDULE_ACTIONS:
            raise ValueError("Invalid task action.")
        updates["action"] = act
    if "payload" in fields:
        p_clean = str(fields["payload"]).strip()[:250]
        if any(c in p_clean for c in ("\r", "\n", "\x00")):
            raise ValueError("Command payload cannot contain newline or control characters.")
        updates["payload"] = p_clean
    eff_act = updates.get("action", existing["action"])
    eff_payload = updates.get("payload", existing["payload"])
    if eff_act == "command" and not str(eff_payload or "").strip():
        raise ValueError("Command tasks require a console command.")
    if "schedule_type" in fields:
        st = str(fields["schedule_type"]).strip().lower()
        if st not in ("interval", "daily"):
            raise ValueError("Schedule type must be 'interval' or 'daily'.")
        updates["schedule_type"] = st
    if "interval_minutes" in fields:
        updates["interval_minutes"] = max(1, min(int(fields["interval_minutes"]), 10080))
    if "run_time" in fields:
        updates["run_time"] = _parse_hhmm(str(fields["run_time"]))
    if "enabled" in fields:
        updates["enabled"] = 1 if fields["enabled"] else 0
    if "last_run_at" in fields:
        updates["last_run_at"] = str(fields["last_run_at"])
    if "last_status" in fields:
        updates["last_status"] = str(fields["last_status"])[:160]

    if updates:
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [int(schedule_id)]
        with get_conn() as conn:
            conn.execute(f"UPDATE server_schedules SET {cols} WHERE id = ?", tuple(vals))
            conn.commit()
    return get_schedule(schedule_id)  # type: ignore[return-value]


def delete_schedule(schedule_id: int) -> None:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM server_schedules WHERE id = ?", (int(schedule_id),))
        if cur.rowcount == 0:
            raise FileNotFoundError("Scheduled task not found.")
        conn.commit()


# ---- Outgoing Webhooks (Discord / Slack / Custom Alerts) ----

def _row_to_webhook(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["enabled"] = bool(d.get("enabled"))
    try:
        d["events"] = json.loads(d.get("events") or "[]")
    except Exception:
        d["events"] = []
    return d


def list_webhooks(server_id: str | None = None) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if server_id is not None:
            rows = conn.execute(
                "SELECT * FROM webhooks WHERE server_id = '' OR server_id = ? ORDER BY id ASC",
                (server_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM webhooks ORDER BY id ASC").fetchall()
        return [_row_to_webhook(r) for r in rows]


def get_webhook(webhook_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM webhooks WHERE id = ?", (int(webhook_id),)).fetchone()
        return _row_to_webhook(row) if row else None


def create_webhook(
    name: str,
    url: str,
    webhook_type: str = "discord",
    events: list[str] | None = None,
    server_id: str = "",
    enabled: bool = True,
) -> dict[str, Any]:
    clean_name = name.strip()[:50]
    if not clean_name:
        raise ValueError("Webhook name is required.")
    clean_url = runtime_mgr.validate_http_url(url.strip(), allow_private=False, resolve_dns=False)
    wtype = webhook_type.strip().lower()
    if wtype not in ALLOWED_WEBHOOK_TYPES:
        raise ValueError(f"Webhook type must be one of: {', '.join(ALLOWED_WEBHOOK_TYPES)}")
    clean_events = [e for e in (events or ["start", "stop", "crash", "backup"]) if e in ALLOWED_WEBHOOK_EVENTS]
    if not clean_events:
        clean_events = ["start", "stop", "crash"]
    created = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO webhooks (server_id, name, url, webhook_type, events, enabled, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (server_id.strip(), clean_name, clean_url, wtype, json.dumps(clean_events), 1 if enabled else 0, created),
        )
        conn.commit()
        wid = cur.lastrowid
    return get_webhook(int(wid))  # type: ignore[return-value]


def update_webhook(webhook_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    if not get_webhook(webhook_id):
        raise FileNotFoundError("Webhook not found.")
    updates: dict[str, Any] = {}
    if "name" in fields:
        n = str(fields["name"]).strip()[:50]
        if not n:
            raise ValueError("Webhook name cannot be empty.")
        updates["name"] = n
    if "url" in fields:
        updates["url"] = runtime_mgr.validate_http_url(
            str(fields["url"]).strip(), allow_private=False, resolve_dns=False
        )
    if "webhook_type" in fields:
        wt = str(fields["webhook_type"]).strip().lower()
        if wt not in ALLOWED_WEBHOOK_TYPES:
            raise ValueError("Invalid webhook_type.")
        updates["webhook_type"] = wt
    if "server_id" in fields:
        updates["server_id"] = str(fields["server_id"]).strip()
    if "events" in fields and isinstance(fields["events"], list):
        ev = [e for e in fields["events"] if e in ALLOWED_WEBHOOK_EVENTS]
        updates["events"] = json.dumps(ev or ["start", "stop", "crash"])
    if "enabled" in fields:
        updates["enabled"] = 1 if fields["enabled"] else 0

    if updates:
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [int(webhook_id)]
        with get_conn() as conn:
            conn.execute(f"UPDATE webhooks SET {cols} WHERE id = ?", tuple(vals))
            conn.commit()
    return get_webhook(webhook_id)  # type: ignore[return-value]


def delete_webhook(webhook_id: int) -> None:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM webhooks WHERE id = ?", (int(webhook_id),))
        if cur.rowcount == 0:
            raise FileNotFoundError("Webhook not found.")
        conn.commit()


# ---- Audit Logs ----

def add_audit_log(actor: str, category: str, message: str) -> None:
    try:
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO audit_logs (ts, actor, category, message) VALUES (?, ?, ?, ?)",
                (utc_now_iso(), (actor or "system")[:40], category[:24], message[:500]),
            )
            conn.commit()
    except Exception:
        pass


def list_audit_logs(
    limit: int = 250, category: str = "", search: str = ""
) -> list[dict[str, Any]]:
    lim = max(1, min(int(limit), 1000))
    cat = category.strip()
    q = search.strip()
    where: list[str] = []
    params: list[Any] = []
    if cat:
        where.append("category = ?")
        params.append(cat)
    if q:
        like = f"%{q}%"
        where.append("(actor LIKE ? OR category LIKE ? OR message LIKE ?)")
        params.extend([like, like, like])
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    params.append(lim)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT id, ts, actor, category, message FROM audit_logs "
            f"{clause} ORDER BY id DESC LIMIT ?",
            tuple(params),
        ).fetchall()
        return [dict(r) for r in rows]


def prune_audit_logs(days: int = 60, clear_all: bool = False) -> int:
    with get_conn() as conn:
        if clear_all:
            cur = conn.execute("DELETE FROM audit_logs")
        else:
            cutoff = time.strftime(
                "%Y-%m-%dT%H:%M:%SZ",
                time.gmtime(time.time() - max(1, int(days)) * 86400),
            )
            cur = conn.execute("DELETE FROM audit_logs WHERE ts < ?", (cutoff,))
        conn.commit()
        return cur.rowcount
