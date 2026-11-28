# darwin-merger 设计文档（v0.3）

English · [简体中文](design.cn.md)

> 状态：v0.3，用户已拍板。本文即实现契约。
> v0.3 恢复**轻量"来源"概念**作为证据谱系标签，并恢复逐字段权重覆盖；但**不**把旧的两级流水线实现成两套独立算法。

---

## 1. 定位

darwin-merger 是一个**纯内存合并引擎**：接收 N 份已清洗 DataFrame，按声明的行键对齐，产出一份更可信数据——缺失的行、列被互补，每个字段的值按显式策略裁决，结果附带可信度字段与审计报告。

一句话职责：**N 份已清洗帧（带权重与谱系标签）→ 对齐行列 → 源内证据归约 → 源间加权裁决 → 一份数据 + 可信度 + 报告**。

本库是 darwin-fetch `select` 阶段 Step 2（`intra_merge`）与 Step 3（`cross_merge`）的通用化、去业务化内核，不是整个 select 阶段的替代品。

### 1.1 设计目标

| 目标 | 含义 |
|---|---|
| 正确性 | 显式行键与策略；确定性 tie-break；报告中每个统计项都有真实写入方 |
| 信任显式化 | 帧权重、逐字段覆盖、冲突策略、比较器全部注入，不硬编码 |
| 独立性显式化 | `source_id` 记录证据谱系；同一谱系的一致不算独立佐证 |
| 无业务逻辑 | 核心不含 `clean_type`、交易日、symbol、交易日历、tick size |
| 内存化、确定性 | 收 DataFrame，返回 DataFrame + 可序列化报告；相同输入与策略 → 相同输出与指纹 |
| 最小接口面 | 一个引擎、少量值对象、一个比较器协议；无插件、无配置加载器、无 CLI |

### 1.2 非目标（明确排除）

- 读 parquet 或任何文件格式；发现文件；判新鲜度；时间切片缓存；
- 加载 `selector.json` / `select.d` / `clean.d` 或任何配置文件；调用方构造值对象；
- 按日期过滤行、交易日历推理、symbol 标准化——合并前完成清洗；
- 派生字段、公式、`expect_zero`、时滞/t-1 解析（`derive.py` / `formula.py`）；按拍板排除；
- 写 parquet/manifest/done、幂等、断点、CLI、退出码、批量调度；
- 迭代式真值发现、D-S 证据理论、自动谱系推断。输入 DataFrame 不含溯源链路，`source_id` 由调用方声明；
- 跨字段一致性约束。裁决的基本单位是单个单元格（行 × 字段）。

---

## 2. 与现有代码的边界映射

| 现有逻辑 | 处理 |
|---|---|
| `stages/intra_merge.py`：按源 outer join 与 `consistent/has_null/inconsistent` 标记 | **迁移为阶段一**并泛化：分组由调用方声明的 `source_id` 驱动，产出的状态是可靠性信号而非硬信任过滤 |
| `stages/intra_merge.py`：`drop_duplicates(keep="first")` | **保留为固定规则**：单帧内重复行保留首行，次数计入报告；不暴露策略旋钮 |
| `stages/cross_merge.py`：按 key outer join、优先级选值、共识/冲突、来源使用统计 | **迁移为阶段二**并泛化：优先级变为有效权重（帧 × 字段 × 源内惩罚）；比较器与冲突策略注入 |
| `stages/cross_merge.py`：基于 `intra_status` 的可信候选过滤 | **替换为权重惩罚**：源内不一致只对该字段该源降权，不丢值 |
| `utils/values.py::values_equal` | **迁移为可配置比较器**；其数值容差保留为默认 `Tolerance` |
| `stages/normalize.py`：列对齐 | **保留为最小前置对齐**（契约声明但缺失的列补 NA）；不做 dtype 转换 |
| `stages/derive.py`、`stages/formula.py` | **不迁移**（用户拍板） |
| `config.py`、`settings.py`、`select.d`、`selector.json` | **不迁移**；调用方构造值对象 |
| `selector.py`：写路径、mtime 指纹、done/manifest | **不迁移**；报告提供基于内容的指纹供调用方写 manifest |
| `select.py`、批量脚本、wrapper、CLI actions | **不迁移** |

### 2.1 为何保留两个阶段，但不实现成两套算法

一个来源（如 `tushare`）可能产生多份帧（时间切片或拆分输出）。存在两类语义不同的证据：

1. **源内**：这个源是否自洽？不自洽是源的*可靠性*信号。
2. **源间**：独立谱系是否一致？一致是关于事实的*佐证*信号。

把它们压成一个无差别的 `conflict` 计数会丢失独立性信息：同一上游的 N 份帧仍只是一个独立见证人。但两者的*机制*几乎一样——按 key 对齐、按列对齐、逐单元格收集非空候选、按比较器分组等值、选出胜者。因此 v0.3 使用**同一个合并原语调用两次**（先按谱系分组、再跨谱系视图），只在证据解释上不同，而不是维护两套算法。

---

## 3. 架构

```mermaid
flowchart LR
    subgraph Upper["调用方（darwin-fetch / 其他应用）"]
        A1["加载文件，构造 InputFrame(data, weight, source_id)<br/>与 MergeContract + 策略"]
        A2["持久化数据 / 报告（manifest）、CLI、调度"]
    end
    subgraph Lib["darwin-merger（本库）"]
        B1["MergeRequest"]
        B2["Validator<br/>键、列、权重、名称、策略"]
        B3["Aligner<br/>逐帧去重、缺失列补齐、outer join"]
        B4["阶段一 IntraSource<br/>逐 source_id 一致性 + 可靠性"]
        B5["阶段二 InterSource<br/>谱系计数 + 加权裁决"]
        B6["Confidence + Report<br/>标记、统计、内容指纹"]
    end
    A1 --> B1 --> B2 --> B3 --> B4 --> B5 --> B6
    B6 -->|"MergeResult（数据 + 报告）"| A2
```

### 3.1 分层

1. **值对象层**——`MergeContract`、`InputFrame`、`Tolerance`、`FieldPolicy`、`MergePolicy`、`MergeOptions`、`MergeRequest`、`MergeReport`、`MergeResult`、异常：不可变、无 IO、无全局状态；
2. **比较器层**——`ValueComparator` 协议 + `DefaultComparator`，处理缺失值、数值容差、其他类型严格相等；
3. **引擎层**——`MergeEngine.merge(request)`：校验 → 对齐 → 阶段一 → 阶段二 → 标注可信度 → 构造报告；无文件写入副作用。

v0.3 没有 middleware 注册表、加载器与 hook；自定义比较器注入一个对象即可。

---

## 4. 数据流

```mermaid
sequenceDiagram
    participant U as 调用方
    participant E as MergeEngine
    participant V as Validator
    participant A as Aligner
    participant I as IntraSource
    participant X as InterSource

    U->>E: merge(MergeRequest)
    E->>V: 校验契约、帧、权重、策略
    V-->>E: 有序帧
    E->>A: 逐帧去重、声明列补齐、按 key outer join
    loop 每个 source_id 分组（阶段一）
        I->>I: 逐单元格收集非空候选
        I->>I: 用比较器分组等值
        I->>I: status = consistent / intra_conflict / has_null / missing
        I->>I: 取权重最高值，记录可靠性惩罚
    end
    loop 跨谱系视图逐单元格（阶段二）
        X->>X: 候选 = 每个 source_id 一个值 + 有效权重
        X->>X: 统计各值组获得的独立谱系数
        X->>X: consensus（>= 2 谱系）/ single_lineage / inter_conflict
        X->>X: 应用冲突策略，记录单元格可信度
    end
    X-->>E: 选中值 + 逐单元格可信度
    E->>E: 行可信度 = 最弱单元格；构造报告 + 指纹
    E-->>U: MergeResult(data, report)
```

---

## 5. 核心概念

### 5.1 MergeContract

- `name`：仅用于诊断标签；
- `keys: tuple[str, ...]`：复合行键，**必须非空**。没有行键就没有"同一行"的定义。darwin-fetch 中映射到 `list(contract.sort.keys())`；
- `columns: tuple[str, ...]`：输出值列及顺序；keys 必须是其子集；
- 不含 `clean_type`、日期、symbol 或来源字段。

### 5.2 输入帧与谱系

`frames: tuple[InputFrame, ...]`，`InputFrame` 包含：

- `name: str`——唯一非空标签，用于溯源与告警；
- `data: pd.DataFrame`——已清洗；
- `weight: float`——**越大越可信**；必须有限且非负；相同权重按输入顺序稳定 tie-break；
- `source_id: str | None`——可选证据谱系标签；`None` 表示该帧自成一个谱系。

规则：

- 每帧都必须含全部 key 列：缺 key → `MergeInputError`；
- `name` 重复 → `MergeConfigError`；
- 相同 `source_id` 的帧在阶段一分组；不同 `source_id`（或 `None`）的帧在阶段二互为独立见证人；
- `source_id` 由调用方声明，不从 `name` 或列内容推断；
- **单帧内的重复行**保留第一条并逐帧计入报告（`duplicates_removed`）；不暴露策略旋钮——按拍板重复行无所谓。

### 5.3 MergePolicy

```
MergePolicy
  on_conflict: take_priority | take_priority_and_flag | null_if_conflict
  tolerance: Tolerance(abs=0.01, rel=1e-4)   # 兼容旧行为默认值
  comparator: ValueComparator | None = None  # None = DefaultComparator
  field_policies: Mapping[str, FieldPolicy] = {}
  intra_penalty: float = 0.5                 # 源自相矛盾时的权重系数
  min_lineages_for_consensus: int = 2
```

- `take_priority`：取有效权重最高的值；不告警冲突；
- `take_priority_and_flag`（默认）：保留值，在报告中记录冲突，并将受影响单元格标为 `low`；
- `null_if_conflict`：冲突单元格写 NA，并标为 `missing`。

`FieldPolicy` 提供逐字段覆盖：

```
FieldPolicy
  weights: Mapping[str, float] = {}  # source_id -> 该来源帧权重的乘数
  tolerance: Tolerance | None = None # 覆盖该字段的全局容差
  on_conflict: str | None = None     # 覆盖该字段的全局冲突策略
```

阶段二候选的有效权重：

```
effective = frame.weight * field.weights.get(source_id, 1.0) * (源内冲突 ? intra_penalty : 1.0)
```

若乘数对该字段所有帧相同，就不会改变它们的相对排名，因此覆盖项按 `source_id` 键控。这样"每文件优先级"与"每字段领域权威"可组合：例如 `FieldPolicy(weights={"baostock": 1.2})` 只在 `volume` 字段上提高 baostock 的优先级。`source_id=None` 的帧统一以 `<independent>` 为键，共享该覆盖。

### 5.4 ValueComparator 与容差

```
class ValueComparator(Protocol):
    def equal(self, a: Any, b: Any, tolerance: Tolerance) -> bool: ...
```

`DefaultComparator`：

- 都缺失 → 相等；一侧缺失 → 不等；
- 都是数值（不含 bool）→ `abs(a-b) <= tolerance.abs` 或 `abs(a-b)/max(|a|,|b|) <= tolerance.rel` 时相等；
- 其他情况严格相等（`a == b`），异常视为不等。

默认 `Tolerance(abs=0.01, rel=1e-4)` 刻意沿用旧 `values_equal` 行为（用户允许默认容差）。它是全局默认，可按字段覆盖。代码里不编码"A 股 tick"语义——这两个数只是绝对与相对阈值。

### 5.5 MergeOptions

- `confidence_column: str | None = "_confidence"`——附加的可信度列名；`None` 关闭；不得与 `contract.columns` 冲突；
- `warn_on_missing_column: bool = True`——契约声明但输入帧缺失的非 key 列补 NA；可关闭告警；
- `sort_by_keys: bool = True`——输出按 key 排序保证确定性；`False` 保留 join 顺序。

### 5.6 证据语义

| 情形 | 解释 | 效果 |
|---|---|---|
| 同一 `source_id` 多帧一致 | 一个谱系自我确认 | `consistent`；**不**计共识；可信度最高 `medium` |
| 同一 `source_id` 多帧不一致 | 该源该字段不可靠 | `intra_conflict`；有效权重 × `intra_penalty`；值保留 |
| 不同 `source_id` 的帧一致 | 独立佐证 | `consensus`；≥ `min_lineages_for_consensus` 时可信度 `high` |
| 不同 `source_id` 的帧不一致 | 真正的跨源冲突 | `inter_conflict`；按有效权重与冲突策略裁决 |
| 只有一个谱系有值 | 未获佐证 | `single_lineage`；可信度 `medium` |

值组按 `(-有效权重之和, -最大单个有效权重, 首次输入顺序)` 排序。对权重求和意味着两个独立的低权重见证人可以压过一个高权重见证人，这正是"佐证"的应有含义。仍相等时回退到输入顺序，并标记为低可信度。

### 5.7 可信度

阶段二逐单元格：

| 单元格可信度 | 条件 |
|---|---|
| `high` | ≥ `min_lineages_for_consensus` 个独立谱系认同选中值，无跨源冲突，且选中源无源内冲突 |
| `medium` | 只有一个谱系有值，**或**一致来自同一谱系的多帧 |
| `low` | 跨源冲突但策略保留值、选中源存在源内冲突、或发生 tie-break |
| `missing` | 无非空候选，或冲突经 `null_if_conflict` 置空 |

行可信度 = 该行**最弱**的单元格可信度（`missing < low < medium < high`）。值不会因为是 `low` 就被丢弃；可信度列与报告负责标记。这落实用户规则"低可信度值可以用，但要标明"。

### 5.8 报告与结果

`MergeReport`（`to_dict()` 可序列化）：

- `rows`、`frame_rows`、`frame_unique_rows`（只在一个帧出现的 key）；
- `duplicates_removed`：逐帧丢弃的重复行数；
- `sources`：出现过的不同 `source_id`（含 `None`，渲染为 `"<independent>"`）；
- `lineage_count`：`{field: {"max": n, "average": f}}`——每单元格的独立谱系数；
- `intra_conflicts`：`{source_id: {field: count}}`；
- `field_source_usage`：`{field: {source_id: 选中行数}}`；
- `conflicts`：`{field: {count, sources, strategy, kind}}`，`kind` 为 `intra` 或 `inter`；
- `consensus`：`{field: rows}`；
- `confidence_counts`：按 `high/medium/low/missing` 统计的行级计数；
- `warnings`：缺失列补齐、冲突、空帧；
- `fingerprint`：按 key 排序的帧内容 + 契约/策略/选项规范序列化后的 SHA-256；与路径、写盘时间无关。

`MergeResult = { data: DataFrame, report: MergeReport }`。数据列 = `contract.columns` + 可信度列（启用时）。没有 status 字段：成功即返回结果，失败抛异常。非空输入合并后 0 行视为 `MergeDataError`。

### 5.9 异常

`MergeError` → `MergeConfigError`（契约/策略非法）、`MergeInputError`（缺 key、帧非法）、`MergeDataError`（无可用行）。不含退出码。

---

## 6. 合并语义细节

1. 校验契约、帧、权重、字段策略与选项；
2. 逐帧：按 key 去重（保留首行）并计数；声明但缺失的值列补 NA；投影到 `contract.columns`；
3. 所有帧按 key outer join → 行并集（绝不做交集）；空帧跳过并告警；
4. **阶段一——逐谱系**：按 `source_id` 分组（`None` → 每帧一组）。逐（行, 字段）收集非空候选，用比较器分组等值。若所有非空值相等 → `consistent`；否则 → `intra_conflict`，记录可靠性信号并取权重最高值。无非空值 → `has_null` 或 `missing`。产出每个（行, 字段）一个源视图值；
5. **阶段二——跨谱系**：逐（行, 字段）收集每个源视图一个候选，权重为 `帧权重 × 字段权重[source_id] × (源内冲突 ? intra_penalty : 1)`。按比较器分组等值，统计各值组的独立谱系数，排序，按冲突策略选胜者并计算单元格可信度；
6. 行可信度 = 最弱单元格可信度；附加可信度列；
7. 投影到 `contract.columns`（+ 可信度列）；按需按 key 排序；重置索引。

缺 key 或全部输入为空是错误；输入帧多余列忽略；不做 dtype 转换。

---

## 7. 公开接口草案

```python
from darwin_merger import (
    MergeEngine, MergeRequest, MergeContract, InputFrame,
    MergePolicy, FieldPolicy, Tolerance, MergeOptions,
    MergeResult, MergeReport, ValueComparator, DefaultComparator,
    MergeError,
)

contract = MergeContract(
    name="stk_ohlcv",
    keys=("symbol", "trade_date"),
    columns=("symbol", "trade_date", "close", "volume"),
)

result = MergeEngine().merge(MergeRequest(
    frames=[
        InputFrame("tushare_a", df_a, weight=1.0, source_id="tushare"),
        InputFrame("tushare_b", df_b, weight=0.9, source_id="tushare"),
        InputFrame("baostock_a", df_c, weight=0.8, source_id="baostock"),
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

模块布局（v0.3）：`contract.py`、`frame.py`、`policy.py`、`request.py`、`comparator.py`、`results.py`、`exceptions.py`、`engine.py`、`__init__.py`。公开函数与类带 docstring；内部实现保持私有。

---

## 8. 正确性与性能

| 现有问题 | 新库方案 |
|---|---|
| 静默 `drop_duplicates(keep="first")` | 固定规则 + 逐帧计数 |
| 用源级 `intra_status` 做硬信任过滤 | 保留为可靠性信号，只降权不丢值 |
| 一帧一源的隐含假设 | `source_id` 声明谱系，显式支持单源多帧 |
| 无独立佐证概念 | 共识要求 ≥ `min_lineages_for_consensus` 个不同 `source_id` |
| 无字段级权威 | `FieldPolicy.weights[source_id]` 与帧权重相乘组合 |
| 隐藏的 A 股 tick 容差 | 显式 `Tolerance`，默认 `abs=0.01, rel=1e-4`，全局与逐字段可覆盖 |
| 低可信度值被静默使用 | 可信度列 + 报告标记，值保留 |
| 基于 mtime 的指纹 | 基于 key 排序帧内容与规范配置的内容指纹 |
| 统计项无写入方 | 每个报告字段由特定步骤写入 |

v0.3 采用直观的逐字段/逐行裁决循环以保证语义清晰。目标规模为数万行 × 少量帧与字段；向量化延后到有实测需求时再做。

---

## 9. 测试策略

测试必须快、独立，不依赖 darwin-fetch 夹具。

1. **比较器**（单元）：NA 处理、bool vs 数值、abs/rel 边界、字符串严格相等、异常安全；
2. **校验**（单元）：空 key、key 不在 columns、帧重名、缺 key 列、非有限权重、可信度列冲突、非法字段策略；
3. **对齐**（单元）：重复行保留首行并计数、缺失声明列补 NA、多余列忽略、空帧跳过；
4. **阶段一**（单元）：同谱系一致记为 `consistent` 但不计共识；同谱系不一致记为 `intra_conflict` 并触发降权；`source_id=None` 各成独立谱系；
5. **阶段二**（单元）：权重优先级、逐字段权重覆盖、稳定 tie-break、谱系计数共识规则、三种冲突策略、可信度级别；
6. **引擎端到端**（golden）：互补行与列 → 预期数据与报告；行可信度聚合；不同权重下帧重排确定性；行重排指纹稳定；策略改变指纹改变；
7. **错误路径**（单元）：无帧、全空帧、非法策略、缺 key；
8. **文档/示例**（smoke）：README 示例可直接运行。

---

## 10. 迁移路线

1. 冻结值对象、比较器协议与异常；写测试 1/2/7；
2. 实现对齐与 outer join；写测试 3；
3. 实现阶段一与阶段二（共享裁决原语）；写测试 4/5；
4. 接通引擎、报告与指纹；写测试 6 与示例；
5. 补 `README.md` / `README.cn.md`、`pyproject.toml`、双语文档与可发布包骨架；持久化/CLI 仍留在 darwin-fetch。

---

## 11. 已拍板决策（v0.3）

1. `derive.py` / `formula.py` **不纳入**，本库只做合并；
2. 单帧内重复行不重要 → 保留首行，仅计数；
3. **允许默认数值容差**；`Tolerance(abs=0.01, rel=1e-4)` 兼容旧行为，全局与逐字段均可覆盖；
4. 输出增加**可信度字段**；低可信度值照用，但在数据与报告中标记；
5. **引入 `source_id`** 作为可选证据谱系标签。同谱系一致不算独立共识；同谱系不一致是可靠性信号，对该字段该源降权；
6. **恢复逐字段权重覆盖**（`FieldPolicy.weights`，按 `source_id` 键控），与帧权重、源内惩罚相乘组合；已否决"全字段统一乘数"，因为它无法改变该字段内各帧的相对排名；
7. 两个阶段**共用一个合并原语**；用户描述（"先源内合并、源间合并逻辑几乎一样"）在代码层面按字面落实。
