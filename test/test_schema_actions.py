"""The action pool that SPIN models comes from each schema's ActionGroup."""

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "app"))

from app.utils.xml_utils import schema_actions  # noqa: E402
from promela_compiler import PromelaCompiler  # noqa: E402


def xsd(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / f"{name}.xsd"
    path.write_text(
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
        + body
        + "</xs:schema>"
    )
    return str(path)


def action_group(*names: str, commented: str = "") -> str:
    elements = "".join(f'<xs:element name="{n}" type="t"/>' for n in names)
    if commented:
        elements += f'<!-- <xs:element name="{commented}" type="t"/> -->'
    return f'<xs:group name="ActionGroup"><xs:choice>{elements}</xs:choice></xs:group>'


def test_reads_actions_and_skips_commented_ones(tmp_path):
    path = xsd(tmp_path, "a", action_group("MoveTo", "Sample", commented="Detect"))
    assert schema_actions([path]) == ["MoveTo", "Sample"]


def test_union_of_schemas_without_duplicates(tmp_path):
    a = xsd(tmp_path, "a", action_group("MoveTo", "Sample"))
    b = xsd(tmp_path, "b", action_group("MoveTo", "Grasp"))
    assert schema_actions([a, b]) == ["MoveTo", "Sample", "Grasp"]


def test_ignores_other_groups(tmp_path):
    conditions = (
        '<xs:group name="ConditionGroup"><xs:choice>'
        '<xs:element name="CheckValue" type="t"/></xs:choice></xs:group>'
    )
    path = xsd(tmp_path, "a", action_group("MoveTo") + conditions)
    assert schema_actions([path]) == ["MoveTo"]


def test_schema_without_action_group_is_refused(tmp_path):
    path = xsd(tmp_path, "old", '<xs:element name="TaskTemplate"/>')
    with pytest.raises(ValueError, match="ActionGroup"):
        schema_actions([path])


def test_real_schema_has_its_actions():
    actions = schema_actions([str(REPO_ROOT / "schemas/amiga_btcpp.xsd")])
    assert {"MoveToTreeID", "SampleLeaf", "MeasureCO2", "SowRow"} <= set(actions)
    assert "DetectObject" not in actions  # commented out in the schema


def test_compiler_mtype_is_the_schema_actions():
    compiler = PromelaCompiler(["MoveTo", "Sample"], None)
    assert compiler.get_promela_template().startswith("mtype = { MoveTo, Sample };")


def test_planner_follows_the_robot_schema():
    """One robot online: SPIN's actions and the LTL agent follow its schema."""
    import logging
    from unittest.mock import MagicMock

    from mission_planner import MissionPlanner

    mp = object.__new__(MissionPlanner)
    mp.logger = logging.getLogger("test")
    mp.schema_paths = ["schemas/other.xsd"]
    mp.context_files, mp.context_vars = [], None
    mp.ltl = True
    mp.gpt, mp.pml_gpt = MagicMock(), MagicMock()

    amiga = str(REPO_ROOT / "schemas/amiga_btcpp.xsd")
    mp.set_schema_paths([amiga])

    assert "MeasureCO2" in mp.promela.actions
    args = mp.pml_gpt.init_promela_context.call_args.args
    assert args[0] == [amiga]
    assert "MeasureCO2" in args[1]  # the LTL agent's mtype list
