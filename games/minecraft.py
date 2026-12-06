"""Minecraft (Java Edition, Bedrock Dedicated, Velocity Proxy) adapter metadata."""

from __future__ import annotations

from games.base import GameAdapter

MINECRAFT_ADAPTER = GameAdapter(
    id="minecraft",
    name="Minecraft",
    category="Sandbox",
    tagline="Java Edition (Paper, Purpur, Fabric, NeoForge, Forge, Vanilla), Bedrock & Velocity.",
    software_ids=("paper", "purpur", "fabric", "neoforge", "forge", "vanilla", "velocity", "bedrock"),
    variants=[
        {"id": "paper", "label": "Paper", "desc": "High-perf plugins"},
        {"id": "purpur", "label": "Purpur", "desc": "Paper + extra"},
        {"id": "fabric", "label": "Fabric", "desc": "Lightweight mods"},
        {"id": "neoforge", "label": "NeoForge", "desc": "Modern mods"},
        {"id": "forge", "label": "Forge", "desc": "Classic mods"},
        {"id": "vanilla", "label": "Vanilla", "desc": "Official Mojang"},
        {"id": "velocity", "label": "Velocity", "desc": "Modern proxy"},
        {"id": "bedrock", "label": "Bedrock", "desc": "Crossplay C++"},
    ],
    default_port=25565,
    port_protocol="TCP",
    default_ram_mb=2048,
    min_ram_mb=512,
    max_ram_mb=16384,
    min_disk_mb=500,
    disk_hint="~200 MB – 2 GB",
    runtime_type="java",
    requires_eula=True,
    eula_url="https://aka.ms/MinecraftEULA",
    capabilities={
        "console_transport": "stdin",
        "supports_addons": True,
        "supports_worlds": True,
        "supports_properties": True,
        "supports_players": True,
        "supports_updates": False,
        "supports_motd": True,
        "supports_modpack_updater": True,
    },
    default_shortcuts=[
        {"label": "list", "cmd": "list"},
        {"label": "save-all", "cmd": "save-all"},
        {"label": "tps", "cmd": "tps"},
        {"label": "day", "cmd": "time set day"},
        {"label": "clear weather", "cmd": "weather clear"},
    ],
)
