"""Site plugins: the registry, the no-site path, and the orchard reference plugin.

The orchard tests pin its output to what the planner produced before the
orchard logic moved into a plugin (`reza_medium.yaml`), so that the refactor
changed nothing a deployed robot or the allocation LLM sees.
"""

import hashlib
import json
import logging
from pathlib import Path

import pytest
import yaml

from gpt_mission_planner import paths
from gpt_mission_planner.fleet.dispatcher import scoped_payload
from gpt_mission_planner.fleet.models import AllocationPlan, Assignment, RobotPlan
from gpt_mission_planner.fleet.allocator import FleetAllocator
from gpt_mission_planner.fleet.registry import RobotRecord
from gpt_mission_planner.mission_planner import (
    MissionPlanner,
    MissionPlannerConfig,
    ModelRoutingConfig,
)
from gpt_mission_planner.sites import (
    Site,
    load_saved_site,
    load_site,
    save_site,
    site_class,
    site_config,
)
from gpt_mission_planner.sites import registry as site_registry
from gpt_mission_planner.sites.orchard import OrchardSite
from gpt_mission_planner.sites.orchard.allocation import (
    orchard_summary,
    suggest_partition,
)
from gpt_mission_planner.utils.mission_spec import frame2_payload

LOGGER = logging.getLogger("test-sites")
REZA = "farm_polygons/reza_medium.yaml"
CONFIG = paths.DEFAULT_CONFIG

# Captured from the planner before the orchard became a plugin.
GOLDEN_TREE_PAYLOAD = "1753b81fa58e30c8759df2fa8dd6bed441e5d43b250ce0396dab02f4b5d15ad6"
GOLDEN_PARTITION = "e7f331799e8fda8d44f61a2b4a017feddd307afa2283669e709f5b9260aa3a65"
# The allocation prompt up to its JSON format (which now nests site_data). It
# differs from the captured one on purpose: this orchard is driven by column,
# so each block's trees are listed as runs ("1-3, 9-11, ...") where the old
# prompt said "1-139", which takes in the other robots' trees.
GOLDEN_PROMPT_BODY = "c86831ec597f28efb79c720a17685ed04e837a690080a364973c6c8eebb1aea1"
GOLDEN_SUMMARY = {
    "rows": 18,
    "cols": 8,
    "tree_count": 144,
    "traversal_axis": "column",
    "line_key": "col",
    "line_count": 8,
    "aisle_count": 7,
    "tree_index_min": 1,
    "tree_index_max": 144,
}


def sha(obj) -> str:
    text = obj if isinstance(obj, str) else json.dumps(obj, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def roster(*ids):
    return [
        {
            "robot_id": i,
            "name": i,
            "schema": "amiga_btcpp",
            "actions": [],
            "status": "idle",
            "battery_pct": None,
            "position": None,
        }
        for i in ids
    ]


@pytest.fixture(scope="module")
def orchard():
    return load_site(
        {"site": {"type": "orchard", "polygon_file": REZA}}, CONFIG, LOGGER
    )


# --- registry and config ---------------------------------------------------


def test_no_site_configured():
    assert site_config({}) is None
    assert site_config({"farm": {}}) is None
    assert load_site({"schema_paths": []}, CONFIG, LOGGER) is None


def test_farm_key_is_read_as_an_orchard(caplog):
    with caplog.at_level(logging.WARNING):
        cfg = site_config({"farm": {"polygon_file": REZA}}, LOGGER)
    assert cfg == {"type": "orchard", "polygon_file": REZA}
    assert "deprecated" in caplog.text


def test_unknown_site_type_stops_the_planner():
    with pytest.raises(RuntimeError, match="unknown site type 'warehouse'"):
        load_site({"site": {"type": "warehouse"}}, CONFIG, LOGGER)


def test_site_needs_a_type():
    with pytest.raises(RuntimeError, match="'type'"):
        site_config({"site": {"polygon_file": REZA}})


def test_unloadable_layout_plans_without_a_site(tmp_path):
    site = load_site(
        {"site": {"type": "orchard", "polygon_file": "farm_polygons/nope.yaml"}},
        tmp_path / "gmp.yaml",
        LOGGER,
    )
    assert site is None


class WarehouseSite(Site):
    """A minimal third-party plugin: named zones, no map."""

    type_name = "warehouse"

    def __init__(self, zones):
        self.zones = zones

    @classmethod
    def from_config(cls, cfg, config_path, logger):
        return cls(cfg["zones"])

    def prompt_vars(self):
        return {"zones": self.zones}

    def robot_payload(self):
        return {"zones": self.zones}


class FakeEntryPoint:
    def __init__(self, name, target):
        self.name = name
        self._target = target

    def load(self):
        return self._target


def test_entry_point_plugin_is_found(monkeypatch):
    monkeypatch.setattr(
        site_registry,
        "entry_points",
        lambda group: [FakeEntryPoint("warehouse", WarehouseSite)],
    )
    assert "warehouse" in site_registry.available_site_types()
    site = load_site(
        {"site": {"type": "warehouse", "zones": ["dock", "aisle A"]}}, CONFIG, LOGGER
    )
    assert isinstance(site, WarehouseSite)
    assert site.prompt_vars() == {"zones": ["dock", "aisle A"]}
    assert frame2_payload(site.robot_payload(), None) == {"zones": ["dock", "aisle A"]}


def test_entry_point_must_be_a_site(monkeypatch):
    monkeypatch.setattr(
        site_registry, "entry_points", lambda group: [FakeEntryPoint("bad", dict)]
    )
    with pytest.raises(RuntimeError, match="not a Site subclass"):
        site_class("bad")


def test_default_hooks_do_nothing():
    site = Site()
    assert site.prompt_vars() == {}
    assert site.context_files() == []
    assert site.robot_payload() is None
    assert site.allocation_prompt("Do it.", roster("a", "b")) is None
    assert site.map_overlay("<root/>") is None
    assert site.saved_state() is None
    assert Site.options(CONFIG) == []
    with pytest.raises(ValueError):
        site.with_option("x", CONFIG, LOGGER)


# --- the no-site path -------------------------------------------------------


def make_plan(robot_id, site_data=None):
    return RobotPlan(
        robot_id=robot_id,
        xml_path="/dev/null",
        matched_schema="schemas/minimal_robot.xsd",
        assignment=Assignment(
            robot_id=robot_id, sub_mission="Do it.", site_data=site_data or {}
        ),
    )


def test_no_site_sends_no_frame_2_for_a_fleet_robot():
    plans = [make_plan("a"), make_plan("b")]
    assert scoped_payload(None, "m1", plans[0], plans) is None


def test_no_site_and_no_spec_sends_no_frame_2():
    assert frame2_payload(None, None) is None


def test_saving_without_a_site_writes_nothing(tmp_path):
    assert save_site(None, tmp_path, "m1") is None
    assert load_saved_site(tmp_path, "m1") is None


# --- the orchard plugin -----------------------------------------------------


def test_orchard_payload_is_unchanged(orchard):
    assert isinstance(orchard, OrchardSite)
    assert len(orchard.tree_points["trees"]) == 144
    assert sha(orchard.robot_payload()) == GOLDEN_TREE_PAYLOAD


def test_orchard_allocation_context_is_unchanged(orchard):
    assert orchard_summary(orchard.tree_points) == GOLDEN_SUMMARY
    assert sha(suggest_partition(orchard.tree_points, 3)) == GOLDEN_PARTITION
    prompt = orchard.allocation_prompt(
        "Sample every tree.", roster("amiga-01", "amiga-02", "amiga-03")
    )
    body, _, json_format = prompt.partition("Respond with a single JSON")
    assert sha(body) == GOLDEN_PROMPT_BODY
    assert "- cols 1-3: 54 trees (tree_index 1-3, 9-11, 17-19," in body
    assert '"site_data"' in json_format
    assert '"assigned_aisles"' in json_format


def test_orchard_prompt_vars(orchard):
    variables = orchard.prompt_vars()
    assert variables["tree_points"] is orchard.tree_points
    assert variables["farm_polygon"]["traversal_axis"] == "column"


def planner(site, context_files, tmp_path):
    config = MissionPlannerConfig(
        token_path="",
        # no schema: the Amiga's names trees itself
        schema_paths=[],
        lint_xml=False,
        max_retries=1,
        max_tokens=100,
        reasoning_effort="none",
        ltl=False,
        spin_path="spin",
        log_directory=str(tmp_path),
        model_routing=ModelRoutingConfig(model="openai/gpt-4o"),
    )
    return MissionPlanner(config, context_files, site, LOGGER)


def test_default_prompt_is_site_agnostic(tmp_path):
    """The packaged prompt names no site: no trees, farms or aisles."""
    prompt = planner(None, [], tmp_path).gpt.context[0]["content"].lower()
    prompt = prompt.replace("behavior tree", "")
    for word in ("tree", "orchard", "farm", "aisle", "approach_tree", "sampl"):
        assert word not in prompt


def test_orchard_adds_its_layout_and_rules_to_the_prompt(orchard, tmp_path):
    kinova = "resources/context/prompts/mission_planner/manipulators/kinova.txt"
    kinova = str(paths.PACKAGE_DIR / kinova)
    mp = planner(orchard, [kinova], tmp_path)
    # the site's context first, then the robot's
    assert mp.context_files == [*orchard.context_files(), kinova]
    for gpt in (mp.gpt, mp.allocator_gpt):
        prompt = gpt.context[0]["content"]
        assert "FARM LAYOUT" in prompt
        assert "Traversal axis: column" in prompt
        assert 'approach_tree="true"' in prompt
    # a site rebuilt from a saved mission has no polygon to describe
    assert OrchardSite.from_saved(orchard.saved_state()).context_files() == []


def test_configs_that_list_the_old_orchard_file_still_work(orchard, tmp_path):
    old = paths.PACKAGE_DIR / "resources/context/prompts/mission_planner/wheeled"
    mp = planner(orchard, [str(old / "orchard.j2")], tmp_path)
    assert mp.context_files == orchard.context_files()
    assert mp.gpt.context[0]["content"].count("FARM LAYOUT") == 1


def test_inline_polygon(orchard):
    polygon = yaml.safe_load((paths.CONFIG_DIR / REZA).read_text())
    inline = load_site(
        {"site": {"type": "orchard", "polygon": polygon}}, CONFIG, LOGGER
    )
    assert inline.robot_payload() == orchard.robot_payload()
    assert inline.selected_option() is None


def test_orchard_fleet_frame_2_keeps_its_wire_format(orchard):
    """What deployed receivers read under `mission` for a fleet send."""
    plan = AllocationPlan(
        assignments=[
            Assignment(
                robot_id="amiga-01",
                sub_mission="cols 1-3",
                site_data={"assigned_aisles": [1, 2]},
            ),
            Assignment(robot_id="amiga-02", sub_mission="cols 4-8"),
        ]
    )
    orchard.check_allocation(plan)
    plans = [make_plan(a.robot_id, a.site_data) for a in plan.assignments]
    payload = scoped_payload(orchard.robot_payload(), "m1", plans[0], plans)

    assert payload["trees"] == orchard.tree_points["trees"]
    assert payload["mission"] == {
        "mission_id": "m1",
        "robot_id": "amiga-01",
        "assigned_tree_indices": [],
        "assigned_aisles": [1, 2],
        "fleet": [
            {
                "robot_id": "amiga-02",
                "assigned_tree_indices": [],
                "assigned_aisles": [],
            }
        ],
    }
    assert "mission" not in orchard.tree_points  # the site itself is not changed


def test_single_robot_allocation_gets_the_orchard_keys(orchard):
    robot = RobotRecord(robot_id="amiga-01", schema_name="amiga_btcpp", port=1)

    class NoModel:
        def ask_gpt(self, prompt, add_context=False):
            raise AssertionError("one robot needs no allocation call")

    plan = FleetAllocator(LOGGER).allocate(NoModel(), "Sample.", [robot], orchard)
    assert plan.assignments[0].site_data == {
        "assigned_tree_indices": [],
        "assigned_aisles": [],
    }


def test_orchard_map_overlay(orchard):
    xml = (
        "<root><BehaviorTree><Sequence>"
        '<MoveToTreeID name="go_12" id="12"/><MoveToTreeID name="go_3" id="3"/>'
        "</Sequence></BehaviorTree></root>"
    )
    overlay = orchard.map_overlay(xml)
    assert len(overlay["points"]) == 144
    assert [(v["order"], v["label"]) for v in overlay["visits"]] == [
        (1, "tree 12"),
        (2, "tree 3"),
    ]


def test_orchard_options_and_selection(orchard, tmp_path):
    options = OrchardSite.options(CONFIG)
    assert REZA in options
    assert orchard.selected_option() == REZA
    assert orchard.with_option(REZA, CONFIG, LOGGER) is orchard

    other = next(o for o in options if o != REZA)
    switched = orchard.with_option(other, CONFIG, LOGGER)
    assert switched.selected_option() == other
    assert switched.robot_payload() != orchard.robot_payload()

    outside = tmp_path / "elsewhere.yaml"
    outside.write_text((paths.CONFIG_DIR / REZA).read_text())
    with pytest.raises(ValueError, match="outside"):
        orchard.with_option(str(outside), CONFIG, LOGGER)


def test_orchard_saved_with_the_mission(orchard, tmp_path):
    path = save_site(orchard, tmp_path, "m1")
    assert path == tmp_path / "m1_site.json"
    restored = load_saved_site(tmp_path, "m1")
    assert isinstance(restored, OrchardSite)
    assert restored.robot_payload() == json.loads(json.dumps(orchard.robot_payload()))


def test_missions_saved_before_site_plugins_still_load(orchard, tmp_path):
    legacy = Path(tmp_path) / "m0_tree_points.json"
    legacy.write_text(json.dumps(orchard.tree_points))
    restored = load_saved_site(tmp_path, "m0")
    assert isinstance(restored, OrchardSite)
    assert restored.has_map
    assert sha(restored.robot_payload()) == GOLDEN_TREE_PAYLOAD
