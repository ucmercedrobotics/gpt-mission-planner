"""Frame 2's goal spec, as the web app and the CLI send it."""

import sys
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "app"))

from utils.mission_spec import (  # noqa: E402
    frame2_payload,
    mission_spec_payload,
    planner_mission_payload,
    read_mission_spec,
    write_mission_spec,
)

MACROS = (
    "#define sample_tree_10_done (sample_tree_10.action.actionType == SampleLeaf)\n"
    "#define sample_tree_14_done (sample_tree_14.action.actionType == SampleLeaf)"
)
LTL = "ltl mission { (<> sample_tree_10_done) && (<> sample_tree_14_done) }"


def test_spec_names_the_goal_tasks():
    spec = mission_spec_payload("m1", MACROS, LTL)
    assert spec["mission_id"] == "m1"
    assert spec["goal_tasks"] == ["sample_tree_10", "sample_tree_14"]
    assert len(spec["ltl_sha256"]) == 64


def test_forbidden_goal_is_not_a_goal_task():
    spec = mission_spec_payload(
        "m1", "#define visit_tree_7 (0)", "ltl m { [] !visit_tree_7 }"
    )
    assert spec["goal_tasks"] == []


def test_no_spec_without_ltl():
    assert planner_mission_payload(SimpleNamespace(mission_spec=None), "m1") is None


def test_resend_sends_the_same_spec(tmp_path):
    mission = mission_spec_payload("m1", MACROS, LTL)
    pml = tmp_path / "m1_ltl.pml"
    write_mission_spec(pml, mission)
    assert mission_spec_payload("m1", *read_mission_spec(pml)) == mission


def test_no_saved_spec(tmp_path):
    assert read_mission_spec(tmp_path / "missing_ltl.pml") is None


def test_frame2_with_and_without_orchard():
    mission = mission_spec_payload("m1", MACROS, LTL)
    trees = {"trees": [{"tree_index": 1}]}
    assert frame2_payload(trees, mission) == {**trees, "mission": mission}
    assert "mission" not in trees  # the saved tree points are not changed
    assert frame2_payload(None, mission) == {"trees": [], "mission": mission}
    assert frame2_payload(trees, None) is trees
    assert frame2_payload(None, None) is None
