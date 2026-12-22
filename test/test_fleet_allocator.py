"""Tests for splitting a mission across robots."""

import json
import logging

import pytest


from gpt_mission_planner.fleet.allocator import (
    FleetAllocator,
    _extract_json,
    robot_roster,
)
from gpt_mission_planner.fleet.models import AllocationPlan
from gpt_mission_planner.fleet.registry import RobotRecord
from gpt_mission_planner.sites.orchard import OrchardSite
from gpt_mission_planner.sites.orchard.allocation import (
    index_runs,
    orchard_summary,
    suggest_partition,
)


def make_tree_points(rows=4, cols=6, axis="row"):
    trees = []
    index = 1
    for row in range(1, rows + 1):
        for col in range(1, cols + 1):
            trees.append(
                {
                    "tree_index": index,
                    "row": row,
                    "col": col,
                    "lat": 37.0 + row / 1000,
                    "lon": -120.0 + col / 1000,
                }
            )
            index += 1
    line_count = rows if axis == "row" else cols
    return {
        "traversal_axis": axis,
        "trees": trees,
        "aisle_entrances": [],
        "aisle_to_entrance_indices": {str(i): [] for i in range(1, line_count)},
    }


def make_robot(robot_id, schema="amiga_btcpp", actions=None):
    return RobotRecord(
        robot_id=robot_id,
        schema_name=schema,
        port=12346,
        host="10.0.0.5",
        actions=actions or [],
    )


class FakeGPT:
    """Stands in for LLMInterface, returning canned responses in order."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts = []

    def ask_gpt(self, prompt, add_context=False):
        self.prompts.append(prompt)
        if not self.responses:
            raise AssertionError("ask_gpt called more times than expected")
        return self.responses.pop(0)


class ExplodingGPT:
    def ask_gpt(self, prompt, add_context=False):
        raise AssertionError("the model should not have been consulted")


@pytest.fixture
def logger():
    return logging.getLogger("test-allocator")


# --- geometry -------------------------------------------------------------


def test_orchard_summary(logger):
    summary = orchard_summary(make_tree_points(rows=8, cols=18, axis="column"))
    assert summary["rows"] == 8
    assert summary["cols"] == 18
    assert summary["tree_count"] == 144
    assert summary["line_key"] == "col"
    assert summary["line_count"] == 18
    # Aisles run between lines, so there is one fewer.
    assert summary["aisle_count"] == 17
    assert summary["tree_index_min"] == 1
    assert summary["tree_index_max"] == 144


def test_partition_splits_evenly_in_two(logger):
    partition = suggest_partition(make_tree_points(rows=4, cols=6, axis="row"), 2)
    assert len(partition) == 2
    assert [block["tree_count"] for block in partition] == [12, 12]
    assert partition[0]["line_range"] == [1, 2]
    assert partition[1]["line_range"] == [3, 4]


def test_partition_covers_every_tree_exactly_once():
    tree_points = make_tree_points(rows=8, cols=18, axis="column")
    for robot_count in (1, 2, 3, 4, 5):
        partition = suggest_partition(tree_points, robot_count)
        seen = [i for block in partition for i in block["tree_indices"]]
        assert sorted(seen) == list(range(1, 145)), robot_count
        assert len(seen) == len(set(seen)), robot_count


def test_partition_blocks_never_share_an_aisle():
    partition = suggest_partition(make_tree_points(rows=9, cols=4, axis="row"), 3)
    claimed = [aisle for block in partition for aisle in block["aisles"]]
    assert len(claimed) == len(set(claimed))


def test_partition_keeps_lines_whole():
    """Two robots in the same row would be two robots in the same aisle."""
    partition = suggest_partition(make_tree_points(rows=5, cols=4, axis="row"), 2)
    all_lines = [line for block in partition for line in block["lines"]]
    assert sorted(all_lines) == [1, 2, 3, 4, 5]
    assert len(all_lines) == len(set(all_lines))


def test_partition_handles_more_robots_than_lines():
    partition = suggest_partition(make_tree_points(rows=2, cols=3, axis="row"), 5)
    # Cannot give five robots two lines; produce what is possible, no empties.
    assert 0 < len(partition) <= 2
    assert all(block["tree_count"] > 0 for block in partition)


def test_partition_without_orchard_is_empty():
    assert suggest_partition(None, 2) == []
    assert suggest_partition({"trees": []}, 2) == []


# --- JSON extraction ------------------------------------------------------


def test_extract_json_bare():
    assert _extract_json('{"assignments": []}') == {"assignments": []}


def test_extract_json_fenced():
    text = 'Here you go:\n```json\n{"assignments": []}\n```\n'
    assert _extract_json(text) == {"assignments": []}


def test_extract_json_with_surrounding_prose():
    text = 'Sure! {"assignments": [], "unassigned_reason": null} Hope that helps.'
    assert _extract_json(text)["assignments"] == []


def test_extract_json_rejects_garbage():
    with pytest.raises(ValueError):
        _extract_json("no json here at all")
    with pytest.raises(ValueError):
        _extract_json("")


# --- allocation -----------------------------------------------------------


def test_single_robot_skips_the_model(logger):
    """One robot gets the whole mission without a round trip."""
    allocator = FleetAllocator(logger)
    plan = allocator.allocate(
        ExplodingGPT(), "Sample 100 trees.", [make_robot("amiga-01")], None
    )
    assert len(plan.assignments) == 1
    assert plan.assignments[0].robot_id == "amiga-01"
    assert plan.assignments[0].sub_mission == "Sample 100 trees."


def test_no_robots_returns_a_reason(logger):
    plan = FleetAllocator(logger).allocate(ExplodingGPT(), "Sample trees.", [], None)
    assert plan.assignments == []
    assert "No robots" in plan.unassigned_reason


def test_two_robots_are_allocated_from_model_output(logger):
    response = json.dumps(
        {
            "assignments": [
                {
                    "robot_id": "amiga-01",
                    "sub_mission": "Sample every tree in rows 1-2.",
                    "site_data": {
                        "assigned_aisles": [1],
                        "assigned_tree_indices": list(range(1, 13)),
                    },
                },
                {
                    "robot_id": "amiga-02",
                    "sub_mission": "Sample every tree in rows 3-4.",
                    "site_data": {
                        "assigned_aisles": [3],
                        "assigned_tree_indices": list(range(13, 25)),
                    },
                },
            ],
            "unassigned_reason": None,
        }
    )
    gpt = FakeGPT([response])
    plan = FleetAllocator(logger).allocate(
        gpt,
        "Sample all 24 trees.",
        [make_robot("amiga-01"), make_robot("amiga-02")],
        OrchardSite(make_tree_points()),
    )
    assert [a.robot_id for a in plan.assignments] == ["amiga-01", "amiga-02"]
    assert plan.assignments[1].site_data["assigned_aisles"] == [3]
    # The precomputed split is offered to the model rather than left to it.
    assert "SUGGESTED BALANCED SPLIT" in gpt.prompts[0]
    assert "amiga-01" in gpt.prompts[0] and "amiga-02" in gpt.prompts[0]


def test_unknown_robot_id_is_rejected_then_retried(logger):
    bad = json.dumps(
        {"assignments": [{"robot_id": "ghost-99", "sub_mission": "Do something."}]}
    )
    good = json.dumps(
        {
            "assignments": [
                {"robot_id": "amiga-01", "sub_mission": "Rows 1-2."},
                {"robot_id": "amiga-02", "sub_mission": "Rows 3-4."},
            ]
        }
    )
    gpt = FakeGPT([bad, good])
    plan = FleetAllocator(logger).allocate(
        gpt, "Sample trees.", [make_robot("amiga-01"), make_robot("amiga-02")], None
    )
    assert [a.robot_id for a in plan.assignments] == ["amiga-01", "amiga-02"]
    assert "ghost-99" in gpt.prompts[1]


def test_duplicate_robot_is_rejected(logger):
    allocator = FleetAllocator(logger)
    plan = AllocationPlan.model_validate(
        {
            "assignments": [
                {"robot_id": "amiga-01", "sub_mission": "A"},
                {"robot_id": "amiga-01", "sub_mission": "B"},
            ]
        }
    )
    with pytest.raises(ValueError, match="more than one assignment"):
        allocator._check_plan(plan, {"amiga-01", "amiga-02"})


def shared_aisle_plan():
    return AllocationPlan.model_validate(
        {
            "assignments": [
                {
                    "robot_id": "amiga-01",
                    "sub_mission": "A",
                    "site_data": {"assigned_aisles": [1, 2]},
                },
                {
                    "robot_id": "amiga-02",
                    "sub_mission": "B",
                    "site_data": {"assigned_aisles": [2, 3]},
                },
            ]
        }
    )


def test_shared_aisle_is_rejected_by_the_orchard_site(logger):
    allocator = FleetAllocator(logger)
    with pytest.raises(ValueError, match="never share an aisle"):
        allocator._check_plan(
            shared_aisle_plan(),
            {"amiga-01", "amiga-02"},
            OrchardSite(make_tree_points()),
        )


def test_aisles_mean_nothing_without_a_site(logger):
    """Aisles are the orchard's; the generic allocator does not check them."""
    FleetAllocator(logger)._check_plan(shared_aisle_plan(), {"amiga-01", "amiga-02"})


def test_orchard_site_fills_in_its_keys(logger):
    plan = AllocationPlan.model_validate(
        {
            "assignments": [
                {"robot_id": "amiga-01", "sub_mission": "A", "site_data": None},
                {
                    "robot_id": "amiga-02",
                    "sub_mission": "B",
                    "site_data": {"assigned_aisles": ["4"]},
                },
            ]
        }
    )
    OrchardSite(make_tree_points()).check_allocation(plan)
    assert plan.assignments[0].site_data == {
        "assigned_tree_indices": [],
        "assigned_aisles": [],
    }
    assert plan.assignments[1].site_data["assigned_aisles"] == [4]


def tree_plan(first, second):
    return AllocationPlan.model_validate(
        {
            "assignments": [
                {
                    "robot_id": "amiga-01",
                    "sub_mission": "A",
                    "site_data": {"assigned_tree_indices": first},
                },
                {
                    "robot_id": "amiga-02",
                    "sub_mission": "B",
                    "site_data": {"assigned_tree_indices": second},
                },
            ]
        }
    )


def test_orchard_site_rejects_a_tree_given_to_two_robots(logger):
    with pytest.raises(ValueError, match="Tree 3 is assigned to both"):
        OrchardSite(make_tree_points()).check_allocation(tree_plan([1, 2, 3], [3, 4]))


def test_orchard_site_rejects_a_tree_not_in_the_orchard(logger):
    # 4 x 6 = 24 trees
    with pytest.raises(
        ValueError, match=r"Tree 25 .* not in the orchard \(tree_index 1-24\)"
    ):
        OrchardSite(make_tree_points()).check_allocation(tree_plan([1], [25]))


def test_split_by_row_still_shows_one_range_per_block():
    prompt = OrchardSite(make_tree_points()).allocation_prompt(
        "Sample every tree.",
        robot_roster([make_robot("amiga-01"), make_robot("amiga-02")]),
    )
    assert "- rows 1-2: 12 trees (tree_index 1-12)" in prompt
    assert "- rows 3-4: 12 trees (tree_index 13-24)" in prompt


def test_index_runs():
    assert index_runs([]) == ""
    assert index_runs([5]) == "5"
    assert index_runs([11, 1, 2, 3, 9, 10, 13]) == "1-3, 9-11, 13"


def test_orchard_site_rejects_non_integer_aisles(logger):
    plan = AllocationPlan.model_validate(
        {
            "assignments": [
                {
                    "robot_id": "amiga-01",
                    "sub_mission": "A",
                    "site_data": {"assigned_aisles": ["north"]},
                }
            ]
        }
    )
    with pytest.raises(ValueError, match="list of integers"):
        OrchardSite(make_tree_points()).check_allocation(plan)


def test_without_a_site_the_generic_split_is_used(logger):
    response = json.dumps(
        {
            "assignments": [
                {"robot_id": "a", "sub_mission": "Fetch the cup."},
                {"robot_id": "b", "sub_mission": "Fetch the plate."},
            ]
        }
    )
    gpt = FakeGPT([response])
    plan = FleetAllocator(logger).allocate(
        gpt, "Fetch the cup and the plate.", [make_robot("a"), make_robot("b")]
    )
    assert [a.site_data for a in plan.assignments] == [{}, {}]
    prompt = gpt.prompts[0]
    assert "Fetch the cup and the plate." in prompt
    for orchard_word in ("aisle", "tree_index", "ORCHARD", "site_data"):
        assert orchard_word not in prompt


def test_empty_allocation_needs_a_reason(logger):
    allocator = FleetAllocator(logger)
    with pytest.raises(ValueError, match="unassigned_reason"):
        allocator._check_plan(AllocationPlan(), {"amiga-01"})
    # With a reason it is a legitimate outcome.
    allocator._check_plan(
        AllocationPlan(unassigned_reason="No robot has a manipulator."), {"amiga-01"}
    )


def test_gives_up_after_max_retries(logger):
    gpt = FakeGPT(["not json", "still not json"])
    allocator = FleetAllocator(logger, max_retries=2)
    with pytest.raises(RuntimeError, match="usable allocation"):
        allocator.allocate(
            gpt, "Sample trees.", [make_robot("a"), make_robot("b")], None
        )


def test_mixed_schemas_reach_the_prompt(logger):
    response = json.dumps(
        {
            "assignments": [
                {"robot_id": "amiga-01", "sub_mission": "Sample leaves."},
                {"robot_id": "kinova-01", "sub_mission": "Pick up the sample."},
            ]
        }
    )
    gpt = FakeGPT([response])
    robots = [
        make_robot("amiga-01", "amiga_btcpp", ["SampleLeaf"]),
        make_robot("kinova-01", "kinova_gen3_6dof", ["pickObject"]),
    ]
    plan = FleetAllocator(logger).allocate(gpt, "Sample and pick up.", robots, None)
    assert len(plan.assignments) == 2
    assert "amiga_btcpp" in gpt.prompts[0]
    assert "kinova_gen3_6dof" in gpt.prompts[0]
    assert "SampleLeaf" in gpt.prompts[0]
    assert "pickObject" in gpt.prompts[0]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


# --- allocator session ------------------------------------------------------


def test_allocator_session_asks_for_json_not_xml(logger, tmp_path):
    """The allocator's system prompt must not inherit the mission prompt's XML rule.

    Regression: allocation used to run on the mission session, whose system
    prompt demands a single XML code block, and real models answered every
    allocation turn in XML.
    """
    from gpt_mission_planner.gpt_interface import LLMInterface

    site = tmp_path / "site.txt"
    site.write_text("ORCHARD-CONTEXT-MARKER")
    session = LLMInterface(logger, "", context_template="fleet_allocator")
    session.init_context([], [str(site)])

    system = session.context[0]
    assert system["role"] == "system"
    assert "JSON" in system["content"]
    assert "XML markdown code block" not in system["content"]
    # Site context still reaches the allocator, so missions that name places work.
    assert "ORCHARD-CONTEXT-MARKER" in system["content"]


class XmlOnlyGPT:
    """A mission session that, like real models under tfr_2026, only speaks XML."""

    initial_context_length = 1

    def ask_gpt(self, prompt, add_context=False):
        return "```xml\n<root/>\n```"

    def reset_context(self, context_count):
        pass


class RecordingSession(FakeGPT):
    initial_context_length = 1

    def __init__(self, responses):
        super().__init__(responses)
        self.resets = []

    def reset_context(self, context_count):
        self.resets.append(context_count)


def test_run_fleet_allocates_on_its_own_session(logger, tmp_path):
    from gpt_mission_planner.mission_planner import MissionPlanner

    allocation = json.dumps(
        {
            "assignments": [
                {"robot_id": "amiga-01", "sub_mission": "Sample rows 1-2."},
                {"robot_id": "amiga-02", "sub_mission": "Sample rows 3-4."},
            ]
        }
    )
    mp = MissionPlanner.__new__(MissionPlanner)
    mp.logger = logger
    mp.ltl = False
    mp.max_retries = 3
    mp.site = None
    mp.log_directory = str(tmp_path)
    mp.last_matched_schema = None
    mp.gpt = XmlOnlyGPT()
    mp.allocator_gpt = RecordingSession([allocation])
    mp._generate_for_robot = lambda assignment, robot, schema: (True, "<root/>")

    result = mp.run_fleet(
        "Sample all trees.",
        [make_robot("amiga-01"), make_robot("amiga-02")],
        "mission-1",
    )

    assert [p.robot_id for p in result.plans] == ["amiga-01", "amiga-02"]
    assert len(mp.allocator_gpt.prompts) == 1
    # The allocator session is cleared so the next mission starts clean.
    assert mp.allocator_gpt.resets == [1]
