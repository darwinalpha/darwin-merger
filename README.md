# darwin-merger

[English](https://github.com/darwinalpha/darwin-merger/blob/main/README.md) · [简体中文](https://github.com/darwinalpha/darwin-merger/blob/main/README.cn.md)

An in-memory engine that merges multiple already-cleaned DataFrames into one more trustworthy dataset. It is the business-free core extracted from the `select` stage of darwin-fetch: align rows on a declared key, complement missing rows and columns, reduce evidence within each source lineage, arbitrate across lineages with an explicit policy, and attach a confidence field.

- **Pure in-memory merge** — no file discovery, parquet I/O, CLI or scheduling
- **Lineage-aware** — optional `source_id` tags distinguish independent witnesses from repeated evidence
- **Auditable** — every merge returns a serializable report with conflicts, source usage and a content fingerprint
- **Deterministic** — keys and columns are ordered by the contract; frame order breaks ties
- **Zero business logic** — no date filtering, symbol normalization or derived fields

Python >= 3.10. The hard dependency is `pandas`.

```bash
pip install darwin-merger              # core
pip install 'darwin-merger[test]'      # with pytest
```

Status: the v0.3 design is frozen; the published 0.1.x package implements the merge core described here.

---

## 1. Scope

| In the library | Outside (caller's responsibility) |
| --- | --- |
| Two-phase merge: intra-lineage evidence reduction, then inter-lineage arbitration | Discovering files, reading parquet, time-slice caches |
| Optional `source_id` lineage tags; independent corroboration counting | Loading `selector.json` / `select.d` / `clean.d` |
| Frame weights, per-field per-lineage weight overrides, three conflict policies | Date filtering, trading calendars, symbol normalization |
| Configurable numeric tolerance and value comparator | Writing parquet/manifest/done, CLI, exit codes, scheduling |
| Data + confidence column + serializable report with content fingerprint | Derived fields, formulas, `expect_zero` (excluded by decision) |

Frames carry an optional `source_id`. Frames sharing a lineage are merged first and their internal disagreement downweights that source for the field; frames from distinct lineages are independent witnesses, and at least two are required for a high-confidence consensus. Duplicate rows inside one frame keep the first row and are counted in the report.

---

## 2. Quick start

```python
import pandas as pd
from darwin_merger import (
    MergeEngine, MergeRequest, MergeContract, InputFrame,
    MergePolicy, FieldPolicy, Tolerance, MergeOptions,
)

contract = MergeContract(
    name="stk_ohlcv",
    keys=("symbol", "trade_date"),
    columns=("symbol", "trade_date", "close", "volume"),
)

a = pd.DataFrame({"symbol": ["A"], "trade_date": ["2026-01-02"], "close": [10.0], "volume": [100]})
b = pd.DataFrame({"symbol": ["A"], "trade_date": ["2026-01-02"], "close": [10.01], "volume": [120]})
c = pd.DataFrame({"symbol": ["A"], "trade_date": ["2026-01-02"], "close": [9.8], "volume": [110]})

result = MergeEngine().merge(MergeRequest(
    frames=[
        InputFrame("tushare_a", a, weight=1.0, source_id="tushare"),
        InputFrame("tushare_b", b, weight=0.9, source_id="tushare"),
        InputFrame("baostock_a", c, weight=0.8, source_id="baostock"),
    ],
    contract=contract,
    policy=MergePolicy(
        on_conflict="take_priority_and_flag",
        tolerance=Tolerance(abs=0.01, rel=1e-4),
        field_policies={"volume": FieldPolicy(weights={"baostock": 1.2})},
    ),
    options=MergeOptions(confidence_column="_confidence"),
))

df = result.data          # contract.columns + "_confidence"
report = result.report.to_dict()
```

---

## 3. Core contracts

| Object | Responsibility |
| --- | --- |
| `MergeContract` | Ordered `keys` and `columns`; keys must be part of columns; `_dm_` prefix is reserved |
| `InputFrame` | A cleaned DataFrame with `name`, `weight` and optional `source_id` lineage tag |
| `MergeRequest` | `frames`, `contract`, optional `policy` and `options`; frame names must be unique |
| `MergePolicy` | Conflict strategy, tolerance, comparator, field overrides, intra-source penalty, consensus threshold |
| `MergeOptions` | Confidence column, missing-column warnings and key sorting |
| `MergeResult` | `data` (DataFrame) + `report` (`MergeReport`) |
| `MergeEngine` | `merge(request) -> MergeResult` |

`MergeError`, `MergeConfigError`, `MergeInputError` and `MergeDataError` are typed failures: a bad contract or policy is a config error, a bad frame is an input error, and no usable rows is a data error.

Output columns are exactly `contract.columns` followed by the confidence column (default `_confidence`). Rows are the union of all key values in first-appearance order unless `sort_by_keys=True` (the default). Columns missing from a frame are filled with `pd.NA` and recorded in `report.warnings`.

---

## 4. Merge semantics

The engine runs two phases:

1. **Within a lineage** — for each `(row, field, source_id)`, values are grouped by the comparator. If one lineage disagrees with itself, the highest-weight value wins but the candidate is marked `intra_conflict` and its effective weight is multiplied by `intra_penalty` (default `0.5`).
2. **Across lineages** — values are grouped again. Each group is ranked by the sum of effective weights, then by the best member's weight, then by frame order. Every distinct lineage in the winning group counts as independent support.

If `source_id` is omitted, each frame becomes its own independent lineage; otherwise all frames with the same tag are treated as repeated evidence from one source.

`FieldPolicy` overrides apply per value column:

```python
from darwin_merger import FieldPolicy, MergePolicy, Tolerance

policy = MergePolicy(
    on_conflict="take_priority_and_flag",
    tolerance=Tolerance(abs=0.01, rel=1e-4),
    intra_penalty=0.5,
    min_lineages_for_consensus=2,
    field_policies={
        "volume": FieldPolicy(
            weights={"baostock": 1.2},        # multiply that lineage's weight
            tolerance=Tolerance(abs=0.5),     # field-specific equality threshold
            on_conflict="null_if_conflict",   # field-specific strategy
        ),
    },
)
```

Conflict strategies:

| `on_conflict` | Result |
| --- | --- |
| `take_priority` | Keep the winner |
| `take_priority_and_flag` | Keep the winner and record the conflict in the report |
| `null_if_conflict` | Replace the conflicting value with `pd.NA` |

Confidence per cell:

| Confidence | Meaning |
| --- | --- |
| `high` | No conflict and support from at least `min_lineages_for_consensus` lineages |
| `medium` | No conflict but fewer lineages |
| `low` | Inter-lineage conflict, intra-lineage disagreement or an exact tie |
| `missing` | No candidate value or `null_if_conflict` |

The row-level confidence column is the minimum across all value columns.

---

## 5. Audit report

`result.report.to_dict()` is JSON-friendly and contains:

- `rows`, `frame_rows`, `frame_unique_rows`, `duplicates_removed`
- `sources`, `lineage_count`, `field_source_usage`
- `intra_conflicts`, `conflicts` (count, sources, strategy, kind)
- `consensus`, `confidence_counts`, `warnings`
- `fingerprint`: a SHA-256 digest of the contract, policy, options and frame contents, stable across runs for identical input

The report makes a merge reproducible and explainable without re-reading the source frames.

---

## 6. Documentation and examples

- [Design document](docs/design.md) — boundaries, evidence semantics, confidence model and confirmed decisions
- [Select-stage code walkthrough](docs/select-stage-code-walkthrough.md) — source-level record of the code being generalized
- [Examples](examples/README.md) — six runnable scripts that need no file I/O or network

| Example | What it shows |
| --- | --- |
| `01_quick_start.py` | The README snippet: two lineages, tolerance and a field weight override |
| `02_complement_columns.py` | Union of rows and `pd.NA` filling for missing columns |
| `03_conflict_policies.py` | Same conflict under three `on_conflict` strategies |
| `04_lineage_weights.py` | `source_id`, `FieldPolicy` weights and intra-source penalty |
| `05_duplicates_and_audit.py` | Duplicate removal and the audit report fields |
| `06_custom_comparator.py` | A custom `ValueComparator` for case-insensitive strings |

---

## 7. Tests

```bash
uv run --extra test python -m pytest -q
# or: python -m pytest -q
```

The suite covers merge semantics, edge cases, validation, the README snippet, executed examples and bilingual documentation contracts.

---

## 8. License

MIT. See [LICENSE](LICENSE).
