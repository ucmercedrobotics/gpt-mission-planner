"""Natural-language mission planning for robots, with formal verification.

An LLM turns a mission request into a BehaviorTree.CPP XML plan, the plan is
validated against the robot's XSD, and (optionally) checked against an LTL
specification with SPOT and SPIN before it is sent to the robot.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("gpt-mission-planner")
except PackageNotFoundError:  # running from a source tree without installing
    __version__ = "0.0.0"
