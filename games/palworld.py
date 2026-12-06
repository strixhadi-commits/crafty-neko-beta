"""Palworld Dedicated Server adapter metadata & live REST status polling."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from games.base import GameAdapter

PALWORLD_ADAPTER = GameAdapter(
    id="palworld",
    name="Palworld",
    category="Survival",
    tagline="Co-op survival & creature collection via Steam AppID 2394010 + REST API.",
    software_ids=("palworld",),
    variants=[
        {"id": "palworld", "label": "Palworld Dedicated", "desc": "Steam AppID 2394010"},
    ],
    default_port=8211,
    port_protocol="UDP",
    extra_ports=[
        {"key": "rest_port", "label": "REST API Port", "offset": 1, "protocol": "TCP"},
    ],
    default_ram_mb=8192,
    min_ram_mb=4096,
    max_ram_mb=32768,
    min_disk_mb=5500,
    disk_hint="~5 GB (8–16 GB RAM)",
    runtime_type="steam",
    requires_eula=False,
    limitations=[
        "Updates are manual-only (Check for Updates in Server Settings) to avoid unexpected world resets.",
    ],
    capabilities={
        "console_transport": "rest",
        "supports_addons": True,
        "supports_worlds": True,
        "supports_properties": True,
        "supports_players": True,
        "supports_updates": True,
        "supports_motd": False,
        "supports_modpack_updater": False,
    },
    default_shortcuts=[
        {"label": "info", "cmd": "info"},
        {"label": "players", "cmd": "players"},
        {"label": "metrics", "cmd": "metrics"},
        {"label": "save", "cmd": "save"},
        {"label": "settings", "cmd": "settings"},
        {"label": "broadcast", "cmd": "broadcast "},
        {"label": "shutdown 60", "cmd": "shutdown 60 Server restarting soon!"},
    ],
)


def poll_palworld_rest_status(sdir: Path) -> dict[str, Any] | None:
    """Query local Palworld REST API for server readiness and online player names."""
    import mc_api
    import server_mgr

    rport, pw = server_mgr._get_palworld_rest_credentials(sdir)
    if not rport or not pw:
        return None
    try:
        info = mc_api.palworld_rest_request(rport, pw, "info", method="GET", timeout=1.5)
        pl_res = mc_api.palworld_rest_request(rport, pw, "players", method="GET", timeout=1.5)
        info = info if isinstance(info, dict) else {}
        pl_res = pl_res if isinstance(pl_res, dict) else {}
        players_raw = pl_res.get("players") or []
        names = [
            str(p.get("name") or p.get("accountName") or p.get("playerId") or "").strip()
            for p in players_raw
            if isinstance(p, dict)
        ]
        names = [n for n in names if n]
        return {
            "online": True,
            "players": names,
            "player_count": len(names),
            "version": str(info.get("version") or ""),
        }
    except Exception:
        return None
