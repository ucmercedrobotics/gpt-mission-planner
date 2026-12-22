"""Bring-your-own keys: the default config and the startup key check."""

import logging

import pytest
import yaml
from click.testing import CliRunner

from gpt_mission_planner import paths
from gpt_mission_planner.cli import main
from gpt_mission_planner.gpt_interface import LLMInterface
from gpt_mission_planner.llm_setup import models_in_use, require_model_credentials
from gpt_mission_planner.mission_planner import ModelRoutingConfig

logger = logging.getLogger(__name__)

KEY_VARS = ["OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """No real keys and no stray gmp.yaml/.env from the developer's machine."""
    for var in KEY_VARS + [paths.CONFIG_ENV_VAR]:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_path)


def routing(**overrides) -> ModelRoutingConfig:
    cfg = {"mode": "online", "online_model": "openai/gpt-6.2-sol"}
    cfg.update(overrides)
    return ModelRoutingConfig.from_config(cfg, {}, logger)


def load(path) -> dict:
    with open(path) as handle:
        return yaml.safe_load(handle)


def default_routing(**overrides) -> ModelRoutingConfig:
    """The default config's routing, with some keys changed as a gmp.yaml would."""
    cfg = load(paths.DEFAULT_CONFIG)["llm"]
    cfg["routing"].update(overrides)
    return ModelRoutingConfig.from_config(cfg["routing"], cfg["endpoints"], logger)


# --- the setups the README describes ----------------------------------------


def test_default_needs_openai_and_anthropic_keys(monkeypatch):
    """OpenAI for the mission, Anthropic for LTL and the arbiter, as in v1.0."""
    route = default_routing()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    with pytest.raises(RuntimeError) as err:
        require_model_credentials(route, ltl=True)
    assert "ANTHROPIC_API_KEY" in str(err.value)
    assert "OPENAI_API_KEY" not in str(err.value)
    # with verification off, only the OpenAI key is needed
    require_model_credentials(route, ltl=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    require_model_credentials(route, ltl=True)


def test_one_provider_for_everything_needs_one_key(monkeypatch):
    route = default_routing(
        ltl={"online_model": None, "offline_model": None},
        arbiter={"online_model": None, "offline_model": None},
    )
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    require_model_credentials(route, ltl=True)


def test_local_models_need_no_key():
    route = default_routing(mode="offline")
    assert route.model == "hosted_vllm/openai/gpt-oss-120b"
    require_model_credentials(route, ltl=True)


def test_other_providers_name_their_key(monkeypatch):
    route = routing(online_model="openrouter/anthropic/claude-opus-5-5")
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY"):
        require_model_credentials(route, ltl=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    require_model_credentials(route, ltl=False)


# --- startup key check ------------------------------------------------------


def test_roles_per_model():
    uses = models_in_use(
        routing(ltl={"online_model": "anthropic/claude-opus-5-5"}), ltl=True
    )
    assert uses[("openai/gpt-6.2-sol", None)] == ["mission", "arbiter"]
    assert uses[("anthropic/claude-opus-5-5", None)] == ["ltl"]
    # human review replaces the arbiter; without LTL only the mission model runs
    assert models_in_use(routing(), ltl=True, human_review=True) == {
        ("openai/gpt-6.2-sol", None): ["mission", "ltl"]
    }
    assert list(models_in_use(routing(), ltl=False).values()) == [["mission"]]


def test_local_server_needs_no_key():
    route = ModelRoutingConfig.from_config(
        {"mode": "offline", "online_model": "x", "offline_model": "hosted_vllm/m"},
        {"offline_api_base": "http://localhost:8000/v1"},
        logger,
    )
    require_model_credentials(route, ltl=True)


def test_run_and_serve_refuse_without_key_in_one_line(tmp_path, monkeypatch):
    config = load(paths.DEFAULT_CONFIG)
    # without SPIN/Spot the tools check would answer first
    config["planner"]["validation"]["ltl_enabled"] = False
    (tmp_path / "gmp.yaml").write_text(yaml.safe_dump(config))
    # if the check wrongly passed, fail here instead of serving forever
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: pytest.fail("server started"))
    for command in (["run"], ["serve"]):
        result = CliRunner().invoke(main, command, input="")
        assert result.exit_code != 0
        assert "OPENAI_API_KEY" in result.output
        assert "Traceback" not in result.output


def test_serve_reads_env_file_in_working_directory(tmp_path, monkeypatch):
    """Keys in ./.env pass the startup check, also when the package is installed."""
    import sys

    config = load(paths.DEFAULT_CONFIG)
    config["planner"]["validation"]["ltl_enabled"] = False
    config["fleet"]["enabled"] = False
    (tmp_path / "gmp.yaml").write_text(yaml.safe_dump(config))
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-test\n")
    started = []
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: started.append(True))
    try:
        result = CliRunner().invoke(main, ["serve"])
    finally:
        # server.py configures itself at import; don't leak it to other tests
        sys.modules.pop("gpt_mission_planner.server", None)
    assert result.exit_code == 0, result.output
    assert started


# --- config lookup ----------------------------------------------------------


def test_config_lookup_order(tmp_path, monkeypatch):
    assert paths.config_path() == paths.DEFAULT_CONFIG
    (tmp_path / "gmp.yaml").write_text("{}")
    assert paths.config_path() == tmp_path / "gmp.yaml"
    other = tmp_path / "other.yaml"
    other.write_text("{}")
    monkeypatch.setenv(paths.CONFIG_ENV_VAR, str(other))
    assert paths.config_path() == other
    assert paths.config_path(str(tmp_path / "gmp.yaml")) == tmp_path / "gmp.yaml"


def test_gmp_yaml_anywhere_finds_packaged_farm_polygons(tmp_path):
    """A gmp.yaml outside the package still reaches the shipped farm polygons."""
    found = paths.resolve_path("farm_polygons/reza_medium.yaml", tmp_path / "gmp.yaml")
    assert found == paths.CONFIG_DIR / "farm_polygons" / "reza_medium.yaml"


# --- provider-specific parameters -------------------------------------------


@pytest.mark.parametrize(
    "model, native_anthropic",
    [
        ("anthropic/claude-opus-5-5", True),
        ("claude-opus-5-5", True),
        ("openrouter/anthropic/claude-opus-5-5", False),
        ("openrouter/openrouter/free", False),
    ],
)
def test_anthropic_params_only_for_anthropic_api(model, native_anthropic):
    llm = LLMInterface(logger, "", model, context_template="fleet_allocator")
    assert ("thinking" in llm.reasoning_params) is native_anthropic
    assert ("reasoning_effort" in llm.reasoning_params) is not native_anthropic
