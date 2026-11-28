"""The same inter-lineage conflict under three on_conflict strategies."""

import pandas as pd

from darwin_merger import (
    InputFrame, MergeContract, MergeEngine, MergePolicy, MergeRequest, Tolerance,
)

CONTRACT = MergeContract(
    name="prices",
    keys=("symbol", "trade_date"),
    columns=("symbol", "trade_date", "close"),
)


def merge_with(strategy: str):
    left = pd.DataFrame({"symbol": ["A"], "trade_date": ["2026-01-02"], "close": [10.0]})
    right = pd.DataFrame({"symbol": ["A"], "trade_date": ["2026-01-02"], "close": [11.0]})
    return MergeEngine().merge(MergeRequest(
        frames=[
            InputFrame("alpha", left, weight=1.0, source_id="alpha"),
            InputFrame("beta", right, weight=0.8, source_id="beta"),
        ],
        contract=CONTRACT,
        policy=MergePolicy(on_conflict=strategy, tolerance=Tolerance(abs=0, rel=0)),
    ))


def main() -> None:
    for strategy in ("take_priority", "take_priority_and_flag", "null_if_conflict"):
        result = merge_with(strategy)
        print(
            f"{strategy}: close={result.data.loc[0, 'close']} "
            f"confidence={result.data.loc[0, '_confidence']} "
            f"report_strategy={result.report.conflicts['close']['strategy']}"
        )


if __name__ == "__main__":
    main()
