"""The site plugin interface.

The planner core knows robots (through their XSD schemas) but nothing about
the place they work in. Everything that is specific to a kind of site -- an
orchard's GPS polygon, rows and aisles; a warehouse's zones; a building's
rooms -- lives in a `Site` plugin. The core calls the hooks below and never
branches on the kind of site, so a planner with no site configured, and a
plugin that overrides none of the hooks, behave the same.

Every hook has a no-op default. A plugin overrides only what it needs:

- `prompt_vars`        variables for the Jinja context files (site context for the LLM)
- `robot_payload`      JSON sent to the robot after the behavior tree (TCP frame 2)
- `allocation_prompt`  how a fleet mission is divided (otherwise the generic split)
- `check_allocation`   extra rules on that division, fed back to the LLM when broken
- `map_overlay`        points to draw in the web UI; only used when `has_map` is True
- `options`/`with_option`  alternative layouts the operator can pick in the web UI

Register a plugin under the `gpt_mission_planner.sites` entry-point group and
select it with `mission.site.type` in the config. See docs/adding_a_site.md;
`gpt_mission_planner.sites.orchard` is the reference implementation.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Optional

if TYPE_CHECKING:
    from gpt_mission_planner.fleet.models import AllocationPlan


class SiteUnavailable(ValueError):
    """The config names a site that cannot be built (missing or invalid layout)."""


class Site:
    #: The `mission.site.type` value that selects this plugin.
    type_name: ClassVar[str] = ""
    #: Whether `map_overlay` returns GPS points that the web UI should draw.
    has_map: ClassVar[bool] = False

    # --- construction ---------------------------------------------------

    @classmethod
    def from_config(
        cls, cfg: dict[str, Any], config_path: Path, logger: logging.Logger
    ) -> "Site":
        """Build the site from its `mission.site` mapping.

        Paths in `cfg` are relative to `config_path` (use
        `gpt_mission_planner.paths.resolve_path`). Raise `SiteUnavailable`
        when the layout cannot be loaded; the planner then runs without a site.
        """
        return cls()

    @classmethod
    def from_saved(cls, state: Any) -> "Site":
        """Rebuild the site from `saved_state()`, to view or resend a saved mission."""
        return cls()

    def saved_state(self) -> Any:
        """JSON-serialisable state saved with each mission. Default: nothing."""
        return None

    # --- operator choices (web UI) ----------------------------------------

    @classmethod
    def options(cls, config_path: Path) -> list[str]:
        """Alternative layouts the operator may choose from, e.g. layout files."""
        return []

    # Context files this site's `context_files()` took over, as configs used to
    # list them (path endings). The planner drops them from `context_files`.
    replaces_context_files: tuple[str, ...] = ()

    def selected_option(self) -> Optional[str]:
        """Which of `options()` this site was built from, if any."""
        return None

    def with_option(
        self, option: str, config_path: Path, logger: logging.Logger
    ) -> "Site":
        """A site built from another of `options()`. Raise ValueError if invalid."""
        raise ValueError(f"Site type '{self.type_name}' has no option '{option}'.")

    # --- planning ---------------------------------------------------------

    def prompt_vars(self) -> dict[str, Any]:
        """Variables for rendering `.j2` context files."""
        return {}

    def context_files(self) -> list[str]:
        """The site's own context files (paths), added before the configured ones.

        The packaged system prompt is robot- and site-agnostic: a site's layout
        and rules (place names, driving constraints, which actions to retry)
        go here. `.j2` files are rendered with `prompt_vars()`.
        """
        return []

    # Context files this site's `context_files()` took over, as configs used to
    # list them (path endings). The planner drops them from `context_files`.
    replaces_context_files: tuple[str, ...] = ()

    def robot_payload(self) -> Optional[dict[str, Any]]:
        """JSON object sent to the robot after the behavior tree (TCP frame 2).

        The planner adds a `mission` key to it (goal spec, or a fleet robot's
        share). None sends no frame 2 unless there is a `mission` to send.
        """
        return None

    def allocation_prompt(
        self, mission: str, robots: list[dict[str, Any]]
    ) -> Optional[str]:
        """The user turn that asks the LLM to divide `mission` over `robots`.

        Return None to use the generic split (`system_prompts/fleet_split.j2`).
        A site prompt may ask for a `site_data` object per assignment; the
        planner passes it to the robot in frame 2 under `mission`.
        """
        return None

    def check_allocation(self, plan: "AllocationPlan") -> None:
        """Validate, and normalise in place, each assignment's `site_data`.

        Raise ValueError to reject the plan; the message goes back to the LLM.
        """

    def map_overlay(self, plan_xml: str) -> Optional[dict[str, Any]]:
        """What the web UI draws for a plan, when `has_map` is True.

        `{"points": [{"lat", "lon"}, ...], "visits": [{"lat", "lon", "order",
        "label"}, ...]}`: the site outline is the hull of `points`, and
        `visits` are numbered pins in the order the plan visits them.
        """
        return None
