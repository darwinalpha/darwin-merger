# darwin-merger Design Document (v0.3)

[English](design.md) · [简体中文](design.cn.md)

> Status: v0.3, decisions confirmed by the user. This document is the implementation contract.
> v0.3 restores a **lightweight source concept** as an evidence-lineage label and per-field weight overrides; it does **not** restore the old two-stage pipeline as two independent implementations.

---

## 1. Positioning

darwin-merger is a **pure, in-memory merge engine**. It takes N already-cleaned DataFrames, aligns them on a declared row key, and produces one more trustworthy dataset: missing rows and columns are complemented and each value is arbitrated under explicit policies. The result carries a confidence field and an audit report.

One-sentence responsibility: **N cleaned frames (weighted, lineage-tagged) → align rows/columns → intra-source evidence reduction → inter-source arbitration → one dataset + confidence + report**.

It is the generalized, business-free core of the `select` stage's Step 2 (`intra_merge`) and Step 3 (`cross_merge`) in darwin-fetch. It is not a replacement for the whole `select` stage.

### 1.1 Design goals

| Goal | Meaning |
|---|---|
| Correctness | Explicit row keys and policies; deterministic tie-breaks; every reported statistic has a real writer. |
| Trust is explicit | Frame weights, per-field overrides, conflict policy and comparator are injected, not hard-coded. |
| Independence is explicit | `source_id` records evidence lineage; agreement from one lineage is never counted as independent corroboration. |
| No business logic | No `clean_type`, trade date, symbol, trading calendar or tick size in the core. |
| In-memory and deterministic | Accepts DataFrames, returns a DataFrame plus a serializable report; same inputs + policy → same output and fingerprint. |
| Minimal surface | One engine, a handful of value objects, one comparator protocol; no plugin system, no config loader, no CLI. |

### 1.2 Non-goals (explicitly out of scope)

- Reading parquet or any file format; file discovery; freshness checks; time-slice caching.
- Loading `selector.json` / `select.d` / `clean.d` or any configuration file; the caller constructs value objects.
- Date filtering, trade-calendar reasoning, symbol normalization — all cleaning happens before merge.
- Derived fields, formulas, `expect_zero`, lag/t-1 resolution (`derive.py` / `formula.py`); excluded by decision.
- Writing parquet/manifest/done, idempotence, breakpoints, CLI, exit codes, batch scheduling.
- Iterative truth discovery, Dempster–Shafer evidence theory, automatic lineage inference. The input DataFrames contain no provenance chain; `source_id` is declared by the caller.
- Cross-field consistency constraints. The unit of arbitration is one cell (row × field).

---

## 2. Boundary mapping from the existing code

| Existing logic | Treatment |
|---|---|
| `stages/intra_merge.py`: per-source outer join and `consistent/has_null/inconsistent` tagging | **Migrated as phase 1**, generalized: grouping is driven by caller-declared `source_id`, and the produced status is a reliability signal rather than a hard trust filter. |
| `stages/intra_merge.py`: `drop_duplicates(keep="first")` | **Retained as a fixed rule**: duplicate rows inside one input frame keep the first row; counts go to the report. No strategy knob. |
| `stages/cross_merge.py`: outer join on key, priority pick, consensus/conflict, usage statistics | **Migrated as phase 2** and generalized: priority becomes effective weight (frame × field × intra penalty); comparator and conflict policy are injected. |
| `stages/cross_merge.py`: trusted-candidate filter based on `intra_status` | **Replaced by weight penalty**: an intra-source conflict downweights that source's effective weight for the field; the value is not discarded. |
| `utils/values.py::values_equal` | **Migrated as a configurable comparator**; its numeric tolerance is retained as the default `Tolerance`. |
| `stages/normalize.py`: column alignment | **Kept as minimal precondition alignment** (declared-but-absent columns → NA); no dtype conversion. |
| `stages/derive.py`, `stages/formula.py` | **Not migrated** (user decision). |
| `config.py`, `settings.py`, `select.d`, `selector.json` | **Not migrated**; the caller builds the value objects. |
| `selector.py`: write paths, mtime fingerprints, done/manifest | **Not migrated**; the report exposes a content-based fingerprint for the caller's manifest. |
| `select.py`, batch scripts, wrapper, CLI actions | **Not migrated**. |

### 2.1 Why the two phases are kept, but not as two implementations

A source (e.g. `tushare`) may produce several frames (time slices or split outputs). Two different kinds of evidence exist:

1. **Intra-source**: does this source agree with itself? Disagreement is a *reliability* signal about the source.
2. **Inter-source**: do independent lineages agree? Agreement is a *corroboration* signal about the fact.

Collapsing them into one undifferentiated `conflict` counter loses the independence information: N frames from one upstream feed are still one independent witness. However, the *mechanics* are nearly identical — align on keys, align columns, collect non-null candidates per cell, group equal values, choose a winner. v0.3 therefore uses **one merge primitive called twice** (once per lineage group, once across lineage views), with different evidence interpretation, rather than maintaining two separate algorithms.

---

## 3. Architecture

```mermaid
flowchart LR
    subgraph Upper["Caller (darwin-fetch / other apps)"]
        A1["Load files, build InputFrame(data, weight, source_id)<br/>+ MergeContract + policy"]
        A2["Persist data / report (manifest), CLI, scheduling"]
    end
    subgraph Lib["darwin-merger (this library)"]
        B1["MergeRequest"]
        B2["Validator<br/>keys, columns, weights, names, policy"]
        B3["Aligner<br/>dedupe rows, fill columns, outer join"]
        B4["Phase 1: IntraSource<br/>per source_id consistency + reliability"]
        B5["Phase 2: InterSource<br/>lineage count + weighted arbitration"]
        B6["Confidence + Report<br/>flags, stats, content fingerprint"]
    end
    A1 --> B1 --> B2 --> B3 --> B4 --> B5 --> B6
    B6 -->|"MergeResult (data + report)"| A2
```

### 3.1 Layering

1. **Value objects** — `MergeContract`, `InputFrame`, `Tolerance`, `FieldPolicy`, `MergePolicy`, `MergeOptions`, `MergeRequest`, `MergeReport`, `MergeResult`, exceptions: immutable, no IO, no global state.
2. **Comparator** — `ValueComparator` protocol plus `DefaultComparator` for missing values, numeric tolerance and strict equality otherwise.
3. **Engine** — `MergeEngine.merge(request)`: validate → align → phase 1 → phase 2 → annotate confidence → build report. No filesystem writes.

No middleware registry, loader or hooks; a custom comparator is injected as a single object.

---

## 4. Data flow

```mermaid
sequenceDiagram
    participant U as Caller
    participant E as MergeEngine
    participant V as Validator
    participant A as Aligner
    participant I as IntraSource
    participant X as InterSource

    U->>E: merge(MergeRequest)
    E->>V: validate contract, frames, weights, policy
    V-->>E: ordered frames
    E->>A: dedupe rows, fill columns, outer join on keys
    loop each source_id group (phase 1)
        I->>I: collect non-null candidates per cell
        I->>I: group equal values via comparator
        I->>I: status = consistent / intra_conflict / has_null / missing
        I->>I: pick highest-weight value, record reliability penalty
    end
    loop each cell across source views (phase 2)
        X->>X: candidates = one value per source_id + effective weight
        X->>X: count independent lineages supporting each value group
        X->>X: consensus (>= 2 lineages) / single_lineage / inter_conflict
        X->>X: apply conflict policy, record cell confidence
    end
    X-->>E: chosen values + per-cell confidence
    E->>E: row confidence = weakest cell; build report + fingerprint
    E-->>U: MergeResult(data, report)
```

---

## 5. Core concepts

### 5.1 MergeContract

- `name`: diagnostic label only.
- `keys: tuple[str, ...]`: compound row key; **must be non-empty**. Without a row key there is no "same row". In darwin-fetch this maps to `list(contract.sort.keys())`.
- `columns: tuple[str, ...]`: output value columns in order; keys must be a subset.
- No `clean_type`, date, symbol or source field.

### 5.2 Input frames and lineage

`frames: tuple[InputFrame, ...]`, where `InputFrame` has:

- `name: str` — unique non-empty label used in provenance and warnings;
- `data: pd.DataFrame` — already cleaned;
- `weight: float` — **larger means more trusted**; finite and non-negative; ties are broken by input order (stable);
- `source_id: str | None` — optional evidence-lineage tag; `None` means this frame forms its own lineage.

Rules:

- every frame must contain all key columns: missing key → `MergeInputError`;
- duplicate `name` → `MergeConfigError`;
- frames with the same `source_id` are grouped for phase 1; frames with different `source_id` (or `None`) are independent witnesses in phase 2;
- `source_id` is a caller declaration, not inferred from `name` or column contents;
- duplicate rows **inside one frame** are reduced to the first row and counted per frame in the report (`duplicates_removed`). No strategy knob — duplicate rows are unimportant by decision.

### 5.3 MergePolicy

```
MergePolicy
  on_conflict: take_priority | take_priority_and_flag | null_if_conflict
  tolerance: Tolerance(abs=0.01, rel=1e-4)   # legacy-compatible default
  comparator: ValueComparator | None = None  # None = DefaultComparator
  field_policies: Mapping[str, FieldPolicy] = {}
  intra_penalty: float = 0.5                 # weight factor when a source self-contradicts
  min_lineages_for_consensus: int = 2
```

- `take_priority`: keep the highest-effective-weight value; no conflict warning.
- `take_priority_and_flag` (default): keep the value, record the conflict in the report and mark the affected cells `low`.
- `null_if_conflict`: write NA for a conflicting cell and mark it `missing`.

`FieldPolicy` provides per-field overrides:

```
FieldPolicy
  weights: Mapping[str, float] = {}  # source_id -> multiplier on that source's frame weight
  tolerance: Tolerance | None = None # overrides the global tolerance for this field
  on_conflict: str | None = None     # overrides the global conflict policy for this field
```

Effective weight of a candidate in phase 2:

```
effective = frame.weight * field.weights.get(source_id, 1.0) * (intra_penalty if source self-contradicted else 1.0)
```

A single multiplier applied to every frame of a field would not change their relative rank, so the override is keyed by `source_id`. This makes per-file priority and per-field domain authority composable: for example, `FieldPolicy(weights={"baostock": 1.2})` raises baostock's priority only for `volume`. Frames with `source_id=None` are keyed as `<independent>` and all share that override.

### 5.4 ValueComparator and tolerance

```
class ValueComparator(Protocol):
    def equal(self, a: Any, b: Any, tolerance: Tolerance) -> bool: ...
```

`DefaultComparator`:

- both missing → equal; one missing → not equal;
- both numeric (excluding `bool`) → equal when `abs(a-b) <= tolerance.abs` or `abs(a-b)/max(|a|,|b|) <= tolerance.rel`;
- otherwise strict equality (`a == b`), exceptions treated as not equal.

The default `Tolerance(abs=0.01, rel=1e-4)` deliberately matches the legacy `values_equal` behaviour (the user allowed a default tolerance). It is a global default, overridable per field. The A-share tick interpretation is **not** encoded — these are just absolute and relative thresholds.

### 5.5 MergeOptions

- `confidence_column: str | None = "_confidence"` — name of the appended confidence column; `None` disables it. Must not collide with `contract.columns`.
- `warn_on_missing_column: bool = True` — declared non-key columns absent from a frame are filled with NA; the warning can be silenced.
- `sort_by_keys: bool = True` — deterministic output ordering; `False` preserves the outer-join order.

### 5.6 Evidence semantics

| Situation | Interpretation | Effect |
|---|---|---|
| Multiple frames with the same `source_id` agree | One lineage confirms itself | `consistent`; **no** consensus credit; confidence at most `medium` |
| Multiple frames with the same `source_id` disagree | Source is unreliable for that field | `intra_conflict`; effective weight × `intra_penalty`; value kept |
| Frames with different `source_id` agree | Independent corroboration | `consensus`; confidence `high` when ≥ `min_lineages_for_consensus` |
| Frames with different `source_id` disagree | Real cross-source conflict | `inter_conflict`; arbitrated by effective weight and conflict policy |
| Only one lineage has a value | Uncorroborated | `single_lineage`; confidence `medium` |

Value groups are ranked by `(-sum_of_effective_weights, -best_single_effective_weight, first_input_order)`. Summing per value means two independent low-weight witnesses can outrank one high-weight witness, which is the intended meaning of corroboration. Ties fall back to input order and are reported as low confidence.

### 5.7 Confidence

Per cell, during phase 2:

| Cell confidence | Condition |
|---|---|
| `high` | ≥ `min_lineages_for_consensus` independent lineages agree on the chosen value, no cross-source conflict, and the chosen source had no intra-source conflict. |
| `medium` | Exactly one lineage has a value, **or** agreement came from multiple frames of a single lineage. |
| `low` | Cross-source conflict resolved by keeping a value, an intra-source conflict on the chosen source, or a tie-break. |
| `missing` | No non-null candidate, or conflict resolved by `null_if_conflict`. |

Row confidence is the **weakest** cell confidence in the row (`missing < low < medium < high`). Values are never discarded solely because they are `low`; the confidence column and report carry the flag. This implements the user's rule "low-confidence values may be used, but must be marked".

### 5.8 Report and result

`MergeReport` (`to_dict()` for serialization):

- `rows`, `frame_rows`, `frame_unique_rows` (keys present in only one frame);
- `duplicates_removed`: per-frame count of duplicate rows dropped;
- `sources`: distinct `source_id` values seen (including `None`, rendered as `"<independent>"`);
- `lineage_count`: `{field: {"max": n, "average": f}}` — independent lineages per cell;
- `intra_conflicts`: `{source_id: {field: count}}`;
- `field_source_usage`: `{field: {source_id: chosen_rows}}`;
- `conflicts`: `{field: {count, sources, strategy, kind}}` where `kind` is `intra` or `inter`;
- `consensus`: `{field: rows}`;
- `confidence_counts`: row-level counts by `high/medium/low/missing`;
- `warnings`: missing columns filled, conflicts, empty frames;
- `fingerprint`: SHA-256 over key-sorted frame contents plus canonical contract/policy/options; independent of paths and write time.

`MergeResult = { data: DataFrame, report: MergeReport }`. Data columns = `contract.columns` + the confidence column (when enabled). No status field: success returns a result, failure raises. An empty result from non-empty inputs is a `MergeDataError`.

### 5.9 Exceptions

`MergeError` → `MergeConfigError` (contract/policy invalid), `MergeInputError` (missing key, bad frame), `MergeDataError` (no usable rows). No exit codes.

---

## 6. Merge semantics in detail

1. Validate contract, frames, weights, field policies and options.
2. For each frame: drop duplicate rows by key (keep first), count them; fill declared-but-absent value columns with NA; project to `contract.columns`.
3. Outer-join all frames on keys → row union (never an intersection). Skip empty frames with a warning.
4. **Phase 1 — per lineage**: group frames by `source_id` (`None` → one group per frame). For each (row, field), collect non-null candidates. Group them by the comparator. If every non-null value is equal → `consistent`; otherwise → `intra_conflict`, record the reliability signal and pick the highest-weight value. Cells with no non-null value → `has_null` or `missing`. Emit one source-view value per (row, field).
5. **Phase 2 — across lineages**: for each (row, field), collect one candidate per source view, weighted by `frame.weight × field.weights[source_id] × (intra_penalty if flagged)`. Group equal values, count supporting distinct lineages, rank groups, choose a winner under the conflict policy, and compute cell confidence.
6. Row confidence = weakest cell confidence; append the confidence column.
7. Project to `contract.columns` (+ confidence column); sort by keys if requested; reset index.

Missing keys or all-empty inputs are errors; extra columns in input frames are ignored; dtype conversion is not performed.

---

## 7. Public API sketch

```python
from darwin_merger import (
    MergeEngine, MergeRequest, MergeContract, InputFrame,
    MergePolicy, FieldPolicy, Tolerance, MergeOptions,
    MergeResult, MergeReport, ValueComparator, DefaultComparator,
    MergeError,
)

contract = MergeContract(
    name="stk_ohlcv",
    keys=("symbol", "trade_date"),
    columns=("symbol", "trade_date", "close", "volume"),
)

result = MergeEngine().merge(MergeRequest(
    frames=[
        InputFrame("tushare_a", df_a, weight=1.0, source_id="tushare"),
        InputFrame("tushare_b", df_b, weight=0.9, source_id="tushare"),
        InputFrame("baostock_a", df_c, weight=0.8, source_id="baostock"),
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

Module layout (v0.3): `contract.py`, `frame.py`, `policy.py`, `request.py`, `comparator.py`, `results.py`, `exceptions.py`, `engine.py`, `__init__.py`. Public functions and classes carry docstrings; internals stay private.

---

## 8. Correctness and performance

| Existing issue | New-library approach |
|---|---|
| silent `drop_duplicates(keep="first")` | fixed rule with a per-frame count in the report |
| source-level `intra_status` used as a hard trust filter | retained as a reliability signal that downweights, not discards |
| one-frame-per-source assumption | `source_id` declares lineage; multiple frames per source are supported explicitly |
| no notion of independent corroboration | consensus requires ≥ `min_lineages_for_consensus` distinct `source_id`s |
| no per-field authority | `FieldPolicy.weights[source_id]` composes with frame weight |
| hidden A-share tick tolerance | explicit `Tolerance`, default `abs=0.01, rel=1e-4`, overridable globally and per field |
| low-confidence values silently used | confidence column + report flags, value retained |
| mtime-based fingerprints | content-based fingerprint over key-sorted frames and canonical config |
| statistics with no writers | every report field is written by a specific step |

v0.3 uses a per-field/per-row resolution loop for semantic clarity. Target scale is tens of thousands of rows × a handful of frames and fields. Vectorization is deferred until a measured need appears.

---

## 9. Test strategy

Tests are fast and independent; no darwin-fetch fixtures.

1. **Comparator** (unit): NA handling, bool vs number, abs/rel boundaries, strict strings, exception safety.
2. **Validation** (unit): empty keys, key not in columns, duplicate frame names, missing key column, non-finite weight, confidence column collision, bad field policy.
3. **Alignment** (unit): duplicate rows kept first and counted, missing declared column filled with NA, extra columns ignored, empty frame skipped.
4. **Phase 1** (unit): same-lineage agreement is `consistent` but not consensus; same-lineage disagreement is `intra_conflict` and applies the weight penalty; `None` source_id forms independent lineages.
5. **Phase 2** (unit): weight priority, per-field weight override, stable tie-break, lineage-count rule for consensus, all three conflict policies, confidence levels.
6. **Engine end-to-end** (golden): complementary rows and columns → expected data + report; row-confidence aggregation; determinism across frame reordering with distinct weights; fingerprint stability under row reordering; fingerprint change on policy change.
7. **Error paths** (unit): no frames, all frames empty, invalid policy, missing key.
8. **Docs/example** (smoke): the README snippet runs as-is.

---

## 10. Migration roadmap

1. Freeze value objects, comparator protocol, exceptions; write tests 1/2/7.
2. Implement alignment and outer join; write test 3.
3. Implement phase 1 (intra-source) and phase 2 (inter-source) sharing the resolution primitive; write tests 4/5.
4. Wire the engine, report and fingerprint; write test 6 and the example.
5. Add `README.md` / `README.cn.md`, `pyproject.toml`, bilingual docs, publishable package skeleton. Persistence and CLI stay in darwin-fetch.

---

## 11. Confirmed decisions (v0.3)

1. `derive.py` / `formula.py` **excluded**; the library merges only.
2. Duplicate rows inside one frame are unimportant → keep first, count only.
3. A **default numeric tolerance is allowed**; `Tolerance(abs=0.01, rel=1e-4)` preserves legacy behaviour and is overridable globally and per field.
4. Output gains a **confidence field**; low-confidence values are used but flagged in data and report.
5. `source_id` is **introduced** as an optional evidence-lineage tag. Same-lineage agreement does not count as independent consensus; same-lineage disagreement is a reliability signal that downweights the source for that field.
6. **Per-field weight overrides are restored** (`FieldPolicy.weights`, keyed by `source_id`), composed multiplicatively with frame weight and the intra-source penalty. A uniform per-field multiplier was rejected because it cannot change the relative rank of frames within that field.
7. The two phases use **one shared merge primitive**; the user's description ("intra-source merge then inter-source merge, nearly the same logic") is implemented literally at the code level.
