# Examples

[English](README.md) · [简体中文](README.cn.md)

All examples are runnable from the repository root with no file I/O or network access:

```bash
uv run --extra test python examples/01_quick_start.py
```

Set `PYTHONPATH=src` when running with a plain `python` and without installing the package. `tests/test_examples.py` executes every script and asserts a zero exit code.

| Example | What it shows |
| --- | --- |
| `01_quick_start.py` | The README snippet: two lineages, tolerance and a field weight override |
| `02_complement_columns.py` | Row union and `pd.NA` filling for columns missing from an input frame |
| `03_conflict_policies.py` | The same conflict under `take_priority`, `take_priority_and_flag` and `null_if_conflict` |
| `04_lineage_weights.py` | `source_id`, intra-source penalty and a per-field weight override |
| `05_duplicates_and_audit.py` | Duplicate removal and the audit report fields |
| `06_custom_comparator.py` | A custom `ValueComparator` for case-insensitive strings |

Notes:

- Every script uses only in-memory DataFrames; nothing is written to disk.
- `04_lineage_weights.py` shows how an intra-lineage conflict halves a source's weight before cross-lineage arbitration.
- See the [design document](../docs/design.md) for the semantics behind these examples.
