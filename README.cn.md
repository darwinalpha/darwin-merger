# darwin-merger

[English](https://github.com/darwinalpha/darwin-merger/blob/main/README.md) · 简体中文

一个把多份已清洗 DataFrame 合并为一份更可信数据的内存引擎。它是从 darwin-fetch 的 `select` 阶段剥离出的无业务内核：按声明的行键对齐，互补缺失的行与列，先在每条证据谱系内部归约，再跨谱系加权裁决，并附加可信度字段。

- **纯内存合并** —— 不发现文件、不读写 parquet、不提供 CLI 或调度
- **谱系感知** —— 可选 `source_id` 区分独立见证与同源重复证据
- **可审计** —— 每次合并返回可序列化报告，含冲突、来源使用与内容指纹
- **结果确定** —— 行列顺序由 contract 决定，frame 顺序用于打破平局
- **无业务逻辑** —— 不做日期过滤、代码规范化或派生字段

Python >= 3.10，硬依赖只有 `pandas`。

```bash
pip install darwin-merger              # 核心
pip install 'darwin-merger[test]'      # 含 pytest
```

状态：v0.3 设计已冻结；发布的 0.1.x 包实现了本文描述的合并内核。

---

## 1. 范围

| 库内职责 | 库外职责（调用方负责） |
| --- | --- |
| 两阶段合并：谱系内证据归约，然后跨谱系裁决 | 发现文件、读取 parquet、时间切片缓存 |
| 可选 `source_id` 谱系标签；独立印证计数 | 加载 `selector.json` / `select.d` / `clean.d` |
| 帧权重、逐字段逐谱系权重覆盖、三种冲突策略 | 日期过滤、交易日历、代码规范化 |
| 可配置数值容差与值比较器 | 写 parquet/manifest/done、CLI、退出码、调度 |
| 数据 + 可信度列 + 可序列化报告（含内容指纹） | 派生字段、公式、`expect_zero`（按决策排除） |

帧可携带可选的 `source_id`。同一谱系的帧先合并，其内部分歧会降低该来源在该字段上的权重；不同谱系视为独立见证，高可信度共识至少需要两个谱系。单帧内的重复行保留第一行，并在报告中计数。

---

## 2. 最小用法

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

---

## 3. 核心契约

| 对象 | 职责 |
| --- | --- |
| `MergeContract` | 有序的 `keys` 与 `columns`；键必须包含在列中；`_dm_` 前缀保留 |
| `InputFrame` | 清洗后的 DataFrame，含 `name`、`weight` 与可选 `source_id` 谱系标签 |
| `MergeRequest` | `frames`、`contract`，可选 `policy` 与 `options`；帧名必须唯一 |
| `MergePolicy` | 冲突策略、容差、比较器、字段覆盖、谱系内惩罚与共识阈值 |
| `MergeOptions` | 可信度列名、缺失列告警与按键排序 |
| `MergeResult` | `data`（DataFrame）+ `report`（`MergeReport`） |
| `MergeEngine` | `merge(request) -> MergeResult` |

`MergeError`、`MergeConfigError`、`MergeInputError`、`MergeDataError` 是类型化失败：contract 或 policy 非法属于配置错误，帧非法属于输入错误，没有可用行属于数据错误。

输出列严格是 `contract.columns` 后接可信度列（默认 `_confidence`）。行默认按键值首次出现顺序取并集；`sort_by_keys=True`（默认）时排序。帧中缺失的列填 `pd.NA`，并记入 `report.warnings`。

---

## 4. 合并语义

引擎分两阶段执行：

1. **谱系内** —— 对每个 `(行, 字段, source_id)` 按比较器分组。若同一谱系内部出现分歧，高权重值胜出，但候选被标记 `intra_conflict`，其有效权重乘以 `intra_penalty`（默认 `0.5`）。
2. **跨谱系** —— 再次对值分组。每组按有效权重之和、最佳成员权重、帧顺序排序。胜出组中每个不同谱系都算作独立支持。

省略 `source_id` 时，每帧各自成为独立谱系；否则同一标签的所有帧视为同一来源的重复证据。

`FieldPolicy` 按值列覆盖配置：

```python
from darwin_merger import FieldPolicy, MergePolicy, Tolerance

policy = MergePolicy(
    on_conflict="take_priority_and_flag",
    tolerance=Tolerance(abs=0.01, rel=1e-4),
    intra_penalty=0.5,
    min_lineages_for_consensus=2,
    field_policies={
        "volume": FieldPolicy(
            weights={"baostock": 1.2},        # 放大该谱系权重
            tolerance=Tolerance(abs=0.5),     # 字段级相等阈值
            on_conflict="null_if_conflict",   # 字段级冲突策略
        ),
    },
)
```

冲突策略：

| `on_conflict` | 结果 |
| --- | --- |
| `take_priority` | 保留胜出值 |
| `take_priority_and_flag` | 保留胜出值，并在报告中记录冲突 |
| `null_if_conflict` | 把冲突值替换为 `pd.NA` |

单元格可信度：

| 可信度 | 含义 |
| --- | --- |
| `high` | 无冲突，且支持谱系数不少于 `min_lineages_for_consensus` |
| `medium` | 无冲突，但谱系数不足 |
| `low` | 跨谱系冲突、谱系内分歧或完全平局 |
| `missing` | 没有候选值，或触发 `null_if_conflict` |

行级可信度列取所有值列中最低的一档。

---

## 5. 审计报告

`result.report.to_dict()` 是可 JSON 序列化的嵌套字典，包含：

- `rows`、`frame_rows`、`frame_unique_rows`、`duplicates_removed`
- `sources`、`lineage_count`、`field_source_usage`
- `intra_conflicts`、`conflicts`（数量、来源、策略、类型）
- `consensus`、`confidence_counts`、`warnings`
- `fingerprint`：contract、policy、options 与帧内容的 SHA-256 摘要；相同输入重跑结果一致

有了报告，无需重新读取源帧即可复现和解释一次合并。

---

## 6. 文档与示例

- [设计文档](docs/design.cn.md)：边界、证据语义、可信度模型与已拍板决策
- [Select 阶段代码梳理](docs/select-stage-code-walkthrough.cn.md)：被泛化代码的源码级记录
- [示例](examples/README.cn.md)：六个无需文件 I/O 与网络的运行脚本

| 示例 | 说明 |
| --- | --- |
| `01_quick_start.py` | README 示例：双谱系、容差与字段权重覆盖 |
| `02_complement_columns.py` | 行并集与缺失列填 `pd.NA` |
| `03_conflict_policies.py` | 同一冲突在三种 `on_conflict` 策略下的结果 |
| `04_lineage_weights.py` | `source_id`、`FieldPolicy` 权重与谱系内惩罚 |
| `05_duplicates_and_audit.py` | 重复行移除与审计报告字段 |
| `06_custom_comparator.py` | 自定义 `ValueComparator` 做大小写不敏感比较 |

---

## 7. 测试

```bash
uv run --extra test python -m pytest -q
# 或：python -m pytest -q
```

测试覆盖合并语义、边界情况、校验、README 片段、示例脚本执行与双语文档契约。

---

## 8. 许可

MIT，见 [LICENSE](LICENSE)。
