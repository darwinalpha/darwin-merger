"""Lineage tags, intra-source penalty and per-field weight overrides."""

import pandas as pd

from darwin_merger import (
    FieldPolicy, InputFrame, MergeContract, MergeEngine, MergePolicy, MergeRequest, Tolerance,
)


def frame(close: float) -> pd.DataFrame:
    return pd.DataFrame({"symbol": ["A"], "trade_date": ["2026-01-02"], "close": [close]})


def main() -> None:
    contract = MergeContract(
        name="prices",
        keys=("symbol", "trade_date"),
        columns=("symbol", "trade_date", "close"),
    )
    frames = [
        InputFrame("alpha_1", frame(10.0), weight=1.0, source_id="alpha"),
        InputFrame("alpha_2", frame(20.0), weight=0.9, source_id="alpha"),
        InputFrame("beta", frame(20.0), weight=0.6, source_id="beta"),
    ]

    def merge(field_policies=None):
        return MergeEngine().merge(MergeRequest(
            frames=frames,
            contract=contract,
            policy=MergePolicy(
                tolerance=Tolerance(abs=0, rel=0),
                intra_penalty=0.5,
                field_policies=field_policies or {},
            ),
        ))

    baseline = merge()
    boosted = merge({"close": FieldPolicy(weights={"alpha": 3.0})})
    print(f"baseline_close={baseline.data.loc[0, 'close']}")
    print(f"boosted_alpha_close={boosted.data.loc[0, 'close']}")
    print(f"intra_conflicts={boosted.report.intra_conflicts}")


if __name__ == "__main__":
    main()
