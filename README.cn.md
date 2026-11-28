# darwin-merger

English · [简体中文](README.cn.md)

把多份已清洗的 DataFrame 合并为一份更可信数据的内存引擎。它是从 darwin-fetch 的 `select` 阶段剥离出的无业务内核：按声明的行键对齐，互补缺失的行与列，先在每条证据谱系内部归约，再跨谱系加权裁决，并附加可信度字段。

**状态：v0.3 设计已冻结，实现进行中。**

## 范围

| 库内职责 | 库外职责（调用方负责） |
|---|---|
| 两阶段合并：源内证据归约 → 源间加权裁决 | 文件发现、读 parquet、时间切片缓存 |
| 可选 `source_id` 谱系标签、独立佐证计数 | 加载 `selector.json` / `select.d` / `clean.d` |
| 帧权重、逐字段按谱系权重覆盖、三种冲突策略 | 日期过滤、交易日历、symbol 标准化 |
| 可配置数值容差与值比较器 | 写 parquet/manifest/done、CLI、退出码、调度 |
| 数据 + 可信度列 + 可序列化报告（含内容指纹） | 派生字段、公式、`expect_zero`（按拍板排除） |

帧可带可选 `source_id`。同一谱系的帧先合并，其内部不一致会对该字段该源降权；不同谱系的帧互为独立见证人，高可信共识要求至少两个独立谱系。单帧内重复行保留第一条并计入报告。

## 快速开始

```python
import pandas as pd
from darwin_merger import (
    MergeEngine, MergeRequest, MergeContract, InputFrame,
    MergePolicy, FieldPolicy, Tolerance, MergeOptions,
)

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

df = result.data          # contract.columns + "_confidence"
report = result.report.to_dict()
```

## 文档

- [设计文档](docs/design.cn.md)——边界、证据语义、可信度模型、接口草案、已拍板决策；
- [Select 阶段代码梳理](docs/select-stage-code-walkthrough.cn.md)——被泛化代码的源码级记录。

英文版本：[Design document](docs/design.md) · [Select-stage walkthrough](docs/select-stage-code-walkthrough.md)。

要求 Python >= 3.10。
