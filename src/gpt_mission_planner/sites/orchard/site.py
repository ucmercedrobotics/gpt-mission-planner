"""The orchard site: a GPS polygon with a grid of trees, driven along rows or columns.

This is the reference site plugin, the one used in our field deployments.
From the operator's polygon (`farm_polygons/*.yaml`) it derives tree
positions, rows, aisles and their entrances, and it gives:

- the LLM: the farm layout and driving rules (`orchard_context.j2`), and the
  polygon and tree map as `farm_polygon` and `tree_points` for any other
  context file;
- the robot: the tree map in frame 2;
- fleet allocation: whole tree lines per robot, never a shared aisle, with
  `site_data = {"assigned_tree_indices": [...], "assigned_aisles": [...]}`;
- the web UI: the orchard outline and numbered pins on the trees a plan visits.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import yaml

from gpt_mission_planner.context import load_template
from gpt_mission_planner.paths import CONFIG_DIR, resolve_path
from gpt_mission_planner.sites.base import Site, SiteUnavailable
from gpt_mission_planner.sites.orchard.allocation import (
    index_runs,
    orchard_summary,
    suggest_partition,
)
from gpt_mission_planner.sites.orchard.overlay import (
    build_tree_points_payload,
    build_visit_points,
    extract_move_to_tree_ids,
)
from gpt_mission_planner.sites.orchard.tree_placement_generator import (
    TreePlacementGenerator,
)

if TYPE_CHECKING:
    from gpt_mission_planner.fleet.models import AllocationPlan

POLYGON_DIR_NAME = "farm_polygons"
ALLOCATION_TEMPLATE = str(Path(__file__).with_name("orchard_fleet.j2"))
CONTEXT_TEMPLATE = str(Path(__file__).with_name("orchard_context.j2"))
SITE_DATA_KEYS = ("assigned_tree_indices", "assigned_aisles")


def polygon_dirs(config_path: Path) -> list[Path]:
    """`farm_polygons/` next to the config, then the packaged one."""
    candidates = (
        Path(config_path).resolve().parent / POLYGON_DIR_NAME,
        CONFIG_DIR / POLYGON_DIR_NAME,
    )
    return [d for d in dict.fromkeys(candidates) if d.is_dir()]


def load_polygon(polygon_file: str, config_path: Path) -> tuple[dict[str, Any], Path]:
    """Read a polygon file. Raises SiteUnavailable if it is missing or malformed."""
    path = resolve_path(polygon_file, config_path)
    try:
        with open(path, "r") as handle:
            polygon = yaml.safe_load(handle)
    except FileNotFoundError:
        raise SiteUnavailable(f"Farm polygon file not found: {path}")
    except yaml.YAMLError as exc:
        raise SiteUnavailable(f"Improper farm polygon YAML in {path}: {exc}")
    if not isinstance(polygon, dict):
        raise SiteUnavailable(f"Farm polygon file did not contain a mapping: {path}")
    return polygon, path


class OrchardSite(Site):
    type_name = "orchard"
    has_map = True
    # where orchard_context.j2 was before it moved into the plugin
    replaces_context_files = ("mission_planner/wheeled/orchard.j2",)

    def __init__(
        self,
        tree_points: dict[str, Any],
        polygon: Optional[dict[str, Any]] = None,
        polygon_file: Optional[str] = None,
    ) -> None:
        self.tree_points = tree_points
        self.polygon = polygon
        self.polygon_file = polygon_file

    # --- construction ---------------------------------------------------

    @classmethod
    def from_polygon(
        cls,
        polygon: dict[str, Any],
        logger: logging.Logger,
        polygon_file: Optional[str] = None,
    ) -> "OrchardSite":
        try:
            tpg = TreePlacementGenerator(
                polygon["points"],
                polygon["dimensions"],
                perimeter_margin_m=polygon.get("perimeter_margin_m", 5.0),
                traversal_axis=polygon.get("traversal_axis", "row"),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise SiteUnavailable(f"Invalid farm polygon: {exc}")
        logger.debug("Farm polygon points defined are: %s", tpg.polygon_coords)
        logger.debug("Farm dimensions defined are: %s", tpg.dimensions)
        return cls(tpg.generate_tree_payload(), polygon, polygon_file)

    @classmethod
    def from_config(
        cls, cfg: dict[str, Any], config_path: Path, logger: logging.Logger
    ) -> "OrchardSite":
        """`polygon_file` (a file in `farm_polygons/`), else an inline `polygon`."""
        polygon_file = cfg.get("polygon_file")
        if polygon_file:
            try:
                polygon, path = load_polygon(polygon_file, config_path)
            except SiteUnavailable as exc:
                if not cfg.get("polygon"):
                    raise
                logger.warning("%s; using the inline mission.site.polygon", exc)
            else:
                if cfg.get("polygon"):
                    logger.info(
                        "Using farm polygon from file %s; ignoring inline polygon",
                        path,
                    )
                return cls.from_polygon(polygon, logger, polygon_file)
        if not cfg.get("polygon"):
            raise SiteUnavailable("Set polygon_file or polygon for an orchard site.")
        return cls.from_polygon(cfg["polygon"], logger)

    @classmethod
    def from_saved(cls, state: Any) -> "OrchardSite":
        return cls(state if isinstance(state, dict) else {"trees": state or []})

    def saved_state(self) -> Any:
        return self.tree_points

    # --- operator choices -------------------------------------------------

    @classmethod
    def options(cls, config_path: Path) -> list[str]:
        # listed as "farm_polygons/<file>", which resolve_path finds in either folder
        return sorted(
            {
                str(path.relative_to(directory.parent)).replace("\\", "/")
                for directory in polygon_dirs(config_path)
                for path in directory.rglob("*")
                if path.is_file() and path.suffix.lower() in {".yaml", ".yml"}
            }
        )

    def selected_option(self) -> Optional[str]:
        return self.polygon_file

    def with_option(
        self, option: str, config_path: Path, logger: logging.Logger
    ) -> "OrchardSite":
        if option == self.polygon_file:
            return self
        path = resolve_path(option, config_path)
        if not any(d in path.parents for d in polygon_dirs(config_path)):
            raise ValueError(f"Farm polygon outside {POLYGON_DIR_NAME}/: {option}")
        polygon, _ = load_polygon(option, config_path)
        return self.from_polygon(polygon, logger, option)

    # --- planning ---------------------------------------------------------

    def prompt_vars(self) -> dict[str, Any]:
        return {"farm_polygon": self.polygon, "tree_points": self.tree_points}

    def context_files(self) -> list[str]:
        # needs the polygon; a site rebuilt from a saved mission has none
        return [CONTEXT_TEMPLATE] if self.polygon else []

    def robot_payload(self) -> Optional[dict[str, Any]]:
        return self.tree_points

    def allocation_prompt(
        self, mission: str, robots: list[dict[str, Any]]
    ) -> Optional[str]:
        return load_template(
            ALLOCATION_TEMPLATE,
            {
                "mission": mission,
                "robots": robots,
                "orchard": orchard_summary(self.tree_points),
                "suggested_partition": [
                    {**block, "tree_index_runs": index_runs(block["tree_indices"])}
                    for block in suggest_partition(self.tree_points, len(robots))
                ],
                "robot_count": len(robots),
            },
        )

    def check_allocation(self, plan: "AllocationPlan") -> None:
        """Integer lists for both keys; no aisle or tree given to two robots,
        and no tree that is not in the orchard."""
        claimed_aisles: dict[int, str] = {}
        claimed_trees: dict[int, str] = {}
        known_trees = {
            int(t.get("tree_index", 0)) for t in self.tree_points.get("trees") or []
        }
        for assignment in plan.assignments:
            data = assignment.site_data
            for key in SITE_DATA_KEYS:
                values = data.get(key) or []
                try:
                    data[key] = [int(v) for v in values]
                except (TypeError, ValueError):
                    raise ValueError(
                        f"site_data.{key} of '{assignment.robot_id}' must be a list "
                        "of integers."
                    )
            for aisle in data["assigned_aisles"]:
                owner = claimed_aisles.get(aisle)
                if owner is not None:
                    raise ValueError(
                        f"Aisle {aisle} is assigned to both '{owner}' and "
                        f"'{assignment.robot_id}'. Two robots must never share an aisle."
                    )
                claimed_aisles[aisle] = assignment.robot_id
            for tree in data["assigned_tree_indices"]:
                if known_trees and tree not in known_trees:
                    raise ValueError(
                        f"Tree {tree} of '{assignment.robot_id}' is not in the "
                        f"orchard (tree_index {index_runs(sorted(known_trees))})."
                    )
                owner = claimed_trees.get(tree)
                if owner is not None:
                    raise ValueError(
                        f"Tree {tree} is assigned to both '{owner}' and "
                        f"'{assignment.robot_id}'. Assignments must not overlap."
                    )
                claimed_trees[tree] = assignment.robot_id

    def map_overlay(self, plan_xml: str) -> Optional[dict[str, Any]]:
        points = build_tree_points_payload(self.tree_points)
        if not points:
            return None
        visits = build_visit_points(
            self.tree_points, extract_move_to_tree_ids(plan_xml)
        )
        return {"points": points, "visits": visits}
