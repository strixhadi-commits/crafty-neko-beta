"""Modular Game Adapter Registry for Sanourah."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from games.base import GameAdapter
from games.cs2 import CS2_ADAPTER
from games.factorio import FACTORIO_ADAPTER
from games.hytale import HYTALE_ADAPTER
from games.minecraft import MINECRAFT_ADAPTER
from games.palworld import PALWORLD_ADAPTER
from games.rust import RUST_ADAPTER
from games.stardew import STARDEW_ADAPTER
from games.terraria import TERRARIA_ADAPTER

ALL_GAMES: tuple[GameAdapter, ...] = (
    MINECRAFT_ADAPTER,
    PALWORLD_ADAPTER,
    HYTALE_ADAPTER,
    RUST_ADAPTER,
    TERRARIA_ADAPTER,
    CS2_ADAPTER,
    STARDEW_ADAPTER,
    FACTORIO_ADAPTER,
)

_BY_SOFTWARE: dict[str, GameAdapter] = {}
for _ad in ALL_GAMES:
    _BY_SOFTWARE[_ad.id] = _ad
    for _sw in _ad.software_ids:
        _BY_SOFTWARE[_sw] = _ad

ALL_SOFTWARE_IDS: tuple[str, ...] = tuple(
    sw for ad in ALL_GAMES for sw in ad.software_ids
)


def get_adapter(software_or_game_id: str) -> GameAdapter | None:
    return _BY_SOFTWARE.get((software_or_game_id or "").strip().lower())


def is_standalone_game(software_or_game_id: str) -> bool:
    sw = (software_or_game_id or "").strip().lower()
    return sw in ("factorio", "terraria", "rust", "hytale", "cs2", "stardew")


def get_catalog_for_ui(base_dir: Path | None = None) -> list[dict[str, Any]]:
    return [ad.to_catalog_dict(base_dir) for ad in ALL_GAMES]
