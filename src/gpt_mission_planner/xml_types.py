from enum import Enum


class AttributeTags(str, Enum):
    SchemaLocation = "schema_location"


class ConditionalTags(str, Enum):
    AssertTrue = "AssertTrue"
    CheckValue = "CheckValue"


class ControlTags(str, Enum):
    Fallback = "Fallback"
    Sequence = "Sequence"
    ReactiveSequence = "ReactiveSequence"
    RetryUntilSuccessful = "RetryUntilSuccessful"
    IfThenElse = "IfThenElse"


class DecoratorTags(str, Enum):
    AlwaysSuccess = "AlwaysSuccess"
