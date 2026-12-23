"""The example missions the README and docs/orchard.md show must stay valid
against the default robot's schema."""

from pathlib import Path

import pytest

from gpt_mission_planner.paths import resolve_path
from gpt_mission_planner.utils.xml_utils import validate_output

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
MISSIONS = sorted(
    [
        *(EXAMPLES / "quick_start").glob("*.xml"),
        *(EXAMPLES / "orchard_demo").glob("*.xml"),
    ]
)


def test_there_are_example_missions():
    assert MISSIONS


@pytest.mark.parametrize("mission", MISSIONS, ids=lambda p: p.name)
def test_example_mission_is_valid(mission: Path):
    schema = resolve_path("schemas/amiga_btcpp.xsd")
    ok, message = validate_output(str(schema), mission.read_text())
    assert ok, message
