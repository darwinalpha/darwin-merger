"""Merge semantics: lineage, arbitration, confidence, report and determinism."""

import pandas as pd
import pytest

from darwin_merger import (
    FieldPolicy,
    InputFrame,
    MergeContract,
    MergeDataError,
    MergeEngine,
    MergeOptions,
    MergePolicy,
    MergeRequest,
    Tolerance,
)

EXACT = Tolerance(abs=0, rel=0)
CONTRACT = MergeContract("c", ("k",), ("k", "v"))


def frame(name, key, value, source=None, weight=1.0, extra=None):
    data = {"k": [key], "v": [value]}
    if extra is not None:
        data.update(extra)
    return InputFrame(name, pd.DataFrame(data), weight=weight, source_id=source)


def merge(frames, policy=None, contract=CONTRACT, options=None):
    return MergeEngine().merge(
        MergeRequest(
            frames=frames,
            contract=contract,
            policy=policy or MergePolicy(tolerance=EXACT),
            options=options or MergeOptions(),
        )
    )


def test_complementary_rows_and_columns():
    contract = MergeContract("c", ("k",), ("k", "v", "w"))
    left = InputFrame("left", pd.DataFrame({"k": [1], "v": [10]}))
    right = InputFrame("right", pd.DataFrame({"k": [2], "w": [20]}))
    result = merge([left, right], contract=contract)
    assert result.data["k"].tolist() == [1, 2]
    assert pd.isna(result.data.loc[result.data["k"] == 1, "w"].iloc[0])
    assert pd.isna(result.data.loc[result.data["k"] == 2, "v"].iloc[0])
    assert result.report.frame_unique_rows == {"left": 1, "right": 1}


def test_duplicate_rows_keep_first_and_are_counted():
    duplicate = InputFrame(
        "d", pd.DataFrame({"k": [1, 1, 2], "v": [10, 99, 20], "unused": [1, 2, 3]})
    )
    result = merge([duplicate])
    assert result.data["v"].tolist() == [10, 20]
    assert "unused" not in result.data.columns
    assert result.report.duplicates_removed == {"d": 1}


def test_same_lineage_agreement_is_not_independent_consensus():
    result = merge([frame("a", 1, 10, source="s"), frame("b", 1, 10, source="s")])
    assert result.data["v"].iloc[0] == 10
    assert result.data["_confidence"].iloc[0] == "medium"
    assert result.report.consensus == {}
    assert result.report.lineage_count["v"]["max"] == 1


def test_distinct_lineages_agree_with_high_confidence():
    result = merge([frame("a", 1, 10, source="s1"), frame("b", 1, 10, source="s2")])
    assert result.data["_confidence"].iloc[0] == "high"
    assert result.report.consensus == {"v": 1}
    assert result.report.lineage_count["v"]["max"] == 2


def test_intra_source_conflict_downweights_the_field():
    policy = MergePolicy(tolerance=EXACT, intra_penalty=0.5)
    frames = [
        frame("a", 1, 10, source="s", weight=1.0),
        frame("b", 1, 20, source="s", weight=0.9),
        frame("c", 1, 30, source="other", weight=0.8),
    ]
    result = merge(frames, policy=policy)
    assert result.data["v"].iloc[0] == 30
    assert result.report.intra_conflicts == {"s": {"v": 1}}
    assert result.data["_confidence"].iloc[0] == "low"


def test_field_weight_override_changes_winner():
    frames = [
        frame("a", 1, 10, source="s1", weight=1.0),
        frame("b", 1, 20, source="s2", weight=0.8),
    ]
    assert merge(frames).data["v"].iloc[0] == 10
    policy = MergePolicy(
        tolerance=EXACT, field_policies={"v": FieldPolicy(weights={"s2": 2.0})}
    )
    assert merge(frames, policy=policy).data["v"].iloc[0] == 20


@pytest.mark.parametrize(
    ("strategy", "expected_value", "expected_confidence"),
    [
        ("take_priority", 10, "low"),
        ("take_priority_and_flag", 10, "low"),
        ("null_if_conflict", None, "missing"),
    ],
)
def test_conflict_policies(strategy, expected_value, expected_confidence):
    policy = MergePolicy(tolerance=EXACT, on_conflict=strategy)
    result = merge(
        [frame("a", 1, 10, source="s1", weight=1.0), frame("b", 1, 20, source="s2", weight=0.8)],
        policy=policy,
    )
    value = result.data["v"].iloc[0]
    assert (pd.isna(value) if expected_value is None else value == expected_value)
    assert result.data["_confidence"].iloc[0] == expected_confidence
    assert result.report.conflicts["v"]["count"] == 1
    assert result.report.conflicts["v"]["kind"] == "inter"


def test_row_confidence_is_the_weakest_cell():
    contract = MergeContract("c", ("k",), ("k", "v", "w"))
    result = merge(
        [
            InputFrame("a", pd.DataFrame({"k": [1], "v": [1], "w": [1]}), source_id="s1"),
            InputFrame("b", pd.DataFrame({"k": [1], "v": [2], "w": [1]}), source_id="s2"),
            InputFrame("c", pd.DataFrame({"k": [1], "v": [1], "w": [1]}), source_id="s3"),
        ],
        contract=contract,
        policy=MergePolicy(tolerance=EXACT),
    )
    assert result.data["_confidence"].iloc[0] == "low"
    assert result.report.confidence_counts["low"] == 1


def test_frame_reordering_does_not_change_output_or_fingerprint():
    frames = [
        frame("a", 1, 10, source="s1", weight=1.0),
        frame("b", 1, 20, source="s2", weight=0.5),
    ]
    first = merge(frames)
    second = merge(list(reversed(frames)))
    pd.testing.assert_frame_equal(first.data, second.data)
    assert first.report.fingerprint == second.report.fingerprint


def test_fingerprint_is_stable_and_policy_sensitive():
    shuffled = InputFrame("a", pd.DataFrame({"k": [2, 1], "v": [20, 10]}))
    ordered = InputFrame("a", pd.DataFrame({"k": [1, 2], "v": [10, 20]}))
    assert merge([shuffled]).report.fingerprint == merge([ordered]).report.fingerprint
    changed = merge([ordered], policy=MergePolicy(tolerance=EXACT, on_conflict="take_priority"))
    assert changed.report.fingerprint != merge([ordered]).report.fingerprint


def test_empty_inputs_raise():
    empty = InputFrame("empty", pd.DataFrame(columns=["k", "v"]))
    with pytest.raises(MergeDataError):
        merge([empty])
