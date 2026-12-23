"""Site plugins: what the planner knows about the place a robot works in.

See `gpt_mission_planner.sites.base` for the interface.
"""

from gpt_mission_planner.sites.base import Site, SiteUnavailable
from gpt_mission_planner.sites.registry import (
    ENTRY_POINT_GROUP,
    available_site_types,
    load_saved_site,
    load_site,
    save_site,
    site_class,
    site_config,
    site_files,
)

__all__ = [
    "ENTRY_POINT_GROUP",
    "Site",
    "SiteUnavailable",
    "available_site_types",
    "load_saved_site",
    "load_site",
    "save_site",
    "site_class",
    "site_config",
    "site_files",
]
