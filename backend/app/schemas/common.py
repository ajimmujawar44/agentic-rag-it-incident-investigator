"""Shared types for investigation schemas."""

from typing_extensions import TypeAliasType

JsonValue = TypeAliasType(
    "JsonValue",
    str
    | int
    | float
    | bool
    | None
    | list["JsonValue"]
    | dict[str, "JsonValue"],
)
