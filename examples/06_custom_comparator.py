"""A custom ValueComparator: case-insensitive, whitespace-trimmed strings."""

import pandas as pd

from darwin_merger import (
    InputFrame, MergeContract, MergeEngine, MergePolicy, MergeRequest, Tolerance, is_missing,
)


class CaseInsensitiveComparator:
    """Only the equal() method is required by the ValueComparator protocol."""

    def equal(self, a, b, tolerance: Tolerance) -> bool:
        if is_missing(a) or is_missing(b):
            return is_missing(a) and is_missing(b)
        return str(a).strip().casefold() == str(b).strip().casefold()


def main() -> None:
    contract = MergeContract(
        name="ratings",
        keys=("symbol",),
        columns=("symbol", "grade"),
    )
    alpha = pd.DataFrame({"symbol": ["A"], "grade": ["High"]})
    beta = pd.DataFrame({"symbol": ["A"], "grade": [" high "]})

    result = MergeEngine().merge(MergeRequest(
        frames=[
            InputFrame("alpha", alpha, source_id="alpha"),
            InputFrame("beta", beta, source_id="beta"),
        ],
        contract=contract,
        policy=MergePolicy(comparator=CaseInsensitiveComparator()),
    ))

    print(result.data.to_string(index=False))
    print(f"consensus={result.report.consensus}")


if __name__ == "__main__":
    main()
