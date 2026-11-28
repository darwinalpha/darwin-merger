"""Merge output and auditable report."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping

import pandas as pd


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


@dataclass(frozen=True)
class MergeReport:
    """Serializable audit record for one merge call."""

    rows: int
    frame_rows: Mapping[str, int]
    frame_unique_rows: Mapping[str, int]
    duplicates_removed: Mapping[str, int]
    sources: tuple[str, ...]
    lineage_count: Mapping[str, Mapping[str, float]]
    intra_conflicts: Mapping[str, Mapping[str, int]]
    field_source_usage: Mapping[str, Mapping[str, int]]
    conflicts: Mapping[str, Mapping[str, Any]]
    consensus: Mapping[str, int]
    confidence_counts: Mapping[str, int]
    warnings: tuple[str, ...]
    fingerprint: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly nested dictionary."""
        return _jsonable(asdict(self))


@dataclass(frozen=True)
class MergeResult:
    """Merged DataFrame plus its audit report."""

    data: pd.DataFrame
    report: MergeReport
