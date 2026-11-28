"""Request and options value objects."""

from __future__ import annotations

from dataclasses import dataclass, field

from .contract import MergeContract
from .exceptions import MergeConfigError
from .frame import InputFrame
from .policy import MergePolicy


@dataclass(frozen=True)
class MergeOptions:
    """Output-shaping options that do not change value arbitration."""

    confidence_column: str | None = "_confidence"
    warn_on_missing_column: bool = True
    sort_by_keys: bool = True

    def __post_init__(self) -> None:
        if self.confidence_column is not None and (
            not isinstance(self.confidence_column, str) or not self.confidence_column
        ):
            raise MergeConfigError(
                "confidence_column must be a non-empty string or None"
            )


@dataclass(frozen=True)
class MergeRequest:
    """All inputs and policies needed for one merge call."""

    frames: tuple[InputFrame, ...]
    contract: MergeContract
    policy: MergePolicy = field(default_factory=MergePolicy)
    options: MergeOptions = field(default_factory=MergeOptions)

    def __post_init__(self) -> None:
        object.__setattr__(self, "frames", tuple(self.frames))
        if not self.frames:
            raise MergeConfigError("at least one input frame is required")
        if not isinstance(self.contract, MergeContract):
            raise MergeConfigError("contract must be a MergeContract")
        if not isinstance(self.policy, MergePolicy):
            raise MergeConfigError("policy must be a MergePolicy")
        if not isinstance(self.options, MergeOptions):
            raise MergeConfigError("options must be a MergeOptions")

        names = [frame.name for frame in self.frames]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise MergeConfigError(f"duplicate frame names: {duplicates}")

        confidence_column = self.options.confidence_column
        if confidence_column and confidence_column in self.contract.columns:
            raise MergeConfigError(
                f"confidence column {confidence_column!r} collides with contract columns"
            )
        unknown_fields = [
            name
            for name in self.policy.field_policies
            if name not in self.contract.value_columns
        ]
        if unknown_fields:
            raise MergeConfigError(f"field policies target unknown columns: {unknown_fields}")
