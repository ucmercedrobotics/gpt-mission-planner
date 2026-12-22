"""The action pool that SPIN models comes from each schema's ActionGroup."""

from pathlib import Path

import pytest


from gpt_mission_planner.fleet.schema_index import SCHEMAS_DIR  # noqa: E402
from gpt_mission_planner.utils.xml_utils import schema_actions  # noqa: E402


def xsd(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / f"{name}.xsd"
    path.write_text(
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">'
        + body
        + "</xs:schema>"
    )
    return str(path)


def action_group(*names: str) -> str:
    elements = "".join(f'<xs:element name="{n}" type="t"/>' for n in names)
    return f'<xs:group name="ActionGroup"><xs:choice>{elements}</xs:choice></xs:group>'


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
    actions = schema_actions([str(SCHEMAS_DIR / "amiga_btcpp.xsd")])
    assert {"MoveToTreeID", "SampleLeaf", "MeasureCO2", "SowRow"} <= set(actions)
    assert "DetectObject" not in actions  # commented out in the schema


def test_planner_follows_the_robot_schema():
    """One robot online: SPIN's actions and the LTL agent follow its schema."""
    import logging
    from unittest.mock import MagicMock

    from gpt_mission_planner.mission_planner import MissionPlanner

    mp = object.__new__(MissionPlanner)
    mp.logger = logging.getLogger("test")
    mp.schema_paths = ["schemas/other.xsd"]
    mp.context_files, mp.context_vars = [], None
    mp.ltl = True
    mp.gpt, mp.pml_gpt = MagicMock(), MagicMock()

    amiga = str(SCHEMAS_DIR / "amiga_btcpp.xsd")
    mp.set_schema_paths([amiga])

    assert "MeasureCO2" in mp.promela.actions
    args = mp.pml_gpt.init_context.call_args.args
    assert args[0] == [amiga]
    assert "MeasureCO2" in args[3]["promela_template"]  # the LTL agent's mtype list
