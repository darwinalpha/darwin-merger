# darwin-fetch Select Stage: Code Walkthrough

[English](select-stage-code-walkthrough.md) · [简体中文](select-stage-code-walkthrough.cn.md)

> Purpose: a source-level record of how the existing `select` stage works, written as the input to the `darwin-merger` design. It deliberately describes the current behaviour, including warts, rather than the desired library behaviour.
> Scope: `scripts/select.py`, `scripts/select_batch.sh`, `scripts/lib/select_common.sh`, `scripts/utils/select_{deps_scan,done_scan}.py`, `scripts/utils/select_wrapper.sh`, and `src/darwin_fetch/selectors/**`. The slice cache scripts (`slice_hist.sh`, `slice_parquet.py`) are covered only at the boundary where `select` consumes them.

---

## 1. File inventory

| File | Lines | Role |
|---|---:|---|
| `scripts/select.py` | 116 | CLI facade: bootstrap → `Selector()` → arg parsing → `select()` → exit code |
| `scripts/select_batch.sh` | 94 | Batch entry: two-pass CLI parsing, then `select_run` |
| `scripts/lib/select_common.sh` | 715 | Diff-set scanning, worker orchestration, cache preparation, quarantine |
| `scripts/utils/select_wrapper.sh` | 192 | Per-task wrapper: idempotence, temp done/manifest, atomic promotion |
| `scripts/utils/select_done_scan.py` | 140 | Scan `data/done/select/**` → `(date, ct, input_latest_mtime)` |
| `scripts/utils/select_deps_scan.py` | 155 | Scan `select.d/*.json` `depends_on` → `(st, exchange, dep, lags, source)` |
| `selectors/selector.py` | 708 | Facade/orchestrator: both stages, fingerprints, output suppression, writes |
| `selectors/settings.py` | 174 | `selector.json` loader, cached at module level |
| `selectors/config.py` | 324 | `Contract` = clean contract + `select.d/{ct}.json` overlay |
| `selectors/context.py` | 216 | `InputFile`, `SelectContext`, path derivation |
| `selectors/report.py` | 198 | Immutable manifest builders (no IO) |
| `selectors/result.py` | 206 | `SelectOutput` / `SelectResult`, status and exit-code semantics |
| `selectors/exceptions.py` | 64 | Exception → exit code map (1/2/5/6/7) |
| `selectors/stages/normalize.py` | 481 | Step 0 input enumeration + Step 1 single-file normalization |
| `selectors/stages/intra_merge.py` | 241 | Step 2 same-source merge and consistency tagging |
| `selectors/stages/cross_merge.py` | 312 | Step 3 cross-source arbitration and statistics |
| `selectors/stages/derive.py` | 510 | Stage 2 derived contract execution (out of scope for the new library) |
| `selectors/stages/formula.py` | 360 | Formula compiler/evaluator and topological sort (out of scope) |
| `selectors/actions/print_select_types.py` | 48 | `--list_types` CLI action |
| `selectors/selector.json` | 55 | Global settings |
| `selectors/select.d/stk_base.json`, `stk_close.json` | 14 / 60 | Select-specific contract templates |

There are **no `selectors` unit tests** in `darwin-fetch/tests/`; correctness today relies on batch runs and manifest inspection.

---

## 2. Overall architecture and data flow

```
scripts/select_batch.sh  (scheduling; out of library scope)
    └─ select_common.sh: scan E/D → diff set F → worker_run → select_wrapper.sh
                                                            └─ scripts/select.py
                                                                └─ Selector.select(args)
                                                                    ├─ load settings + clean/select contract
                                                                    ├─ stage 1 (multi-source merge)
                                                                    │   Step 0  enumerate_inputs()
                                                                    │   Step 1  normalize_file()      per input file
                                                                    │   Step 2  merge_source()        per source
                                                                    │   Step 3  merge_sources()       across sources
                                                                    │   Step 4  _write_all()          parquet + manifest + done
                                                                    └─ stage 2 (derived)
                                                                        derive() → formula/topo/expect_zero → _write_all()
```

Two stages share the write path but not the input path:

- **Stage 1** merges multiple already-cleaned files of one `clean_type` for one trade date. Its inputs come from `data/clean/{ct}/{source}/{date_key}/` through a **time-slice cache**; it never reads N symbol files directly.
- **Stage 2** derives a new `clean_type` from already-produced `data/select/` parquet files via formulas and lag dependencies. It does not use the cache or the clean directory.

Exit codes (shared with the clean stage): `0` success, `1` business failure, `2` config error, `5` skipped/no input, `6` skipped/output exists, `7` cache unavailable, `130` interrupted.

---

## 3. Configuration system

Three layers, all read through the `darwin-config` global tree:

1. **`selector.json`** (mounted at `selector`) — global settings:
   - `cli_args`: declarations consumed by `darwin-cli`, including the `--list_types` action.
   - `output.base_dir` = `data/select`; `cache.base_dir` = `data/cache`.
   - `exclude_clean_types = ["stk_xm"]`: minute-level data is not trade-date driven and is rejected with exit 2.
   - `source_priority = ["tushare", "baostock", "ftshare", "tickflow", "ohlcvault"]`.
   - `on_conflict = "take_priority_and_flag"`; allowed values also include `take_priority` and `null_if_conflict`.
   - `field_override`: declared and validated but **never used** by the merge code.
   - Settings are cached in module globals `_LOADED` / `_SETTINGS` because `add_config` is not idempotent.
2. **`clean.d/{ct}.json` + `clean.d/stk_base.json`** — read via `cleaners.contract.load_contract`. Supplies `fields`, `output`, `sort`, `types`. `sort` doubles as the **row key** in both merge stages (`list(sort.keys())`).
3. **`select.d/{ct}.json`** — optional per-type overlay. `stk_base.json` is a template imported by `_imports`; `{ct}.json` uses `_mount: selector.select_type` and `_merge: ${_self.base}`. Keys: `preconditions`, `depends_on`, `fields` (only entries with `formula` become derived fields), `expect_zero`, `tolerance`, `output`, `sort`, `first_row_policy`, `on_prev_missing`. If `depends_on` is non-empty the contract is derived (stage 2); stage is inferred from the contract and an explicit `--stage` that disagrees is an error.

Path conventions per `(date, ct)`: `data/select/{date}/{ct}/{ct}.parquet`, `_manifest.json` in the same directory; `data/done/select/{date}/{ct}.json`. The stage is recorded in the done body, not in the path.

---

## 4. Batch scheduling (upstream, not migrated)

- `select_scan_stage1`: expected set `E` from `clean_parquet_scan.py` (`date, ct, max_mtime`) vs done set `D` from `select_done_scan.py` (`date, ct, input_latest_mtime`). With `--newer`, run when `E > D`; `--all` ignores `D`. `--date`, `--start_date`, `--end_date`, `--clean_type`, `--limit` filter the diff set.
- `select_scan_stage2`: `select_deps_scan.py` emits `(st, exchange, dep_st, lags, source)`. For each derived type, the date range comes from the `source: true` base; dependency mtime is the max across `lag=0` (same date) and `lag=1` (previous trade date from `trade_dates.py`). Because of DAG dependencies, stage 2 is serial (`--max-parallel 1`) while stage 1 uses bounded parallelism (default 4).
- `select_prepare_slice` runs `slice_hist.sh` for all types in the batch before stage 1. An exit code 7 in a worker adds the type to a **quarantine** file; remaining dates of that type are skipped for the rest of the batch instead of repeatedly hitting the same wall (thousands of dates × thousands of stat calls).
- `select_wrapper.sh` performs idempotence checks (`success`/`skipped` done → 6; `skip.*` → 5; `failed` → rerun), writes temp done/manifest, invokes `select.py`, then promotes temps on 0/6, writes `skip.*` on 5, `fail.*` on other codes; `--fake` suppresses all disk effects.

All of this is orchestration and persistence. None of it belongs in a merge library.

---

## 5. Stage 1 in detail

### 5.1 Step 0 — input enumeration (`normalize.py`)

`enumerate_inputs(ct, D, clean_base, cache_base, stats)` scans only `data/clean/{ct}/{source}/{date_key}/` directories whose `date_key` covers `D` (`YYYYMMDD` or `start_end`), never the whole tree. Three outcomes per directory:

| Condition | Result |
|---|---|
| exactly 1 parquet in the directory | `cat = classify_cat(date_key, stem)`, read directly (`stats.single += 1`) |
| multiple files, `_slice.json` marker present, `rows_by_date[D]` registered and `{D}.parquet` exists | `cat = "cache"`, read only that day file (`stats.hit += 1`) |
| multiple files, no marker / broken marker / day file missing | `stats.unusable.append(source/date_key)` → `Selector` raises `SelectorCacheUnavailableError` (exit 7) |

A registered but absent date is `no_date` and is simply skipped. **Freshness is deliberately not checked on the read side**: computing "newest file mtime in the directory" would cost thousands of `stat` calls per task; `slice_hist.sh` alone owns freshness and re-slices stale directories before the batch. The marker is parsed at most once per `(path, mtime_ns)` in a bounded process cache.

### 5.2 Step 1 — single-file normalization

`normalize_file(inp, D, contract)`:

1. Read parquet with `columns = output + ["trade_date"]`; on failure re-read the whole file (missing columns are filled later).
2. Filter `trade_date == D`. Accepted representations: `datetime64` (`strftime("%Y%m%d")`), `object`/`str` (remove `-`), `StringDtype`.
3. Align columns to `contract.output`: missing → `pd.NA` + warning; extra → dropped.
4. Normalize dtype by `contract.fields[col].type_def.converter`:
   - `string` → `astype("string")`; warn if the original dtype was numeric;
   - `numeric` → `pd.to_numeric(errors="coerce")`, then `float64`; `type == "boolean"` → `round().astype("Int8")`; warn if more than half the non-null values became null;
   - `timestamp_ms` → numeric → `float64`;
   - unknown converter → warning, keep as-is.
5. No value validation (`high >= low` etc. was already done by clean) and no row-count alignment assumption.

### 5.3 Step 2 — same-source merge (`intra_merge.py`)

`merge_source(source, dfs, contract) -> SourceFrame`:

- Row key = `contract.sort.keys()`, fallback `["symbol", "trade_date"]` with a warning note if `sort` is empty. Value columns = `output - key`.
- Each frame first applies `drop_duplicates(subset=key, keep="first")` — **silently**, with no policy switch.
- Single frame: all fields marked `consistent`; output is the deduplicated frame.
- Multiple frames: non-key columns get suffix `__i`, frames are outer-joined on the key. Per field, `_classify_row` classifies each row:
  - `consistent`: ≤1 non-null value (nothing to disagree about);
  - `inconsistent`: ≥2 distinct non-null values;
  - `has_null`: non-null values agree but some frames are null.
- Field-level status is `inconsistent` if any row is inconsistent, else `has_null` if any row has nulls, else `consistent`. `intra_inconsistent[field]` records the affected symbols for audit.
- The merged value is `vals.bfill(axis=1).iloc[:, 0]` — **first non-null, no arbitration**. Even an inconsistent value is kept so it can still be considered cross-source (with degraded trust).

### 5.4 Step 3 — cross-source merge (`cross_merge.py`)

`merge_sources(frames, contract, settings) -> MergedFrame`:

- Each source frame's non-key columns are suffixed `__{source}` and outer-joined on the key → row set is the **union**, never the intersection.
- `source_rows`: rows per source; `source_unique_rows`: symbols present in only one source (set difference on `symbol`, or the first key column).
- For each value field:
  - collect non-null candidates `(source, value)` per row;
  - **trusted** sources are those whose `intra_status[field] != "inconsistent"`;
  - `_pick_value` sorts trusted candidates by `source_priority` (unknown sources last, stable) and returns the first non-null;
  - `consensus` is set when another trusted candidate equals the chosen value; `conflict` when another trusted candidate differs;
  - if there is **no trusted candidate**, values from inconsistent sources are used as a last-resort fallback with a warning (the "do not drop data" principle);
  - equality uses `darwin_fetch.utils.values.values_equal`: missing values match; numbers are equal when `abs(a-b) <= 0.01` (A-share tick size) **or** relative difference `<= 1e-4`; strings/bools/dates compare strictly. The tick size is a business constant and must not enter the generic library.
- Conflict policy: `take_priority` (silent), `take_priority_and_flag` (default; keep value + warning + `conflicts` stats), `null_if_conflict` (blank both chosen value and chosen source).
- Statistics: `field_source_usage[field][source] = rows`, `conflicts[field] = {count, sources, strategy}`, `consensus[field] = rows`, plus warnings.
- The result keeps only key + output columns with a `RangeIndex`.

### 5.5 Step 4 — write path (`selector.py::_write_all`)

- Sort by `contract.sort` (dict order = priority) with `kind="stable"`; missing sort columns are ignored.
- Compare old parquet to the new frame with `DataFrame.equals` plus column order and length. If identical, **suppress the update**: keep parquet and manifest, write done with `changed=False`, refreshed `input_fingerprint` and `output_hash`.
- Otherwise atomically write parquet (`.tmp` → `replace`), update `output_hash`, write manifest, done.
- `input_fingerprint` (stage 1) is SHA-256 over sorted `(source, cat, date_key, rel_path, mtime, size)` — it is mtime-based, not content-based. `output_hash` is the SHA-256 of the parquet file bytes.
- Manifest `schema_version=2` records rows, source distributions, intra inconsistencies, conflicts, consensus, dtype warnings, warnings and the input list. `build_missing_manifest` emits an auditable "why nothing was produced" record.

---

## 6. Stage 2 — derived types (for boundary decisions, not migration)

- `depends_on` entries: `{clean_type, lag ∈ {0,1}, source: bool}`. Base table = the first non-empty `source: true` `lag:0` output (fallback: first non-empty `lag:0`).
- `t-1` resolution: `trd_calendar` parquet (`is_open == 1`, max date `< D`), then newest `data/select/{date}` directory, else `on_prev_missing` handling.
- Dependencies are aligned to the base row order via `symbol` (`drop_duplicates(keep="first").set_index("symbol")` + `map`), exposed to formulas as `_deps["{ct}@lag{N}"]["{field}"]`; bare fields are `_self["field"]`.
- `formula.py` compiles `ct(t-1).field`, `ct.field`, `field.isna()` and bare fields through three regex passes and `__P{n}__` placeholders, then `eval` with `{"__builtins__": {}, "pd": pd, "np": np, "abs": abs}`. Field dependencies are topologically sorted with Kahn's algorithm; cycles raise `FormulaError`.
- `expect_zero` evaluates each expression, records `zero_pct` / `abs_max`, and warns on nonzero rows. `first_row_policy=drop` removes rows where `close_prev` is null. Output is projected to `contract.output`.
- This stage is business derivation (time series, trading calendar, field formulas), not data merging. The new library should not migrate it.

---

## 7. Coupling points and known gaps

**Coupling to darwin-fetch / other libraries**

1. `darwin-config`: global config tree, `add_config` (not idempotent), `get_config`; `darwin-cli` actions and `cli_args`.
2. `cleaners.contract`: provides `fields/output/sort/types` and the row key implicitly.
3. `darwin_fetch.utils.bootstrap`: `PROJECT_ROOT`, `PACKAGE_ROOT`, `to_rel`, logger.
4. Filesystem layout: `data/clean`, `data/cache`, `data/select`, `data/done`, plus the external `slice_hist.sh` producer.
5. Business identifiers: `clean_type`, `trade_date`, `source`, `symbol`, trading calendars.
6. `values_equal` bakes in the A-share tick size (0.01) and relative tolerance (1e-4).
7. `selector.py` owns all persistence and exit codes; the merge stages themselves are pure functions apart from logging.

**Gaps / rough edges observed**

- No selector unit tests anywhere in the repo.
- `field_override` is parsed and exposed in `--check` output but never influences value selection.
- Same-source duplicate keys are silently dropped (`keep="first"`); cross-source merge never deduplicates by row key.
- Cross-source arbitration is **row-by-row Python loops** (`for idx in merged.index`), acceptable for thousands of rows but not for millions.
- The "fallback from inconsistent sources" can inject values already judged unreliable — configurable trust policy would be clearer.
- `input_fingerprint` uses mtime, so a rewritten file with unchanged content is treated as a change; `output_hash` depends on parquet byte format.
- Stage 2 `--check` prints only contract metadata and does not execute or dry-run `derive()`.
- `_MARKER_CACHE` is process-global and keyed by marker mtime; a rewrite within the same nanosecond is theoretical but unbounded growth is capped at 64 entries.
- `SelectorDataEmptyError` is declared but never raised; empty outputs are written and reported as `empty`.
- `--stage` is validated against `contract.is_derived` even though the contract already determines the stage; the flag is largely redundant.
- `cat` from `classify_cat` distinguishes `daily/hist/single` but is only used for manifest auditing, never for merge behaviour.

---

## 8. What transfers to darwin-merger

| Existing logic | Treatment in the new library |
|---|---|
| `intra_merge.merge_source` (outer join, consistency tagging, first non-null) | **Migrate and generalize**: generic key/columns, explicit duplicate policy, no source/clean_type |
| `cross_merge.merge_sources` (priority pick, consensus/conflict, policies, stats) | **Migrate and generalize**: injectable policy and comparator, no business tolerances |
| `values.values_equal` | **Migrate as a generic, configurable comparator**; drop the A-share tick constant |
| `normalize._align_columns` / `_unify_dtypes` | **Do not migrate as cleaning**; the library only aligns declared columns and validates prerequisites |
| `normalize.enumerate_inputs` / cache logic / `slice_hist.sh` | **Not migrated** (upper-layer input discovery) |
| `selector.py` write path, fingerprints, done/manifest | **Not migrated** (upper-layer persistence); keep a content-based fingerprint helper only if needed for idempotence |
| `settings.py` / `config.py` / `select.d` / `selector.json` | **Not migrated**; the upper layer constructs value objects |
| `derive.py` / `formula.py` / trade calendar | **Not migrated** (business derivation) |
| `report.py` / `result.py` / `exceptions.py` | **Migrate the concepts**: report stats with real writers, result with data + report, lean exception hierarchy and no exit codes |
| batch scripts / wrapper / CLI actions | **Not migrated** |
