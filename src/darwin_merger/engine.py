"""Two-phase merge engine with a shared value-resolution primitive."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from typing import Any, Sequence

import pandas as pd

from .comparator import DefaultComparator, ValueComparator, is_missing
from .contract import MergeContract
from .exceptions import MergeDataError, MergeInputError
from .policy import MergePolicy
from .request import MergeRequest
from .results import MergeReport, MergeResult

_CONFIDENCE_ORDER = {"missing": 0, "low": 1, "medium": 2, "high": 3}
_INDEPENDENT = "<independent>"


@dataclass(frozen=True)
class _PreparedFrame:
    order: int
    name: str
    lineage: str
    weight: float
    data: pd.DataFrame


@dataclass(frozen=True)
class _Candidate:
    value: Any
    weight: float
    order: int
    origin: str
    lineage: str
    intra_conflict: bool = False


@dataclass(frozen=True)
class _Cell:
    value: Any
    confidence: str
    chosen_lineage: str | None = None


def _display_lineage(lineage: str) -> str:
    return _INDEPENDENT if lineage.startswith(f"{_INDEPENDENT}:") else lineage


def _hashable_key(values: Sequence[Any]) -> Any:
    try:
        hash(values)
        return values
    except TypeError:
        return tuple(repr(value) for value in values)


def _group_values(
    values: Sequence[Any], comparator: ValueComparator, tolerance: Any
) -> list[list[int]]:
    """Partition candidate indices into groups of values the comparator calls equal."""
    groups: list[list[int]] = []
    for index, value in enumerate(values):
        for group in groups:
            if comparator.equal(value, values[group[0]], tolerance):
                group.append(index)
                break
        else:
            groups.append([index])
    return groups


class MergeEngine:
    """Align cleaned frames, reduce evidence per lineage, then arbitrate across lineages."""

    def merge(self, request: MergeRequest) -> MergeResult:
        """Execute one merge and return the merged data with its audit report."""
        prepared, frame_rows, duplicates, key_counter, warnings = self._prepare_frames(request)
        row_keys = self._align_keys(prepared, request.contract)
        if row_keys.empty:
            raise MergeDataError("no usable rows in the input frames")
        combined = self._join_frames(prepared, row_keys, request.contract)
        comparator = request.policy.comparator or DefaultComparator()

        view = self._reduce_within_lineages(
            combined, request.contract, request.policy, comparator
        )
        cells, stats = self._arbitrate_between_lineages(
            view, combined, len(row_keys), request.contract, request.policy, comparator
        )
        data = self._build_data(cells, row_keys, request)
        report = self._build_report(
            request=request,
            prepared=prepared,
            cells=cells,
            row_keys=row_keys,
            view=view,
            stats=stats,
            frame_rows=frame_rows,
            duplicates=duplicates,
            key_counter=key_counter,
            warnings=warnings,
        )
        return MergeResult(data=data, report=report)

    def _prepare_frames(
        self, request: MergeRequest
    ) -> tuple[list[_PreparedFrame], dict[str, int], dict[str, int], Counter, list[str]]:
        contract = request.contract
        prepared: list[_PreparedFrame] = []
        frame_rows: dict[str, int] = {}
        duplicates: dict[str, int] = {}
        key_counter: Counter = Counter()
        warnings: list[str] = []

        for frame in request.frames:
            missing_keys = [key for key in contract.keys if key not in frame.data.columns]
            if missing_keys:
                raise MergeInputError(
                    f"frame {frame.name!r} is missing key columns: {missing_keys}"
                )
            missing_columns = [
                column for column in contract.columns if column not in frame.data.columns
            ]
            work = frame.data.reset_index(drop=True).copy()
            for column in missing_columns:
                work[column] = pd.NA
            duplicate_mask = work.duplicated(subset=list(contract.keys), keep="first")
            duplicates[frame.name] = int(duplicate_mask.sum())
            clean = work.loc[~duplicate_mask, list(contract.columns)].copy()
            frame_rows[frame.name] = int(len(clean))

            if missing_columns and request.options.warn_on_missing_column:
                warnings.append(
                    f"frame {frame.name!r}: filled missing columns {missing_columns}"
                )
            if clean.empty:
                warnings.append(f"frame {frame.name!r} is empty after deduplication")

            for key_tuple in clean[list(contract.keys)].itertuples(index=False, name=None):
                key_counter[_hashable_key(key_tuple)] += 1

            lineage = (
                frame.source_id
                if frame.source_id is not None
                else f"{_INDEPENDENT}:{frame.name}"
            )
            prepared.append(
                _PreparedFrame(
                    order=len(prepared),
                    name=frame.name,
                    lineage=lineage,
                    weight=frame.weight,
                    data=clean,
                )
            )
        return prepared, frame_rows, duplicates, key_counter, warnings

    def _align_keys(
        self, prepared: Sequence[_PreparedFrame], contract: MergeContract
    ) -> pd.DataFrame:
        """Union of all keys in first-appearance order."""
        frames = [frame.data[list(contract.keys)] for frame in prepared]
        combined = pd.concat(frames, ignore_index=True, sort=False)
        return combined.drop_duplicates(keep="first").reset_index(drop=True)

    def _join_frames(
        self,
        prepared: Sequence[_PreparedFrame],
        row_keys: pd.DataFrame,
        contract: MergeContract,
    ) -> pd.DataFrame:
        parts: list[pd.DataFrame] = []
        for frame in prepared:
            part = frame.data.copy()
            part["_dm_order"] = frame.order
            part["_dm_weight"] = frame.weight
            part["_dm_name"] = frame.name
            part["_dm_lineage"] = frame.lineage
            parts.append(part)
        combined = pd.concat(parts, ignore_index=True, sort=False)
        indexed = row_keys.copy()
        indexed["_dm_row"] = range(len(indexed))
        return combined.merge(indexed, on=list(contract.keys), how="left", sort=False)

    def _reduce_within_lineages(
        self,
        combined: pd.DataFrame,
        contract: MergeContract,
        policy: MergePolicy,
        comparator: ValueComparator,
    ) -> dict[tuple[int, str, str], _Candidate]:
        """Phase 1: one value per (row, field, lineage), tagged with self-consistency."""
        view: dict[tuple[int, str, str], _Candidate] = {}
        for lineage, group in combined.groupby("_dm_lineage", sort=False):
            for row_index, subset in group.groupby("_dm_row", sort=False):
                columns = list(subset.columns)
                value_pos = {name: columns.index(name) for name in contract.value_columns}
                weight_pos = columns.index("_dm_weight")
                order_pos = columns.index("_dm_order")
                name_pos = columns.index("_dm_name")
                records = list(subset.itertuples(index=False, name=None))
                for field in contract.value_columns:
                    field_policy = policy.field_policies.get(field)
                    tolerance = (
                        field_policy.tolerance
                        if field_policy is not None and field_policy.tolerance is not None
                        else policy.tolerance
                    )
                    candidates = [
                        _Candidate(
                            value=record[value_pos[field]],
                            weight=float(record[weight_pos]),
                            order=int(record[order_pos]),
                            origin=str(record[name_pos]),
                            lineage=str(lineage),
                        )
                        for record in records
                        if not is_missing(record[value_pos[field]])
                    ]
                    if not candidates:
                        continue
                    groups = _group_values(
                        [candidate.value for candidate in candidates], comparator, tolerance
                    )
                    best = min(candidates, key=lambda item: (-item.weight, item.order))
                    view[(int(row_index), field, str(lineage))] = _Candidate(
                        value=best.value,
                        weight=best.weight,
                        order=best.order,
                        origin=best.origin,
                        lineage=best.lineage,
                        intra_conflict=len(groups) > 1,
                    )
        return view

    def _arbitrate_between_lineages(
        self,
        view: dict[tuple[int, str, str], _Candidate],
        combined: pd.DataFrame,
        n_rows: int,
        contract: MergeContract,
        policy: MergePolicy,
        comparator: ValueComparator,
    ) -> tuple[dict[tuple[int, str], _Cell], dict[str, Any]]:
        """Phase 2: rank value groups by independent lineage support and effective weight."""
        lineages = sorted(str(value) for value in combined["_dm_lineage"].unique())
        cells: dict[tuple[int, str], _Cell] = {}
        stats: dict[str, Any] = {
            "consensus": Counter(),
            "conflict_count": Counter(),
            "conflict_sources": {},
            "conflict_strategy": {},
            "lineage_max": {},
            "lineage_sum": {},
            "lineage_n": {},
            "usage": {},
            "intra": {},
        }

        for row_index in range(n_rows):
            for field in contract.value_columns:
                field_policy = policy.field_policies.get(field)
                tolerance = (
                    field_policy.tolerance
                    if field_policy is not None and field_policy.tolerance is not None
                    else policy.tolerance
                )
                on_conflict = (
                    field_policy.on_conflict
                    if field_policy is not None and field_policy.on_conflict is not None
                    else policy.on_conflict
                )
                field_weights = field_policy.weights if field_policy is not None else {}

                candidates: list[_Candidate] = []
                for lineage in lineages:
                    base = view.get((row_index, field, lineage))
                    if base is None:
                        continue
                    multiplier = field_weights.get(_display_lineage(base.lineage), 1.0)
                    effective = base.weight * multiplier
                    if base.intra_conflict:
                        effective *= policy.intra_penalty
                    candidates.append(
                        _Candidate(
                            value=base.value,
                            weight=effective,
                            order=base.order,
                            origin=base.origin,
                            lineage=lineage,
                            intra_conflict=base.intra_conflict,
                        )
                    )

                if not candidates:
                    cells[(row_index, field)] = _Cell(pd.NA, "missing")
                    continue

                groups = _group_values(
                    [candidate.value for candidate in candidates], comparator, tolerance
                )
                ranked: list[dict[str, Any]] = []
                for group in groups:
                    members = [candidates[index] for index in group]
                    best = min(members, key=lambda item: (-item.weight, item.order))
                    ranked.append(
                        {
                            "sum": sum(member.weight for member in members),
                            "best": best,
                            "members": members,
                            "lineages": {member.lineage for member in members},
                        }
                    )
                ranked.sort(
                    key=lambda item: (
                        -item["sum"],
                        -item["best"].weight,
                        item["best"].order,
                    )
                )
                winner = ranked[0]
                inter_conflict = len(groups) > 1
                tie = len(ranked) > 1 and (
                    ranked[0]["sum"],
                    ranked[0]["best"].weight,
                    ranked[0]["best"].order,
                ) == (
                    ranked[1]["sum"],
                    ranked[1]["best"].weight,
                    ranked[1]["best"].order,
                )
                support = len(winner["lineages"])
                has_intra = any(member.intra_conflict for member in winner["members"])
                lineage_total = len({candidate.lineage for candidate in candidates})

                stats["lineage_max"][field] = max(
                    stats["lineage_max"].get(field, 0), lineage_total
                )
                stats["lineage_sum"][field] = stats["lineage_sum"].get(field, 0) + lineage_total
                stats["lineage_n"][field] = stats["lineage_n"].get(field, 0) + 1

                if inter_conflict:
                    stats["conflict_count"][field] += 1
                    stats["conflict_sources"].setdefault(field, set()).update(
                        candidate.lineage for candidate in candidates
                    )
                    stats["conflict_strategy"][field] = on_conflict
                elif support >= policy.min_lineages_for_consensus:
                    stats["consensus"][field] += 1

                if inter_conflict and on_conflict == "null_if_conflict":
                    cells[(row_index, field)] = _Cell(pd.NA, "missing")
                    continue

                if inter_conflict or has_intra or tie:
                    confidence = "low"
                elif support >= policy.min_lineages_for_consensus:
                    confidence = "high"
                else:
                    confidence = "medium"
                chosen = winner["best"]
                cells[(row_index, field)] = _Cell(chosen.value, confidence, chosen.lineage)
                stats["usage"].setdefault(field, Counter())[chosen.lineage] += 1

        for (row_index, field, lineage), candidate in view.items():
            if candidate.intra_conflict:
                stats["intra"].setdefault(field, Counter())[lineage] += 1
        return cells, stats

    def _build_data(
        self, cells: dict[tuple[int, str], _Cell], row_keys: pd.DataFrame, request: MergeRequest
    ) -> pd.DataFrame:
        contract = request.contract
        confidence_column = request.options.confidence_column
        records: list[dict[str, Any]] = []
        for row_index in range(len(row_keys)):
            record: dict[str, Any] = {
                key: row_keys.iloc[row_index][key] for key in contract.keys
            }
            confidences: list[str] = []
            for field in contract.value_columns:
                cell = cells[(row_index, field)]
                record[field] = cell.value
                confidences.append(cell.confidence)
            if confidence_column is not None:
                record[confidence_column] = (
                    min(confidences, key=lambda item: _CONFIDENCE_ORDER[item])
                    if confidences
                    else "missing"
                )
            records.append(record)

        columns = list(contract.columns)
        if confidence_column is not None:
            columns.append(confidence_column)
        data = pd.DataFrame.from_records(records, columns=columns)
        if request.options.sort_by_keys:
            data = data.sort_values(list(contract.keys), kind="stable")
        return data.reset_index(drop=True)

    def _fingerprint(self, prepared: Sequence[_PreparedFrame], request: MergeRequest) -> str:
        policy = request.policy
        config = {
            "contract": {
                "name": request.contract.name,
                "keys": list(request.contract.keys),
                "columns": list(request.contract.columns),
            },
            "policy": {
                "on_conflict": policy.on_conflict,
                "tolerance": [policy.tolerance.abs, policy.tolerance.rel],
                "comparator": type(policy.comparator or DefaultComparator()).__name__,
                "intra_penalty": policy.intra_penalty,
                "min_lineages_for_consensus": policy.min_lineages_for_consensus,
                "field_policies": {
                    name: {
                        "weights": dict(item.weights),
                        "tolerance": (
                            [item.tolerance.abs, item.tolerance.rel]
                            if item.tolerance is not None
                            else None
                        ),
                        "on_conflict": item.on_conflict,
                    }
                    for name, item in policy.field_policies.items()
                },
            },
            "options": {
                "confidence_column": request.options.confidence_column,
                "warn_on_missing_column": request.options.warn_on_missing_column,
                "sort_by_keys": request.options.sort_by_keys,
            },
        }
        digest = hashlib.sha256()
        config_bytes = json.dumps(
            config, sort_keys=True, ensure_ascii=False, default=str
        ).encode("utf-8")
        digest.update(config_bytes)
        contributions = []
        for frame in prepared:
            content = frame.data.sort_values(
                list(request.contract.keys), kind="stable"
            ).to_csv(index=False, na_rep="", float_format="%.17g")
            contributions.append((frame.lineage, frame.name, frame.weight, content))
        for lineage, name, weight, content in sorted(
            contributions, key=lambda item: (item[0], item[1], item[2])
        ):
            digest.update(f"\n--{lineage}|{name}|{weight}--\n".encode("utf-8"))
            digest.update(content.encode("utf-8"))
        return digest.hexdigest()

    def _build_report(
        self,
        request: MergeRequest,
        prepared: Sequence[_PreparedFrame],
        cells: dict[tuple[int, str], _Cell],
        row_keys: pd.DataFrame,
        view: dict[tuple[int, str, str], _Candidate],
        stats: dict[str, Any],
        frame_rows: dict[str, int],
        duplicates: dict[str, int],
        key_counter: Counter,
        warnings: list[str],
    ) -> MergeReport:
        contract = request.contract
        frame_unique_rows = {
            frame.name: sum(
                1
                for key_tuple in frame.data[list(contract.keys)].itertuples(
                    index=False, name=None
                )
                if key_counter[_hashable_key(key_tuple)] == 1
            )
            for frame in prepared
        }
        lineage_count = {
            field: {
                "max": stats["lineage_max"].get(field, 0),
                "average": (
                    stats["lineage_sum"].get(field, 0) / stats["lineage_n"][field]
                    if stats["lineage_n"].get(field)
                    else 0.0
                ),
            }
            for field in contract.value_columns
        }
        intra_conflicts: dict[str, dict[str, int]] = {}
        for field, counter in stats["intra"].items():
            for lineage, count in counter.items():
                intra_conflicts.setdefault(_display_lineage(lineage), {})[field] = count
        field_source_usage = {
            field: {
                _display_lineage(lineage): count
                for lineage, count in counter.items()
            }
            for field, counter in stats["usage"].items()
        }
        conflicts = {
            field: {
                "count": stats["conflict_count"][field],
                "sources": sorted(
                    _display_lineage(lineage)
                    for lineage in stats["conflict_sources"].get(field, set())
                ),
                "strategy": stats["conflict_strategy"].get(field),
                "kind": "inter",
            }
            for field in stats["conflict_count"]
        }
        row_confidences = [
            min(
                (cells[(index, field)].confidence for field in contract.value_columns),
                key=lambda item: _CONFIDENCE_ORDER[item],
                default="missing",
            )
            for index in range(len(row_keys))
        ]
        confidence_counts = Counter(row_confidences)
        row_warnings = list(warnings)
        total_conflicts = sum(stats["conflict_count"].values())
        total_intra = sum(sum(counter.values()) for counter in stats["intra"].values())
        if total_conflicts:
            row_warnings.append(f"{total_conflicts} inter-source conflict cells")
        if total_intra:
            row_warnings.append(f"{total_intra} intra-source conflict cells")

        sources = sorted(
            {_display_lineage(frame.lineage) for frame in prepared},
            key=lambda item: (item == _INDEPENDENT, item),
        )
        return MergeReport(
            rows=len(row_confidences),
            frame_rows=frame_rows,
            frame_unique_rows=frame_unique_rows,
            duplicates_removed=duplicates,
            sources=tuple(sources),
            lineage_count=lineage_count,
            intra_conflicts=intra_conflicts,
            field_source_usage=field_source_usage,
            conflicts=conflicts,
            consensus=dict(stats["consensus"]),
            confidence_counts={
                name: confidence_counts.get(name, 0) for name in _CONFIDENCE_ORDER
            },
            warnings=tuple(row_warnings),
            fingerprint=self._fingerprint(prepared, request),
        )
