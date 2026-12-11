from enum import Enum


class AttributeTags(str, Enum):
    SchemaLocation = "schema_location"


class ConditionalTags(str, Enum):
    AssertTrue = "AssertTrue"
    CheckValue = "CheckValue"


class ControlTags(str, Enum):
    BehaviorTree = "BehaviorTree"
    Fallback = "Fallback"
    Sequence = "Sequence"
    Parallel = "Parallel"
    Inverter = "Inverter"
    ReactiveSequence = "ReactiveSequence"
    RetryUntilSuccessful = "RetryUntilSuccessful"
