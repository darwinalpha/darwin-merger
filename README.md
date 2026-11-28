# darwin-merger

[English](README.md) · [简体中文](README.cn.md)

An in-memory engine that merges multiple already-cleaned DataFrames into one more trustworthy dataset. It is the business-free core extracted from the `select` stage of darwin-fetch: align rows on a declared key, complement missing rows and columns, reduce evidence within each source lineage, arbitrate across lineages with an explicit policy, and attach a confidence field.

**Status: v0.3 design frozen, implementation in progress.**

## Scope

| In the library | Outside (caller's responsibility) |
|---|---|
| Two-phase merge: intra-source evidence reduction, then inter-source arbitration | Discovering files, reading parquet, time-slice caches |
| Optional `source_id` lineage tags; independent corroboration counting | Loading `selector.json` / `select.d` / `clean.d` |
| Frame weights, per-field per-lineage weight overrides, three conflict policies | Date filtering, trading calendars, symbol normalization |
| Configurable numeric tolerance and value comparator | Writing parquet/manifest/done, CLI, exit codes, scheduling |
| Data + confidence column + serializable report with content fingerprint | Derived fields, formulas, `expect_zero` (excluded by decision) |

Frames carry an optional `source_id`. Frames sharing a lineage are merged first and their internal disagreement downweights that source for the field; frames from distinct lineages are independent witnesses, and at least two are required for a high-confidence consensus. Duplicate rows inside one frame keep the first row and are counted in the report.

## Quick start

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

## Documentation

- [Design document](docs/design.md) — boundaries, evidence semantics, confidence model, API sketch, confirmed decisions.
- [Select-stage code walkthrough](docs/select-stage-code-walkthrough.md) — source-level record of the code being generalized.

Chinese versions: [设计文档](docs/design.cn.md) · [Select 阶段代码梳理](docs/select-stage-code-walkthrough.cn.md).

Python >= 3.10.
