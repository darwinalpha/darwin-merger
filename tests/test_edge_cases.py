"""Boundary cases from the design document's test checklist."""

import json

import pandas as pd
import pytest

from darwin_merger import (
    FieldPolicy,
    InputFrame,
    MergeConfigError,
    MergeContract,
    MergeEngine,
    MergeOptions,
    MergePolicy,
    MergeRequest,
    MergeReport,
    Tolerance,
)

EXACT = Tolerance(abs=0, rel=0)


def make_contract(columns=("k", "v")):
    return MergeContract("c", ("k",), columns)


def run(frames, contract=None, policy=None, options=None):
    return MergeEngine().merge(
        MergeRequest(
            frames=frames,
            contract=contract or make_contract(),
            policy=policy or MergePolicy(tolerance=EXACT),
            options=options or MergeOptions(),
        )
    )


def test_declared_but_absent_column_is_filled_and_warned():
    contract = make_contract(("k", "v", "w"))
    result = run(
        [InputFrame("only_v", pd.DataFrame({"k": [1], "v": [10]}))],
        contract=contract,
    )
    assert pd.isna(result.data.loc[0, "w"])
    assert result.data.loc[0, "_confidence"] == "missing"
    assert any("filled missing columns" in item for item in result.report.warnings)


def test_empty_frame_is_skipped_with_warning():
    empty = InputFrame("empty", pd.DataFrame(columns=["k", "v"]))
    live = InputFrame("live", pd.DataFrame({"k": [1], "v": [10]}))
    result = run([empty, live])
    assert result.data["k"].tolist() == [1]
    assert result.report.frame_rows == {"empty": 0, "live": 1}
    assert any("empty after deduplication" in item for item in result.report.warnings)


def test_none_source_id_frames_form_independent_lineages():
    frames = [
        InputFrame("a", pd.DataFrame({"k": [1], "v": [10]})),
        InputFrame("b", pd.DataFrame({"k": [1], "v": [10]})),
    ]
    result = run(frames)
    assert result.data.loc[0, "_confidence"] == "high"
    assert result.report.consensus == {"v": 1}
    assert result.report.sources == ("<independent>",)
    assert result.report.lineage_count["v"]["max"] == 2


def test_equal_weights_fall_back_to_input_order():
    frames = [
        InputFrame("a", pd.DataFrame({"k": [1], "v": [10]}), source_id="s1"),
        InputFrame("b", pd.DataFrame({"k": [1], "v": [20]}), source_id="s2"),
    ]
    result = run(frames)
    assert result.data.loc[0, "v"] == 10
    assert result.data.loc[0, "_confidence"] == "low"


def test_field_tolerance_override_can_create_consensus():
    frames = [
        InputFrame("a", pd.DataFrame({"k": [1], "v": [10.0]}), source_id="s1"),
        InputFrame("b", pd.DataFrame({"k": [1], "v": [10.01]}), source_id="s2"),
    ]
    policy = MergePolicy(
        tolerance=EXACT,
        field_policies={"v": FieldPolicy(tolerance=Tolerance(abs=0.02, rel=0))},
    )
    result = run(frames, policy=policy)
    assert result.data.loc[0, "_confidence"] == "high"
    assert result.report.consensus == {"v": 1}


def test_field_conflict_policy_override():
    frames = [
        InputFrame("a", pd.DataFrame({"k": [1], "v": [10]}), source_id="s1"),
        InputFrame("b", pd.DataFrame({"k": [1], "v": [20]}), source_id="s2"),
    ]
    policy = MergePolicy(
        tolerance=EXACT,
        field_policies={"v": FieldPolicy(on_conflict="null_if_conflict")},
    )
    result = run(frames, policy=policy)
    assert pd.isna(result.data.loc[0, "v"])
    assert result.report.conflicts["v"]["strategy"] == "null_if_conflict"


def test_custom_comparator_is_injected_into_both_phases():
    class AlwaysEqual:
        def equal(self, a, b, tolerance):
            return True

    frames = [
        InputFrame("a", pd.DataFrame({"k": [1], "v": [10]}), source_id="s1"),
        InputFrame("b", pd.DataFrame({"k": [1], "v": [20]}), source_id="s2"),
    ]
    result = run(frames, policy=MergePolicy(tolerance=EXACT, comparator=AlwaysEqual()))
    assert result.data.loc[0, "_confidence"] == "high"
    assert result.report.consensus == {"v": 1}


def test_report_is_json_serializable_and_row_counts_match():
    result = run([InputFrame("a", pd.DataFrame({"k": [1, 2], "v": [10, 20]}))])
    payload = json.dumps(result.report.to_dict(), ensure_ascii=False)
    assert json.loads(payload)["rows"] == len(result.data) == 2
    assert isinstance(result.report, MergeReport)


def test_no_frames_and_reserved_columns_are_rejected():
    with pytest.raises(MergeConfigError):
        MergeRequest(frames=[], contract=make_contract())
    with pytest.raises(MergeConfigError):
        make_contract(("_dm_key",))


def test_malformed_field_policies_are_rejected():
    with pytest.raises(MergeConfigError):
        FieldPolicy(weights={"s": -1})
    with pytest.raises(MergeConfigError):
        MergePolicy(field_policies={"v": "not a policy"})
    with pytest.raises(MergeConfigError):
        MergePolicy(min_lineages_for_consensus=1)
