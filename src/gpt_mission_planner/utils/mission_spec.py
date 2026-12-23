"""The verified goal spec that a single-robot mission carries in frame 2.

Shared by the web app and the CLI, so both send the robot the same payload.
"""

import hashlib
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# `<task>.action.actionType` in an LTL macro names a goal task of the mission
_GOAL_TASK_RE = re.compile(r"\b([A-Za-z_]\w*)\.action\.actionType\b")


def mission_spec_payload(mission_id: str, macros: str, ltl: str) -> dict[str, Any]:
    """The verified goal spec, as the robot receives it under frame 2's `mission`."""
    macros, ltl = macros.strip(), ltl.strip()
    return {
        "mission_id": mission_id,
        "ltl_macros": macros,
        "ltl": ltl,
        "goal_tasks": list(dict.fromkeys(_GOAL_TASK_RE.findall(macros))),
        "ltl_sha256": hashlib.sha256(f"{macros}\n{ltl}".encode("utf-8")).hexdigest(),
    }


def planner_mission_payload(mp: Any, mission_id: str) -> dict[str, Any] | None:
    """The spec of the planner's last verified run, or None without LTL."""
    spec = getattr(mp, "mission_spec", None)
    if not spec:
        return None
    return mission_spec_payload(mission_id, spec["ltl_macros"], spec["ltl"])


def write_mission_spec(pml_path: Path, mission: dict[str, Any]) -> None:
    """Save the spec as `<macros>\\n<ltl>`, so that a resend sends the same one."""
    pml_path.write_text(
        f"{mission['ltl_macros']}\n{mission['ltl']}\n", encoding="utf-8"
    )


def read_mission_spec(pml_path: Path) -> tuple[str, str] | None:
    """(macros, ltl) from a saved `<id>_ltl.pml`, or None if there is none."""
    if not pml_path.exists():
        return None
    lines = pml_path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.lstrip().startswith("ltl "):
            return "\n".join(lines[:i]), "\n".join(lines[i:])
    logger.warning("No ltl formula in %s; sending without a spec.", pml_path)
    return None


def frame2_payload(
    site_payload: dict[str, Any] | None, mission: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Frame 2: the site's payload, plus the goal spec under `mission` when there is one.

    Without a site, frame 2 is still sent when there is a spec, as
    `{"mission": ...}`. Never mutates `site_payload`, which is also saved to disk.
    """
    if mission is None:
        return site_payload
    return {**(site_payload or {}), "mission": mission}
