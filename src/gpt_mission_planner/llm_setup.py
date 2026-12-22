"""Startup check that every configured model has its API key.

The planner calls models through LiteLLM, so any provider LiteLLM supports
works: put the model string in the config and the provider's key in `.env`.
Checking the keys when the planner starts gives one clear error instead of a
failure on the first request.
"""

import litellm

from gpt_mission_planner.mission_planner import ModelRoutingConfig


def models_in_use(
    routing: ModelRoutingConfig, ltl: bool, human_review: bool = False
) -> dict[tuple[str, str | None], list[str]]:
    """(model, api_base) -> the planner roles that call it, for this config."""
    uses: dict[tuple[str, str | None], list[str]] = {}

    def add(model: str | None, api_base: str | None, role: str) -> None:
        if model:
            uses.setdefault((model, api_base), []).append(role)

    def add_tier(model, ltl_model, arbiter_model, api_base) -> None:
        add(model, api_base, "mission")
        if ltl:
            add(ltl_model or model, api_base, "ltl")
            if not human_review:
                add(arbiter_model or model, api_base, "arbiter")

    add_tier(routing.model, routing.ltl_model, routing.arbiter_model, routing.api_base)
    if routing.auto_model_toggle:
        local_base = (
            routing.local_api_base
            if routing.local_api_base is not None
            else routing.api_base
        )
        add_tier(
            routing.local_model or routing.model,
            routing.ltl_local_model,
            routing.arbiter_local_model,
            local_base,
        )
    return uses


def missing_keys(model: str, api_base: str | None = None) -> list[str]:
    """Environment variables LiteLLM says `model` needs but cannot find.

    Local servers (hosted_vllm/..., ollama/...) need none.
    """
    try:
        result = litellm.validate_environment(model, api_base=api_base)
    except Exception:
        # unknown to LiteLLM's key table: let the first request report it
        return []
    if result.get("keys_in_environment", True):
        return []
    return list(result.get("missing_keys") or [])


def require_model_credentials(
    routing: ModelRoutingConfig, ltl: bool, human_review: bool = False
) -> None:
    """Fail at startup, not on the first request, when a model has no key."""
    problems: list[str] = []
    for (model, api_base), roles in models_in_use(routing, ltl, human_review).items():
        missing = missing_keys(model, api_base)
        if missing:
            problems.append(
                f"model '{model}' (used for {', '.join(roles)}) is missing "
                f"{', '.join(missing)}"
            )
    if problems:
        raise RuntimeError(
            "Missing API keys: "
            + "; ".join(problems)
            + ". Add the key to .env (or export it), or choose other models in "
            "the config."
        )
