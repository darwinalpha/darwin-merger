"""Configuration and input validation."""

import pandas as pd
import pytest

from darwin_merger import (
    FieldPolicy,
    InputFrame,
    MergeConfigError,
    MergeContract,
    MergeEngine,
    MergeInputError,
    MergeOptions,
    MergePolicy,
    MergeRequest,
)


def frame(name="f", **data):
    return InputFrame(name, pd.DataFrame(data))


def test_keys_must_be_non_empty_and_present_in_columns():
    with pytest.raises(MergeConfigError):
        MergeContract("c", (), ("a",))
    with pytest.raises(MergeConfigError):
        MergeContract("c", ("k",), ("other",))


def test_duplicate_frame_names_are_rejected():
    contract = MergeContract("c", ("k",), ("k", "v"))
    with pytest.raises(MergeConfigError):
        MergeRequest(
            frames=[frame("dup", k=[1], v=[1]), frame("dup", k=[2], v=[2])],
            contract=contract,
        )


def test_missing_key_column_is_rejected():
    contract = MergeContract("c", ("k",), ("k", "v"))
    request = MergeRequest(frames=[frame("f", other=[1], v=[2])], contract=contract)
    with pytest.raises(MergeInputError):
        MergeEngine().merge(request)


def test_invalid_weight_and_conflict_policy_are_rejected():
    with pytest.raises(MergeConfigError):
        InputFrame("f", pd.DataFrame(), weight=float("nan"))
    with pytest.raises(MergeConfigError):
        MergePolicy(on_conflict="guess")
    with pytest.raises(MergeConfigError):
        MergePolicy(intra_penalty=2.0)


def test_confidence_column_collision_and_unknown_field_policy():
    contract = MergeContract("c", ("k",), ("k", "v"))
    with pytest.raises(MergeConfigError):
        MergeRequest(
            frames=[frame("f", k=[1], v=[1])],
            contract=contract,
            options=MergeOptions(confidence_column="v"),
        )
    with pytest.raises(MergeConfigError):
        MergeRequest(
            frames=[frame("f", k=[1], v=[1])],
            contract=contract,
            policy=MergePolicy(field_policies={"missing": FieldPolicy(weights={"s": 2})}),
        )
