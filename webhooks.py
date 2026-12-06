"""Outgoing Discord, Slack & custom HTTP webhook alerts for Sanourah."""

from __future__ import annotations

import concurrent.futures
import json
import threading
import urllib.error
import urllib.request
from typing import Any

import db
import runtime_mgr
import version

_WEBHOOK_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="sanourah-webhook")
_PENDING_LOCK = threading.Lock()
_PENDING_WEBHOOKS = 0
_MAX_PENDING_WEBHOOKS = 64


def _slack_escape(val: Any) -> str:
    return str(val or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

_EVENT_META: dict[str, tuple[str, int, str]] = {
    "start": ("Server Online", 0x10B981, "🟢"),
    "stop": ("Server Stopped", 0x94A3B8, "⚪"),
    "crash": ("Server Crashed", 0xEF4444, "🔴"),
    "player_join": ("Player Joined", 0x38BDF8, "🎮"),
    "player_leave": ("Player Left", 0x64748B, "👋"),
    "backup": ("Backup Completed", 0xA855F7, "💾"),
    "test": ("Webhook Test", 0x10B981, "✅"),
}


def build_webhook_payload(
    webhook_type: str,
    event: str,
    server_name: str,
    server_id: str,
    details: str,
    extra_fields: dict[str, str] | None = None,
) -> dict[str, Any]:
    title_lbl, color_hex, emoji = _EVENT_META.get(event, (event.title(), 0x10B981, "🔔"))
    ts = db.utc_now_iso()
    wt = (webhook_type or "discord").strip().lower()

    if wt == "discord":
        safe_srv = str(server_name or "server").replace("`", "'")
        fields = [
            {"name": "Server", "value": f"`{safe_srv}`", "inline": True},
            {"name": "Event", "value": title_lbl, "inline": True},
        ]
        for k, v in (extra_fields or {}).items():
            if v:
                fields.append({"name": str(k)[:256], "value": str(v)[:1000], "inline": True})
        return {
            "username": version.APP_NAME,
            "allowed_mentions": {"parse": []},
            "embeds": [
                {
                    "title": f"{emoji} {server_name} — {title_lbl}"[:256],
                    "description": details[:1800],
                    "color": color_hex,
                    "fields": fields[:25],
                    "footer": {"text": f"{version.APP_NAME} • {server_id or 'global'}"[:2048]},
                    "timestamp": ts,
                }
            ],
        }

    if wt == "slack":
        lines = [f"*{emoji} {_slack_escape(server_name)} — {_slack_escape(title_lbl)}*", _slack_escape(details[:1800])]
        for k, v in (extra_fields or {}).items():
            if v:
                lines.append(f"• *{_slack_escape(k)}:* {_slack_escape(v)[:1000]}")
        return {"text": "\n".join(lines)}

    # Custom JSON webhook
    return {
        "source": "sanourah",
        "event": event,
        "server_id": server_id,
        "server_name": server_name,
        "title": title_lbl,
        "details": details,
        "fields": extra_fields or {},
        "timestamp": ts,
    }


def send_webhook_sync(
    url: str,
    webhook_type: str,
    event: str,
    server_name: str,
    server_id: str,
    details: str,
    extra_fields: dict[str, str] | None = None,
) -> int:
    clean_url = runtime_mgr.validate_http_url(url, allow_private=False)
    payload = build_webhook_payload(webhook_type, event, server_name, server_id, details, extra_fields)
    req = urllib.request.Request(
        clean_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": f"Sanourah-Webhook/{version.VERSION}",
        },
        method="POST",
    )
    try:
        with runtime_mgr.safe_urlopen(req, timeout=10, allow_private=False) as resp:
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        body = exc.read(200).decode("utf-8", errors="ignore")
        raise RuntimeError(f"Webhook endpoint returned HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Webhook delivery error: {exc.reason}") from exc


def dispatch_event(
    event: str,
    server_id: str,
    server_name: str,
    details: str,
    extra_fields: dict[str, str] | None = None,
) -> None:
    """Fire all matching enabled webhooks asynchronously via a bounded worker pool."""
    global _PENDING_WEBHOOKS
    try:
        hooks = db.list_webhooks(server_id=server_id)
    except Exception:
        return
    matched = [h for h in hooks if h.get("enabled") and event in (h.get("events") or [])]
    if not matched:
        return

    with _PENDING_LOCK:
        if _PENDING_WEBHOOKS >= _MAX_PENDING_WEBHOOKS:
            return
        _PENDING_WEBHOOKS += 1

    def _deliver() -> None:
        global _PENDING_WEBHOOKS
        try:
            for hook in matched:
                try:
                    send_webhook_sync(
                        hook["url"],
                        hook.get("webhook_type", "discord"),
                        event,
                        server_name,
                        server_id,
                        details,
                        extra_fields=extra_fields,
                    )
                except Exception as exc:
                    db.add_audit_log("webhook", "system", f"Failed alert '{hook['name']}' ({event}): {exc}")
        finally:
            with _PENDING_LOCK:
                _PENDING_WEBHOOKS = max(0, _PENDING_WEBHOOKS - 1)

    try:
        _WEBHOOK_POOL.submit(_deliver)
    except RuntimeError:
        with _PENDING_LOCK:
            _PENDING_WEBHOOKS = max(0, _PENDING_WEBHOOKS - 1)
