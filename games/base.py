"""Base GameAdapter contract and shared preflight/config helpers for Sanourah."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class GameAdapter:
    """Declarative metadata + lifecycle adapter for a supported game server."""

    id: str
    name: str
    category: str
    tagline: str
    software_ids: tuple[str, ...]
    variants: list[dict[str, str]]
    default_port: int
    port_protocol: str = "UDP"
    extra_ports: list[dict[str, Any]] = field(default_factory=list)
    default_ram_mb: int = 2048
    min_ram_mb: int = 512
    max_ram_mb: int = 16384
    min_disk_mb: int = 500
    disk_hint: str = "~500 MB"
    runtime_type: str = "native"  # java | steam | native | docker_or_xvfb
    requires_eula: bool = False
    eula_url: str = ""
    limitations: list[str] = field(default_factory=list)
    capabilities: dict[str, Any] = field(default_factory=dict)
    extra_fields: list[dict[str, Any]] = field(default_factory=list)
    default_shortcuts: list[dict[str, str]] = field(default_factory=list)

    def preflight_check(self, dest_dir: Path | None = None) -> dict[str, Any]:
        """Check host disk, binaries, and shared libs before installing."""
        target = dest_dir if (dest_dir and dest_dir.exists()) else Path(__file__).resolve().parent.parent
        free_mb = 0
        try:
            free_mb = int(shutil.disk_usage(target).free // (1024 * 1024))
        except OSError:
            pass
        warnings: list[str] = []
        blockers: list[str] = []
        missing_deps: list[str] = []
        if free_mb and free_mb < self.min_disk_mb:
            blockers.append(
                f"Requires at least {self.min_disk_mb // 1024 or 1} GB free disk ({self.disk_hint}); only {round(free_mb / 1024, 1)} GB available."
            )
        return {
            "ok": len(blockers) == 0,
            "can_install": len(blockers) == 0,
            "free_disk_mb": free_mb,
            "warnings": warnings,
            "blockers": blockers,
            "missing_deps": missing_deps,
        }

    def to_catalog_dict(self, dest_dir: Path | None = None) -> dict[str, Any]:
        pre = self.preflight_check(dest_dir)
        ok_flag = bool(pre.get("ok")) and len(pre.get("blockers") or []) == 0
        pre["ok"] = ok_flag
        pre["can_install"] = ok_flag
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "tagline": self.tagline,
            "software_ids": list(self.software_ids),
            "variants": self.variants,
            "default_port": self.default_port,
            "port_protocol": self.port_protocol,
            "extra_ports": self.extra_ports,
            "default_ram_mb": self.default_ram_mb,
            "min_ram_mb": self.min_ram_mb,
            "max_ram_mb": self.max_ram_mb,
            "min_disk_mb": self.min_disk_mb,
            "disk_hint": self.disk_hint,
            "runtime_type": self.runtime_type,
            "requires_eula": self.requires_eula,
            "eula_url": self.eula_url,
            "limitations": self.limitations,
            "capabilities": self.capabilities,
            "extra_fields": self.extra_fields,
            "default_shortcuts": self.default_shortcuts,
            "preflight": pre,
        }

    # Lifecycle hooks (implemented by standalone game adapters; Minecraft/Palworld also hook into ServerManager)
    def install(
        self,
        sdir: Path,
        srv: dict[str, Any],
        game_cfg: dict[str, Any],
        log_cb: Callable[[str], None],
    ) -> dict[str, Any]:
        raise NotImplementedError

    def check_update(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        return {"update_available": False, "note": "Automatic update check is not applicable for this server type."}

    def apply_update(
        self,
        sdir: Path,
        srv: dict[str, Any],
        log_cb: Callable[[str], None],
    ) -> dict[str, Any]:
        raise RuntimeError("In-place updates are not supported for this server type.")

    def build_launch(
        self,
        sdir: Path,
        srv: dict[str, Any],
        game_cfg: dict[str, Any],
    ) -> tuple[list[str], dict[str, str]]:
        raise NotImplementedError

    def stop_command(self, sdir: Path, srv: dict[str, Any]) -> str:
        return "stop"

    def send_command(self, sdir: Path, srv: dict[str, Any], rt: Any, cmd: str) -> str:
        return "stdin"

    def poll_status(self, sdir: Path, srv: dict[str, Any], rt: Any) -> dict[str, Any] | None:
        return None

    def read_config(self, sdir: Path, srv: dict[str, Any]) -> dict[str, Any]:
        return {"format": "none", "file": "", "fields": [], "values": {}}

    def write_config(self, sdir: Path, srv: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("Structured configuration editor is not available for this server type.")

    def mods_dir(self, sdir: Path, srv: dict[str, Any]) -> Path | None:
        return None

    def mod_extensions(self) -> tuple[str, ...]:
        return (".zip",)

    def log_files(self, sdir: Path, srv: dict[str, Any]) -> list[Path]:
        return []


def read_game_cfg(srv: dict[str, Any]) -> dict[str, Any]:
    raw = srv.get("game_config_json") or "{}"
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def read_extra_ports(srv: dict[str, Any]) -> dict[str, int]:
    raw = srv.get("extra_ports_json") or "{}"
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {str(k): int(v) for k, v in parsed.items() if str(v).isdigit()}
    except Exception:
        pass
    return {}


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.part"
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)
