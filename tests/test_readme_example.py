"""The README quick-start snippet must run verbatim."""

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


def test_readme_quick_start():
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

    assert result.data.columns.tolist() == [
        "symbol", "trade_date", "close", "volume", "_confidence"
    ]
    assert result.data.loc[0, "symbol"] == "A"
    assert result.data.loc[0, "close"] == 10.0
    assert result.data.loc[0, "volume"] == 110
    assert result.data.loc[0, "_confidence"] == "low"
    report = result.report.to_dict()
    assert report["intra_conflicts"] == {"tushare": {"volume": 1}}
    assert report["conflicts"]["close"]["kind"] == "inter"
    assert len(report["fingerprint"]) == 64
