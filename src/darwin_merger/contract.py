"""Merge contract: the row key and output column set."""

from __future__ import annotations

from dataclasses import dataclass

from .exceptions import MergeConfigError

RESERVED_PREFIX = "_dm_"


def _as_names(value: object, field: str) -> tuple[str, ...]:
    if isinstance(value, str) or not hasattr(value, "__iter__"):
        raise MergeConfigError(f"{field} must be a sequence of column names")
    names = tuple(value)
    for name in names:
        if not isinstance(name, str) or not name:
            raise MergeConfigError(f"{field} contains an invalid column name: {name!r}")
        if name.startswith(RESERVED_PREFIX):
            raise MergeConfigError(
                f"{field} column {name!r} uses reserved prefix {RESERVED_PREFIX!r}"
            )
    return names


@dataclass(frozen=True)
class MergeContract:
    """Declares the compound row key and the ordered set of output columns."""

    name: str
    keys: tuple[str, ...]
    columns: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "keys", _as_names(self.keys, "keys"))
        object.__setattr__(self, "columns", _as_names(self.columns, "columns"))
        if not isinstance(self.name, str) or not self.name:
            raise MergeConfigError("contract name must be a non-empty string")
        if not self.keys:
            raise MergeConfigError("contract keys must not be empty")
        if len(set(self.keys)) != len(self.keys):
            raise MergeConfigError("contract keys contain duplicates")
        if len(set(self.columns)) != len(self.columns):
            raise MergeConfigError("contract columns contain duplicates")
        unknown = [key for key in self.keys if key not in self.columns]
        if unknown:
            raise MergeConfigError(f"keys not present in columns: {unknown}")

    @property
    def value_columns(self) -> tuple[str, ...]:
        """Columns that are arbitrated rather than used as row keys."""
        return tuple(column for column in self.columns if column not in self.keys)
