"""Value equality: missing-value handling, numeric tolerance and strict fallback."""

from __future__ import annotations

import math
import numbers
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np
import pandas as pd

from .exceptions import MergeConfigError


def _non_negative_number(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise MergeConfigError(f"{field} must be a number, got {value!r}") from exc
    if not math.isfinite(number) or number < 0:
        raise MergeConfigError(f"{field} must be finite and non-negative, got {value!r}")
    return number


@dataclass(frozen=True)
class Tolerance:
    """Absolute and relative thresholds used when comparing numeric values."""

    abs: float = 0.01
    rel: float = 1e-4

    def __post_init__(self) -> None:
        object.__setattr__(self, "abs", _non_negative_number(self.abs, "Tolerance.abs"))
        object.__setattr__(self, "rel", _non_negative_number(self.rel, "Tolerance.rel"))


class ValueComparator(Protocol):
    """Strategy for deciding whether two cell values are the same."""

    def equal(self, a: Any, b: Any, tolerance: Tolerance) -> bool:
        """Return True when ``a`` and ``b`` should be treated as equal."""
        ...


def is_missing(value: Any) -> bool:
    """Return True for None, pandas/numpy missing scalars, but not for arrays."""
    if value is None:
        return True
    try:
        result = pd.isna(value)
    except Exception:
        return False
    if isinstance(result, (bool, np.bool_)):
        return bool(result)
    return False


class DefaultComparator:
    """Comparator treating numbers with tolerance and everything else strictly."""

    def equal(self, a: Any, b: Any, tolerance: Tolerance) -> bool:
        """Compare two values; missing values only match other missing values."""
        a_missing, b_missing = is_missing(a), is_missing(b)
        if a_missing or b_missing:
            return a_missing and b_missing
        if isinstance(a, bool) or isinstance(b, bool):
            return isinstance(a, bool) and isinstance(b, bool) and a == b
        if isinstance(a, numbers.Number) and isinstance(b, numbers.Number):
            fa, fb = float(a), float(b)
            if not (math.isfinite(fa) and math.isfinite(fb)):
                return fa == fb
            diff = abs(fa - fb)
            if diff <= tolerance.abs:
                return True
            scale = max(abs(fa), abs(fb))
            return scale > 0 and diff / scale <= tolerance.rel
        try:
            return bool(a == b)
        except Exception:
            return False
