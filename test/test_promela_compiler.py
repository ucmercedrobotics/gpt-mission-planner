"""The Promela model must be the mission that is sent: every node the schemas
allow is translated, and anything else stops verification instead of being
left out of the model."""

import logging
from unittest.mock import MagicMock

import pytest

from gpt_mission_planner.mission_planner import MissionPlanner
from gpt_mission_planner.promela_compiler import PromelaCompileError, PromelaCompiler
from gpt_mission_planner.utils.xml_utils import schema_actions

from test_goal_ltl import SCHEMA, aisle, bt, move, needs_spin, sample, spin_passes

CHECK_HOT = '<CheckValue name="hot" value="{temp}" threshold="30" comp="gt"/>'


def compile_xml(xml: str) -> str:
    compiler = PromelaCompiler(schema_actions([SCHEMA]), logging.getLogger("test"))
    compiler.init_xml_tree(xml)
    return compiler.parse_code()


def if_then_else(then: str, otherwise: str, condition: str = CHECK_HOT) -> str:
    return (
        f"<IfThenElse>{condition}<Sequence>{then}</Sequence>"
        f"<Sequence>{otherwise}</Sequence></IfThenElse>"
    )


def test_if_then_else_models_both_branches():
    promela = compile_xml(
        bt(move("go", 3), if_then_else(sample("s"), aisle("leave")), move("back", 1))
    )
    body = promela.split("init {")[1]
    assert "select (temp : 29..31);" in body
    assert ":: temp > 30 ->" in body
    # then-branch, else-branch, and the task after the IfThenElse, in order
    assert (
        body.index("s.action.actionType = SampleLeaf")
        < body.index(":: else ->")
        < body.index("leave.action.actionType = MoveToAisleHead")
        < body.index("fi")
        < body.index("back.action.actionType = MoveToTreeID")
    )
    assert "int temp;" in promela


def test_if_then_else_with_assert_true():
    condition = '<AssertTrue name="ok" result="{healthy}"/>'
    body = compile_xml(bt(if_then_else(sample("s"), aisle("leave"), condition)))
    assert "select (healthy : 0..1);" in body
    assert ":: healthy == 1 ->" in body


def test_always_success_adds_nothing_to_the_model():
    def fallback(last: str) -> str:
        return (
            f"<Fallback><Sequence>{CHECK_HOT}{sample('s')}</Sequence>"
            f"<Sequence>{aisle('leave')}</Sequence>{last}</Fallback>"
        )

    assert compile_xml(bt(fallback("<AlwaysSuccess/>"))) == compile_xml(
        bt(fallback(""))
    )


def test_unmodeled_node_stops_verification():
    """Before, the node and every task inside it were left out of the model."""
    xml = bt(move("go", 3), f"<Parallel>{sample('s')}</Parallel>")
    with pytest.raises(PromelaCompileError, match="<Parallel> cannot be formally"):
        compile_xml(xml)


def test_malformed_if_then_else_stops_verification():
    xml = bt(f"<IfThenElse>{CHECK_HOT}<Sequence>{sample('s')}</Sequence></IfThenElse>")
    with pytest.raises(PromelaCompileError, match="two <Sequence>"):
        compile_xml(xml)


@needs_spin
def test_if_then_else_task(tmp_path):
    """Like the Fallback case: done if the condition holds, not done if it fails."""
    macros = (
        "#define hot (temperature > 30)\n"
        "#define sample_if_hot (sample_if_hot.action.actionType == SampleLeaf)"
    )
    ltl = (
        "ltl mission { ((<> [] hot) -> <> sample_if_hot) "
        "&& ((<> [] !hot) -> [] !sample_if_hot) }"
    )
    good = bt(move("go", 3), if_then_else(sample("sample_if_hot"), aisle("leave")))
    inverted = bt(move("go", 3), if_then_else(aisle("leave"), sample("sample_if_hot")))
    assert spin_passes(good, macros, ltl, tmp_path, "a")
    assert not spin_passes(inverted, macros, ltl, tmp_path, "b")


def test_planner_sends_unverifiable_xml_back(tmp_path):
    """The compile error is XML feedback for the next attempt, and never a pass."""
    mp = object.__new__(MissionPlanner)
    mp.logger = logging.getLogger("test_promela_compiler")
    mp.max_retries = 2
    mp.ltl = True
    mp.lint_xml = True
    mp.log_directory = str(tmp_path)
    mp.tree_points = None
    mp.gpt = MagicMock()
    mp.pml_gpt = MagicMock()
    mp.promela = PromelaCompiler(schema_actions([SCHEMA]), mp.logger)
    prompts = []

    def generate_xml(prompt, lint):
        prompts.append(prompt)
        return True, bt(f"<Parallel>{sample('s')}</Parallel>")

    mp._generate_xml = generate_xml
    mp._generate_ltl = lambda prompt: ("", "ltl mission { <> s }")

    assert mp.run("Sample the tree.") is None
    assert len(prompts) == 2
    assert "<Parallel> cannot be formally verified" in prompts[1]
