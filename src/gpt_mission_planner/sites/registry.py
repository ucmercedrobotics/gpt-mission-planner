"""Finding and building site plugins."""

from __future__ import annotations

import json
import logging
from importlib import import_module
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Optional

from gpt_mission_planner.sites.base import Site, SiteUnavailable

ENTRY_POINT_GROUP = "gpt_mission_planner.sites"

# Built-in plugins, imported only when selected.
BUILTIN_SITES: dict[str, str] = {
    "orchard": "gpt_mission_planner.sites.orchard:OrchardSite",
}

logger = logging.getLogger(__name__)


def _import(target: str) -> type[Site]:
    module_name, _, attr = target.partition(":")
    return getattr(import_module(module_name), attr)


def available_site_types() -> list[str]:
    names = set(BUILTIN_SITES)
    names.update(ep.name for ep in entry_points(group=ENTRY_POINT_GROUP))
    return sorted(names)


def site_class(type_name: str) -> type[Site]:
    """The plugin class registered as `type_name`. Entry points win over built-ins."""
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        if ep.name == type_name:
            cls = ep.load()
            break
    else:
        if type_name not in BUILTIN_SITES:
            raise RuntimeError(
                f"mission.site.type: unknown site type '{type_name}'. "
                f"Available: {', '.join(available_site_types())}."
            )
        cls = _import(BUILTIN_SITES[type_name])
    if not (isinstance(cls, type) and issubclass(cls, Site)):
        raise RuntimeError(f"Site plugin '{type_name}' is not a Site subclass.")
    return cls


def site_config(
    mission_cfg: dict[str, Any], log: logging.Logger = logger
) -> Optional[dict[str, Any]]:
    """The `mission.site` mapping, or None when no site is configured.

    `mission.farm` (before site plugins existed) is read as an orchard site.
    """
    site = mission_cfg.get("site")
    if site:
        if not isinstance(site, dict) or not site.get("type"):
            raise RuntimeError("mission.site must be a mapping with a 'type' key.")
        return dict(site)
    farm = mission_cfg.get("farm")
    if isinstance(farm, dict) and (farm.get("polygon_file") or farm.get("polygon")):
        log.warning(
            "mission.farm is deprecated; use mission.site with 'type: orchard'."
        )
        return {"type": "orchard", **farm}
    return None


def load_site(
    mission_cfg: dict[str, Any], config_path: Path, log: logging.Logger = logger
) -> Optional[Site]:
    """Build the configured site, or None to plan without one.

    An unknown site type stops the planner. A site whose layout cannot be
    loaded is logged, and the planner runs without a site.
    """
    cfg = site_config(mission_cfg, log)
    if cfg is None:
        log.info("No site configured; planning from the robot schemas alone.")
        return None
    cls = site_class(str(cfg["type"]))
    try:
        site = cls.from_config(cfg, Path(config_path), log)
    except SiteUnavailable as exc:
        log.warning("Site '%s' unavailable, planning without it: %s", cfg["type"], exc)
        return None
    log.info("Using site '%s'", cls.type_name or cfg["type"])
    return site


# --- per-mission persistence -------------------------------------------------


def saved_site_path(mission_dir: Path, mission_id: str) -> Path:
    return mission_dir / f"{mission_id}_site.json"


def _legacy_site_path(mission_dir: Path, mission_id: str) -> Path:
    # missions saved before site plugins hold the orchard's tree payload
    return mission_dir / f"{mission_id}_tree_points.json"


def site_files(mission_dir: Path, mission_id: str) -> list[Path]:
    return [
        saved_site_path(mission_dir, mission_id),
        _legacy_site_path(mission_dir, mission_id),
    ]


def save_site(
    site: Optional[Site], mission_dir: Path, mission_id: str
) -> Optional[Path]:
    if site is None:
        return None
    state = site.saved_state()
    if state is None:
        return None
    path = saved_site_path(mission_dir, mission_id)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"type": site.type_name, "state": state}, f, indent=2)
    return path


def load_saved_site(mission_dir: Path, mission_id: str) -> Optional[Site]:
    """The site a mission was planned with, or None (none, or unreadable)."""
    path = saved_site_path(mission_dir, mission_id)
    legacy = _legacy_site_path(mission_dir, mission_id)
    try:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            return site_class(str(saved["type"])).from_saved(saved.get("state"))
        if legacy.exists():
            with open(legacy, "r", encoding="utf-8") as f:
                return site_class("orchard").from_saved(json.load(f))
    except Exception as exc:
        logger.warning("Failed reading the site of mission %s: %s", mission_id, exc)
    return None
