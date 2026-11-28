"""The README quick start: two lineages, tolerance and a field weight override."""

import pandas as pd

from darwin_merger import (
    FieldPolicy,
    InputFrame,
    MergeContract,
    MergeEngine,
    MergeOptions,
    MergePolicy,
    MergeRequest,
    Tolerance,
)


def main() -> None:
    contract = MergeContract(
        name="stk_ohlcv",
        keys=("symbol", "trade_date"),
        columns=("symbol", "trade_date", "close", "volume"),
    )

    a = pd.DataFrame({"symbol": ["A"], "trade_date": ["2026-01-02"], "close": [10.0], "volume": [100]})
    b = pd.DataFrame({"symbol": ["A"], "trade_date": ["2026-01-02"], "close": [10.01], "volume": [120]})
    c = pd.DataFrame({"symbol": ["A"], "trade_date": ["2026-01-02"], "close": [9.8], "volume": [110]})

    result = MergeEngine().merge(MergeRequest(
        frames=[
            InputFrame("tushare_a", a, weight=1.0, source_id="tushare"),
            InputFrame("tushare_b", b, weight=0.9, source_id="tushare"),
            InputFrame("baostock_a", c, weight=0.8, source_id="baostock"),
        ],
        contract=contract,
        policy=MergePolicy(
            on_conflict="take_priority_and_flag",
            tolerance=Tolerance(abs=0.01, rel=1e-4),
            field_policies={"volume": FieldPolicy(weights={"baostock": 1.2})},
        ),
        options=MergeOptions(confidence_column="_confidence"),
    ))

    print(result.data.to_string(index=False))
    report = result.report.to_dict()
    print(f"confidence_counts={report['confidence_counts']}")
    print(f"intra_conflicts={report['intra_conflicts']}")
    print(f"conflicts={report['conflicts']}")


if __name__ == "__main__":
    main()
