"""Exception hierarchy for darwin-merger."""


class MergeError(Exception):
    """Base class for all errors raised by this library."""


class MergeConfigError(MergeError):
    """Invalid contract, policy, options or frame declaration."""


class MergeInputError(MergeError):
    """Invalid input frame contents, such as a missing key column."""


class MergeDataError(MergeError):
    """Input data cannot produce a usable merged result."""
