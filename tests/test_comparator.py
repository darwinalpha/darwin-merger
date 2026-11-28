"""Value equality rules."""

import pandas as pd
import pytest

from darwin_merger import DefaultComparator, Tolerance, is_missing

COMPARATOR = DefaultComparator()


@pytest.mark.parametrize("value", [None, float("nan"), pd.NA])
def test_missing_values(value):
    assert is_missing(value)
    assert COMPARATOR.equal(value, None, Tolerance())
    assert not COMPARATOR.equal(value, 1.0, Tolerance())


def test_bool_is_not_a_number():
    assert not COMPARATOR.equal(True, 1, Tolerance())
    assert COMPARATOR.equal(True, True, Tolerance())


def test_absolute_and_relative_tolerance():
    exact = Tolerance(abs=0, rel=0)
    assert COMPARATOR.equal(10.0, 10.0, exact)
    assert not COMPARATOR.equal(10.0, 10.01, exact)
    assert COMPARATOR.equal(10.0, 10.01, Tolerance(abs=0.02, rel=0))
    assert COMPARATOR.equal(100.0, 100.005, Tolerance(abs=0, rel=1e-4))
    assert not COMPARATOR.equal(100.0, 100.05, Tolerance(abs=0, rel=1e-4))


def test_strings_are_strict():
    assert COMPARATOR.equal("A", "A", Tolerance())
    assert not COMPARATOR.equal("A", "a", Tolerance())


def test_equality_error_is_not_equal():
    class Broken:
        def __eq__(self, other):
            raise RuntimeError("boom")

    assert not COMPARATOR.equal(Broken(), Broken(), Tolerance())


def test_tolerance_rejects_invalid_values():
    with pytest.raises(Exception):
        Tolerance(abs=-1)
    with pytest.raises(Exception):
        Tolerance(rel=float("inf"))
