"""run() must stop after max_retries, including when the plan fails the schema check."""

import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "app"))

from mission_planner import MissionPlanner  # noqa: E402


def make_planner(max_retries: int) -> MissionPlanner:
    mp = object.__new__(MissionPlanner)
    mp.logger = logging.getLogger("test_retry_cap")
    mp.max_retries = max_retries
    mp.ltl = False
    mp.lint_xml = True
    mp.gpt = MagicMock()
    return mp


def test_schema_failures_count_against_retries():
    mp = make_planner(max_retries=3)
    calls = []

    def always_invalid(prompt, ltl, lint):
        calls.append(prompt)
        if len(calls) > 10:
            # Without the cap this loop never ends. Raising sends run() into its
            # exception branch, which does count retries, so the test fails on
            # the call count below instead of hanging.
            raise RuntimeError("retry loop did not stop")
        return False, "Element 'FlyToTheMoon': This element is not expected.", 0

    mp._generate_xml = always_invalid

    assert mp.run("Visit Tree 1 and Tree 4.") is None
    assert len(calls) == 3
    # validator error is fed back as the next prompt
    assert calls[1].startswith("Element 'FlyToTheMoon'")
