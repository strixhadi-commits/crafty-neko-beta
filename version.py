"""Single source of truth for Sanourah branding, version, and secret masking."""

from __future__ import annotations

APP_NAME = "Sanourah"
VERSION = "1.19"
CHANNEL = "beta"
USER_AGENT = f"{APP_NAME}/{VERSION} (+https://localhost)"


def mask_secret(val: str) -> str:
    """Mask a secret string for safe UI/CLI display while preserving the last 4 characters."""
    if not val:
        return ""
    if len(val) <= 4:
        return "*" * len(val)
    return f"{'*' * (len(val) - 4)}{val[-4:]}"
