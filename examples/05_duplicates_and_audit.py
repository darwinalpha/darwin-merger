"""Duplicate removal and the fields carried by the audit report."""

import pandas as pd

from darwin_merger import (
    InputFrame, MergeContract, MergeEngine, MergePolicy, MergeRequest, Tolerance,
)


def main() -> None:
    contract = MergeContract(
        name="prices",
        keys=("symbol", "trade_date"),
        columns=("symbol", "trade_date", "close"),
    )
    first = pd.DataFrame({
        "symbol": ["A", "A", "B"],
        "trade_date": ["2026-01-02", "2026-01-02", "2026-01-03"],
        "close": [10.0, 99.0, 20.0],
    })
    second = pd.DataFrame({
        "symbol": ["B"], "trade_date": ["2026-01-03"], "close": [20.0],
    })

    result = MergeEngine().merge(MergeRequest(
        frames=[
            InputFrame("first", first, source_id="alpha"),
            InputFrame("second", second, source_id="beta"),
        ],
        contract=contract,
        policy=MergePolicy(tolerance=Tolerance(abs=0, rel=0)),
    ))

    print(result.data.to_string(index=False))
    report = result.report.to_dict()
    print(f"duplicates_removed={report['duplicates_removed']}")
    print(f"confidence_counts={report['confidence_counts']}")
    print(f"warnings={report['warnings']}")
    print(f"fingerprint_len={len(report['fingerprint'])}")


if __name__ == "__main__":
    main()
