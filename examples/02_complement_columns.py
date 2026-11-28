"""Row union plus pd.NA filling for columns missing from an input frame."""

import pandas as pd

from darwin_merger import (
    InputFrame, MergeContract, MergeEngine, MergePolicy, MergeRequest, Tolerance,
)


def main() -> None:
    contract = MergeContract(
        name="prices_and_volumes",
        keys=("symbol", "trade_date"),
        columns=("symbol", "trade_date", "close", "volume"),
    )
    prices = pd.DataFrame({
        "symbol": ["A"], "trade_date": ["2026-01-02"], "close": [10.0],
    })
    volumes = pd.DataFrame({
        "symbol": ["A", "B"], "trade_date": ["2026-01-02", "2026-01-02"],
        "volume": [100, 200],
    })

    result = MergeEngine().merge(MergeRequest(
        frames=[
            InputFrame("prices", prices),
            InputFrame("volumes", volumes),
        ],
        contract=contract,
        policy=MergePolicy(tolerance=Tolerance(abs=0, rel=0)),
    ))

    print(result.data.to_string(index=False))
    print(f"warnings={result.report.warnings}")


if __name__ == "__main__":
    main()
