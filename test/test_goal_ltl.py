"""Goal-level LTL: macros are matched to XML tasks by name, and the LTL says
what must be done, not the route.

The SPIN tests need the spin binary (it is in the Docker image) and are skipped
without it.
"""

import logging
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
# xml_utils imports `app.xml_types`, so the repo root must be importable too
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "app"))

from promela_compiler import PromelaCompiler  # noqa: E402
from app.utils.xml_utils import schema_actions  # noqa: E402
from utils.spot_utils import (  # noqa: E402
    add_init_state,
    duplicate_task_names,
    init_state_macro,
    match_macros,
    normalize_name,
)

SCHEMA = str(REPO_ROOT / "schemas/amiga_btcpp.xsd")


def bt(*tasks: str) -> str:
    return (
        '<root BTCPP_format="4" schema_location="schemas/amiga_btcpp.xsd">'
        "<Mission>test</Mission>"
        '<BehaviorTree ID="MainTree"><Sequence>'
        + "".join(tasks)
        + "</Sequence></BehaviorTree></root>"
    )


def move(name: str, tree: int) -> str:
    return f'<MoveToTreeID name="{name}" action_name="follow_tree_id_waypoint" id="{tree}"/>'


def aisle(name: str) -> str:
    return (
        f'<MoveToAisleHead name="{name}" action_name="move_to_aisle_head" aisle="1"/>'
    )


def sample(name: str) -> str:
    return f'<SampleLeaf name="{name}" action_name="sample_leaf"/>'


GOAL_MACROS = """
#define sample_tree_12 (sample_tree_12.action.actionType == SampleLeaf)
#define sample_tree_4 (sample_tree_4.action.actionType == SampleLeaf)
"""
GOAL_LTL = "ltl mission { <> sample_tree_12 && <> sample_tree_4 }"

# --- match_macros ---------------------------------------------------------


def test_exact_match():
    xml = bt(
        move("go_12", 12),
        sample("sample_tree_12"),
        move("go_4", 4),
        sample("sample_tree_4"),
    )
    match = match_macros(GOAL_MACROS, xml)
    assert match.ok
    assert match.goal_tasks == ["sample_tree_12", "sample_tree_4"]
    assert "(sample_tree_12.action.actionType == SampleLeaf)" in match.macros


def test_match_after_normalization():
    xml = bt(sample("SampleTree12"), sample("Sample-Tree-4"))
    match = match_macros(GOAL_MACROS, xml)
    assert match.ok
    assert match.goal_tasks == ["SampleTree12", "Sample-Tree-4"]
    # the macro keeps its name and reads the XML task's variable
    assert (
        "#define sample_tree_12 (SampleTree12.action.actionType == SampleLeaf)"
        in match.macros
    )
    assert normalize_name("SampleTree12") == normalize_name("sample_tree_12")


def test_wrong_action_type():
    xml = bt(move("sample_tree_12", 12), sample("sample_tree_4"))
    match = match_macros(GOAL_MACROS, xml)
    assert not match.ok
    assert match.wrong_type == [("sample_tree_12", "SampleLeaf", "MoveToTreeID")]
    assert "must be a SampleLeaf" in match.feedback()


def test_missing_name():
    xml = bt(move("go_12", 12), sample("sample_tree_12"))
    match = match_macros(GOAL_MACROS, xml)
    assert not match.ok
    assert match.missing == ["sample_tree_4"]
    assert "No task is named 'sample_tree_4'" in match.feedback()


def test_goal_name_on_control_node():
    """The model put the goal name on the retry wrapper, not on the sampling task."""
    xml = bt(
        '<RetryUntilSuccessful name="sample_tree_12" num_attempts="3"><Sequence>'
        + move("approach_tree_12", 12)
        + sample("sample_leaf_from_tree_12")
        + "</Sequence></RetryUntilSuccessful>",
        sample("sample_tree_4"),
    )
    match = match_macros(GOAL_MACROS, xml)
    assert not match.ok
    assert match.missing == []
    assert match.on_control == [("sample_tree_12", "RetryUntilSuccessful")]
    assert "RetryUntilSuccessful, which is a control node" in match.feedback()


def test_duplicate_names():
    xml = bt(sample("sample_tree_12"), sample("SampleTree12"), sample("sample_tree_4"))
    assert duplicate_task_names(xml) == ["sample_tree_12"]
    match = match_macros(GOAL_MACROS, xml)
    assert not match.ok
    assert match.ambiguous == ["sample_tree_12"]


def test_unique_names_pass():
    xml = bt(move("go_12", 12), sample("sample_tree_12"))
    assert duplicate_task_names(xml) == []


def test_macro_named_like_its_task_is_renamed():
    """SPIN cannot parse `#define g (g.action...)`, the usual result of the naming rule."""
    xml = bt(sample("sample_tree_12"), sample("sample_tree_4"))
    match = match_macros(GOAL_MACROS, xml, ltl=GOAL_LTL)
    assert (
        "#define sample_tree_12_done (sample_tree_12.action.actionType == SampleLeaf)"
        in match.macros
    )
    assert match.ltl == (
        "ltl mission { <> sample_tree_12_done && <> sample_tree_4_done }"
    )
    assert match.goal_tasks == ["sample_tree_12", "sample_tree_4"]


def test_condition_macros_keep_positional_renaming():
    macros = (
        "#define hot (temperature > 30)\n"
        "#define sample_tree_12 (sample_tree_12.action.actionType == SampleLeaf)"
    )
    match = match_macros(macros, bt(sample("sample_tree_12")), "int temp_reading;\n")
    assert match.ok
    assert "#define hot (temp_reading > 30)" in match.macros


# --- SPIN -----------------------------------------------------------------

needs_spin = pytest.mark.skipif(
    shutil.which("spin") is None, reason="spin not installed"
)


def spin_passes(xml: str, macros: str, ltl: str, tmp_path: Path) -> bool:
    """Run the planner's SPIN check; True if no counterexample was found."""
    compiler = PromelaCompiler(schema_actions([SCHEMA]), logging.getLogger("test"))
    compiler.init_xml_tree(xml)
    promela = compiler.parse_code()
    match = match_macros(macros, xml, compiler.get_globals(), ltl)
    assert match.ok, match.feedback()
    model = (
        promela
        + "\n"
        + init_state_macro(match.macros)
        + "\n"
        + add_init_state(match.ltl)
    )
    pml = tmp_path / "mission.pml"
    pml.write_text(model)
    run = subprocess.run(
        ["spin", "-search", "-a", "-O2", pml.name],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    # same check as the planner: a nonzero exit is a syntax error, not a verdict
    assert run.returncode == 0, run.stdout + run.stderr
    return not (tmp_path / "mission.pml.trail").exists()


@needs_spin
def test_route_independence(tmp_path):
    direct = bt(
        move("go_12", 12),
        sample("sample_tree_12"),
        move("go_4", 4),
        sample("sample_tree_4"),
    )
    rerouted = bt(
        aisle("to_aisle"),
        move("go_4", 4),
        sample("sample_tree_4"),
        aisle("back_to_aisle"),
        move("go_12", 12),
        sample("sample_tree_12"),
    )
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert spin_passes(direct, GOAL_MACROS, GOAL_LTL, tmp_path / "a")
    assert spin_passes(rerouted, GOAL_MACROS, GOAL_LTL, tmp_path / "b")


def test_missing_goal_fails_and_names_it():
    xml = bt(move("go_12", 12), sample("sample_tree_12"), move("go_4", 4))
    match = match_macros(GOAL_MACROS, xml)
    assert not match.ok
    assert "sample_tree_4" in match.feedback()


@needs_spin
def test_required_order_is_checked(tmp_path):
    """`(!b U a)` must fail when b runs first, even though the plan is one atomic block."""
    ltl = (
        "ltl mission { (!sample_tree_4 U sample_tree_12) "
        "&& <> sample_tree_12 && <> sample_tree_4 }"
    )
    in_order = bt(sample("sample_tree_12"), sample("sample_tree_4"))
    reversed_order = bt(sample("sample_tree_4"), sample("sample_tree_12"))
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert spin_passes(in_order, GOAL_MACROS, ltl, tmp_path / "a")
    assert not spin_passes(reversed_order, GOAL_MACROS, ltl, tmp_path / "b")


@needs_spin
def test_forbidden_task_is_checked(tmp_path):
    macros = GOAL_MACROS + (
        "#define visit_tree_7 (visit_tree_7.action.actionType == MoveToTreeID)\n"
    )
    ltl = "ltl mission { <> sample_tree_12 && <> sample_tree_4 && [] !visit_tree_7 }"
    with_forbidden = bt(
        sample("sample_tree_12"), move("visit_tree_7", 7), sample("sample_tree_4")
    )
    without = bt(sample("sample_tree_12"), sample("sample_tree_4"))
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert not spin_passes(with_forbidden, macros, ltl, tmp_path / "a")
    # a correct plan has no task for the forbidden goal; that is not "missing"
    assert spin_passes(without, macros, ltl, tmp_path / "b")


def test_forbidden_goal_may_be_absent():
    macros = "#define visit_tree_7 (visit_tree_7.action.actionType == MoveToTreeID)"
    match = match_macros(
        macros, bt(sample("s")), ltl="ltl mission { [] !visit_tree_7 }"
    )
    assert match.ok
    assert match.goal_tasks == []
    assert match.macros == "#define visit_tree_7 (0)"
    # used positively as well: it must be in the plan
    match = match_macros(
        macros,
        bt(sample("s")),
        ltl="ltl mission { [] !visit_tree_7 || <> visit_tree_7 }",
    )
    assert match.missing == ["visit_tree_7"]


@needs_spin
def test_conditional_task(tmp_path):
    """A task that depends on a condition: done if it holds, not done if it fails."""
    macros = (
        "#define hot (temperature > 30)\n"
        "#define sample_if_hot (sample_if_hot.action.actionType == SampleLeaf)"
    )
    ltl = (
        "ltl mission { ((<> [] hot) -> <> sample_if_hot) "
        "&& ((<> [] !hot) -> [] !sample_if_hot) }"
    )
    check = '<CheckValue value="{temp}" threshold="30" comp="gt"/>'

    def fallback(if_hot: str, otherwise: str) -> str:
        return (
            f"<Fallback><Sequence>{check}{if_hot}</Sequence>"
            f"<Sequence>{otherwise}</Sequence></Fallback>"
        )

    good = bt(move("go", 3), fallback(sample("sample_if_hot"), aisle("leave")))
    inverted = bt(move("go", 3), fallback(aisle("leave"), sample("sample_if_hot")))
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert spin_passes(good, macros, ltl, tmp_path / "a")
    assert not spin_passes(inverted, macros, ltl, tmp_path / "b")


@needs_spin
def test_goal_on_schema_only_action(tmp_path):
    """MeasureCO2 was never in the hand-written action list; it comes from the schema."""
    macros = "#define co2_tree_5 (co2_tree_5.action.actionType == MeasureCO2)"
    ltl = "ltl mission { <> co2_tree_5 }"
    xml = bt(move("go_5", 5), '<MeasureCO2 name="co2_tree_5" action_name="m"/>')
    assert spin_passes(xml, macros, ltl, tmp_path)
