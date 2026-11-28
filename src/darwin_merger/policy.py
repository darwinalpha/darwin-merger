"""Merge policies: global conflict handling plus per-field overrides."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .comparator import Tolerance, ValueComparator
from .exceptions import MergeConfigError

CONFLICT_POLICIES = frozenset(
    {"take_priority", "take_priority_and_flag", "null_if_conflict"}
)


def _weight(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise MergeConfigError(f"{field} must be a number, got {value!r}") from exc
    if not math.isfinite(number) or number < 0:
        raise MergeConfigError(f"{field} must be finite and non-negative, got {value!r}")
    return number


@dataclass(frozen=True)
class FieldPolicy:
    """Per-column overrides composed on top of the global merge policy."""

    weights: Mapping[str, float] = field(default_factory=dict)
    tolerance: Tolerance | None = None
    on_conflict: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.weights, Mapping):
            raise MergeConfigError("FieldPolicy.weights must be a mapping")
        normalized = {}
        for lineage, weight in self.weights.items():
            if not isinstance(lineage, str) or not lineage:
                raise MergeConfigError(f"invalid lineage key in weights: {lineage!r}")
            normalized[lineage] = _weight(weight, f"weights[{lineage!r}]")
        object.__setattr__(self, "weights", MappingProxyType(normalized))
        if self.tolerance is not None and not isinstance(self.tolerance, Tolerance):
            raise MergeConfigError("FieldPolicy.tolerance must be a Tolerance instance")
        if self.on_conflict is not None and self.on_conflict not in CONFLICT_POLICIES:
            raise MergeConfigError(
                f"unknown conflict policy {self.on_conflict!r}; "
                f"expected one of {sorted(CONFLICT_POLICIES)}"
            )


@dataclass(frozen=True)
class MergePolicy:
    """Conflict strategy, comparator, tolerance and lineage reliability settings."""

    on_conflict: str = "take_priority_and_flag"
    tolerance: Tolerance = field(default_factory=Tolerance)
    comparator: ValueComparator | None = None
    field_policies: Mapping[str, FieldPolicy] = field(default_factory=dict)
    intra_penalty: float = 0.5
    min_lineages_for_consensus: int = 2

    def __post_init__(self) -> None:
        if self.on_conflict not in CONFLICT_POLICIES:
            raise MergeConfigError(
                f"unknown conflict policy {self.on_conflict!r}; "
                f"expected one of {sorted(CONFLICT_POLICIES)}"
            )
        if not isinstance(self.tolerance, Tolerance):
            raise MergeConfigError("policy.tolerance must be a Tolerance instance")
        if self.comparator is not None and not callable(
            getattr(self.comparator, "equal", None)
        ):
            raise MergeConfigError("comparator must provide an equal(a, b, tolerance) method")
        if not isinstance(self.field_policies, Mapping):
            raise MergeConfigError("field_policies must be a mapping")
        for name, policy in self.field_policies.items():
            if not isinstance(name, str) or not name:
                raise MergeConfigError(f"invalid field policy column name: {name!r}")
            if not isinstance(policy, FieldPolicy):
                raise MergeConfigError(f"field policy for {name!r} must be a FieldPolicy")
        object.__setattr__(self, "field_policies", MappingProxyType(dict(self.field_policies)))
        object.__setattr__(
            self, "intra_penalty", _weight(self.intra_penalty, "intra_penalty")
        )
        if not 0 < self.intra_penalty <= 1:
            raise MergeConfigError("intra_penalty must be in (0, 1]")
        if (
            not isinstance(self.min_lineages_for_consensus, int)
            or isinstance(self.min_lineages_for_consensus, bool)
            or self.min_lineages_for_consensus < 2
        ):
            raise MergeConfigError("min_lineages_for_consensus must be an integer >= 2")
