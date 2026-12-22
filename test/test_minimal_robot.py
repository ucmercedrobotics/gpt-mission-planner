"""examples/minimal_robot is what docs/adding_a_robot.md tells people to copy,
so it must keep working: its mission validates, compiles and verifies, and the
planner starts with it and offers its schema and context."""

import asyncio
import shutil
import sys
from pathlib import Path

import yaml
from click.testing import CliRunner
from lxml import etree

from gpt_mission_planner import paths
from gpt_mission_planner.cli import main
from gpt_mission_planner.utils.xml_utils import schema_actions, validate_output

from test_goal_ltl import needs_spin, spin_passes

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "minimal_robot"
SCHEMA = str(EXAMPLE / "schemas" / "minimal_robot.xsd")
MISSION = (EXAMPLE / "mission.xml").read_text()


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def test_config_is_the_default_with_the_robot_keys_changed():
    default = load(paths.DEFAULT_CONFIG)
    example = load(EXAMPLE / "gmp.yaml")
    for key in ("schema_paths", "context_files"):
        assert example["mission"].pop(key) != default["mission"].pop(key)
    # the default is the orchard demo; the example robot has no site
    assert "site" not in example["mission"]
    assert default["mission"].pop("site")["type"] == "orchard"
    assert example == default


def test_mission_matches_the_schema():
    ok, message = validate_output(SCHEMA, MISSION)
    assert ok, message


def test_schema_actions_are_verifiable():
    assert schema_actions([SCHEMA]) == ["MoveTo", "DetectObject", "PickUp", "Place"]


@needs_spin
def test_mission_is_verified(tmp_path):
    """The cup is brought to the table if it is found, and never picked up if not."""
    macros = (
        "#define cup_seen (found == 1)\n"
        "#define pick_up_cup (pick_up_cup.action.actionType == PickUp)\n"
        "#define place_cup_on_table (place_cup_on_table.action.actionType == Place)"
    )
    ltl = (
        "ltl mission { ((<> [] cup_seen) -> <> place_cup_on_table) "
        "&& ((<> [] !cup_seen) -> [] !pick_up_cup) }"
    )
    # the same mission with the two branches swapped picks up a cup that is not there
    root = etree.fromstring(MISSION)
    if_then_else = root.find(".//IfThenElse")
    if_then_else.append(if_then_else[1])  # then-branch moves after the else-branch
    swapped = etree.tostring(root, encoding="unicode")
    assert spin_passes(MISSION, macros, ltl, tmp_path, "a", schema=SCHEMA)
    assert not spin_passes(swapped, macros, ltl, tmp_path, "b", schema=SCHEMA)


def test_planner_starts_with_the_example(tmp_path, monkeypatch):
    """Run from a copy of the folder, as the guide says: the web app offers the
    robot's schema and context, already selected."""
    work = tmp_path / "my_robot"
    shutil.copytree(EXAMPLE, work)
    config = load(work / "gmp.yaml")
    # the network and the verification tools are not what is tested here
    config["fleet"]["enabled"] = False
    config["planner"]["validation"]["ltl_enabled"] = False
    (work / "gmp.yaml").write_text(yaml.safe_dump(config))
    monkeypatch.chdir(work)
    monkeypatch.delenv(paths.CONFIG_ENV_VAR, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: None)
    try:
        result = CliRunner().invoke(main, ["serve"])
        assert result.exit_code == 0, result.output
        server = sys.modules["gpt_mission_planner.server"]
        assert server.CONFIG_PATH == (work / "gmp.yaml").resolve()

        schemas = asyncio.run(server.get_schemas())
        assert "minimal_robot" in schemas["schemas"]
        assert schemas["selected"] == "minimal_robot"

        context = asyncio.run(server.get_context_files())
        assert "context/minimal_robot.txt" in context["files"]
        assert context["selected"] == ["context/minimal_robot.txt"]

        # no site: no map and no site layouts in the web app
        site = asyncio.run(server.get_site())
        assert site == {"type": None, "hasMap": False, "options": [], "selected": None}
    finally:
        # server.py configures itself at import; don't leak it to other tests
        sys.modules.pop("gpt_mission_planner.server", None)
