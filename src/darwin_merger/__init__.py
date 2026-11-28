"""darwin-merger: merge cleaned DataFrames into one trustworthy dataset."""

from .comparator import DefaultComparator, Tolerance, ValueComparator, is_missing
from .contract import MergeContract
from .engine import MergeEngine
from .exceptions import MergeConfigError, MergeDataError, MergeError, MergeInputError
from .frame import InputFrame
from .policy import FieldPolicy, MergePolicy
from .request import MergeOptions, MergeRequest
from .results import MergeReport, MergeResult

__all__ = [
    "DefaultComparator",
    "FieldPolicy",
    "InputFrame",
    "MergeConfigError",
    "MergeContract",
    "MergeDataError",
    "MergeEngine",
    "MergeError",
    "MergeInputError",
    "MergeOptions",
    "MergePolicy",
    "MergeReport",
    "MergeRequest",
    "MergeResult",
    "Tolerance",
    "ValueComparator",
    "is_missing",
]

__version__ = "0.1.2"
