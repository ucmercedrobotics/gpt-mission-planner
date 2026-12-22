"""planner.generation.system_prompt: a packaged prompt by name, or a .j2 file
by path, such as the paper prompts in experiments/."""

import logging
from pathlib import Path

import pytest

from gpt_mission_planner import paths
from gpt_mission_planner.context import load_template
from gpt_mission_planner.gpt_interface import LLMInterface

REPO = Path(__file__).resolve().parents[1]
PAPER_PROMPTS = sorted((REPO / "experiments" / "system_prompts").glob("*.j2"))
VARIABLES = {
    "schemas": [{"path": "schemas/robot.xsd", "content": "<xs:schema/>"}],
    "context_files": ["The robot is in a house."],
}


def test_default_prompt_is_used_without_the_key():
    assert paths.resolve_system_prompt(None, paths.DEFAULT_CONFIG) == "default"
    interface = LLMInterface(logging.getLogger("test"), "", "openai/gpt-4o")
    assert interface.context_template == "default"


@pytest.mark.parametrize("prompt", PAPER_PROMPTS, ids=lambda p: p.stem)
def test_paper_prompt_by_path_includes_the_packaged_parts(prompt, monkeypatch):
    """As experiments/README.md says: a path from the repository root. The paper
    prompts include schemas.j2 and context_files.j2, which stay packaged."""
    monkeypatch.chdir(REPO)
    value = f"experiments/system_prompts/{prompt.name}"
    text = load_template(paths.resolve_system_prompt(value, "gmp.yaml"), VARIABLES)
    assert "This schema is located at path: schemas/robot.xsd" in text
    assert "The robot is in a house." in text


def test_prompt_path_is_resolved_against_the_config_folder(tmp_path, monkeypatch):
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "mine.j2").write_text(
        'Plan missions.\n{% include "schemas.j2" %}'
    )
    monkeypatch.chdir(REPO)
    resolved = paths.resolve_system_prompt("prompts/mine.j2", tmp_path / "gmp.yaml")
    assert resolved == str(tmp_path / "prompts" / "mine.j2")
    assert "schemas/robot.xsd" in load_template(resolved, VARIABLES)


def test_unknown_prompt_stops_at_startup(tmp_path):
    with pytest.raises(RuntimeError, match="no packaged prompt 'iros_2027'"):
        paths.resolve_system_prompt("iros_2027", tmp_path / "gmp.yaml")
    with pytest.raises(RuntimeError, match="missing.j2 not found"):
        paths.resolve_system_prompt("missing.j2", tmp_path / "gmp.yaml")
