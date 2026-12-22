"""Splitting one mission across the robots that are online.

The LLM owns the decision -- it sees the roster and the action pool each robot
supports, and returns a JSON assignment. A site plugin may replace the request
with one that describes the site (the orchard's adds its rows, aisles and a
precomputed balanced split) and add rules of its own; see
`gpt_mission_planner.sites.base.Site.allocation_prompt`.
"""

import json
import logging
import re
from typing import Any, Optional

from pydantic import ValidationError

from gpt_mission_planner.context import load_template
from gpt_mission_planner.fleet.models import AllocationPlan, Assignment
from gpt_mission_planner.fleet.registry import RobotRecord
from gpt_mission_planner.sites.base import Site
from gpt_mission_planner.utils.log_utils import block

DEFAULT_ALLOCATION_RETRIES = 3


def robot_roster(robots: list[RobotRecord]) -> list[dict[str, Any]]:
    """Roster rows for the prompt: identity and capability, not addressing.

    Host/port are deliberately withheld -- the model has no use for them and
    routing keys on robot_id anyway.
    """
    return [
        {
            "robot_id": r.robot_id,
            "name": r.name or r.robot_id,
            "schema": r.schema_name,
            "actions": list(r.actions),
            "status": r.status,
            "battery_pct": r.battery_pct,
            "position": r.position,
        }
        for r in robots
    ]


def _extract_json(text: Optional[str]) -> dict[str, Any]:
    """Pull a JSON object out of a model response, fenced or bare."""
    if not text:
        raise ValueError("Empty response from the allocation model.")

    fenced = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.DOTALL)
    candidate = fenced.group(1) if fenced else text

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        # Fall back to the outermost braces, which survives a model that wrote
        # a sentence before or after the object.
        start, end = candidate.find("{"), candidate.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("No JSON object found in the allocation response.")
        parsed = json.loads(candidate[start : end + 1])

    if not isinstance(parsed, dict):
        raise ValueError("Allocation response was not a JSON object.")
    return parsed


class FleetAllocator:
    def __init__(
        self, logger: logging.Logger, max_retries: int = DEFAULT_ALLOCATION_RETRIES
    ) -> None:
        self.logger = logger
        self.max_retries = max_retries

    def allocate(
        self,
        gpt: Any,
        mission_text: str,
        robots: list[RobotRecord],
        site: Optional[Site] = None,
    ) -> AllocationPlan:
        """Ask the model to divide `mission_text` across `robots`.

        `gpt` must be a session dedicated to allocation (see the
        `fleet_allocator` system prompt), never the mission session: that one's
        system prompt demands XML, and models answer in XML even when this turn
        asks for JSON.
        """
        if not robots:
            return AllocationPlan(
                assignments=[],
                unassigned_reason="No robots are online and eligible for work.",
            )

        if len(robots) == 1:
            # Nothing to divide. Skipping the round trip is both faster and
            # strictly more reliable than asking the model to agree.
            only = robots[0]
            self.logger.info(
                "Single eligible robot (%s); assigning the whole mission to it.",
                only.robot_id,
            )
            plan = AllocationPlan(
                assignments=[
                    Assignment(
                        robot_id=only.robot_id,
                        sub_mission=mission_text,
                        rationale="Only one robot is online, so it takes the whole mission.",
                    )
                ]
            )
            if site is not None:
                # lets the site fill in its defaults for the whole-site share
                site.check_allocation(plan)
            return plan

        roster = robot_roster(robots)
        valid_ids = {r.robot_id for r in robots}

        prompt = site.allocation_prompt(mission_text, roster) if site else None
        if prompt is None:
            prompt = load_template(
                "fleet_split",
                {
                    "mission": mission_text,
                    "robots": roster,
                    "robot_count": len(robots),
                },
            )

        last_error = "Allocation was never attempted."
        for attempt in range(self.max_retries):
            response = gpt.ask_gpt(prompt, True)
            try:
                plan = AllocationPlan.model_validate(_extract_json(response))
                self._check_plan(plan, valid_ids, site)
            except (ValueError, ValidationError) as exc:
                last_error = str(exc)
                self.logger.warning(
                    block(
                        f"Allocation attempt {attempt + 1}/{self.max_retries} rejected",
                        last_error,
                    )
                )
                # Same feedback loop the XML path uses: hand the error back and
                # let the model correct itself.
                prompt = (
                    "Your allocation was rejected: "
                    f"{last_error}\n\nReturn only corrected JSON in the required format."
                )
                continue

            for assignment in plan.assignments:
                self.logger.info(
                    "Allocated to %s: %s", assignment.robot_id, assignment.sub_mission
                )
            return plan

        raise RuntimeError(
            f"Could not get a usable allocation after {self.max_retries} attempts: {last_error}"
        )

    def _check_plan(
        self, plan: AllocationPlan, valid_ids: set[str], site: Optional[Site] = None
    ) -> None:
        if not plan.assignments:
            if plan.unassigned_reason:
                return
            raise ValueError(
                "No assignments were produced and no unassigned_reason was given."
            )

        seen_robots: set[str] = set()
        for assignment in plan.assignments:
            if assignment.robot_id not in valid_ids:
                raise ValueError(
                    f"Unknown robot_id '{assignment.robot_id}'. "
                    f"Valid ids: {', '.join(sorted(valid_ids))}."
                )
            if assignment.robot_id in seen_robots:
                raise ValueError(
                    f"Robot '{assignment.robot_id}' appears in more than one assignment; "
                    "give each robot exactly one."
                )
            seen_robots.add(assignment.robot_id)

        if site is not None:
            site.check_allocation(plan)
