"""Input frame: one cleaned DataFrame, its priority and its evidence lineage."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import pandas as pd

from .exceptions import MergeConfigError, MergeInputError


@dataclass(frozen=True)
class InputFrame:
    """A cleaned DataFrame with a priority weight and an optional lineage tag."""

    name: str
    data: pd.DataFrame
    weight: float = 1.0
    source_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise MergeConfigError("frame name must be a non-empty string")
        if not isinstance(self.data, pd.DataFrame):
            raise MergeInputError(f"frame {self.name!r} data must be a pandas DataFrame")
        try:
            weight = float(self.weight)
        except (TypeError, ValueError) as exc:
            raise MergeConfigError(f"frame {self.name!r} weight must be a number") from exc
        if not math.isfinite(weight) or weight < 0:
            raise MergeConfigError(
                f"frame {self.name!r} weight must be finite and non-negative"
            )
        object.__setattr__(self, "weight", weight)
        source_id: Any = self.source_id
        if source_id is not None:
            if not isinstance(source_id, str) or not source_id.strip():
                raise MergeConfigError(
                    f"frame {self.name!r} source_id must be a non-empty string or None"
                )
            source_id = source_id.strip()
        object.__setattr__(self, "source_id", source_id)
