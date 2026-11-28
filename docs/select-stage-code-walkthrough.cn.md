# darwin-fetch Select 阶段代码梳理

English · [简体中文](select-stage-code-walkthrough.cn.md)

> 目的：以源码为准记录现有 select 阶段的工作方式，作为 `darwin-merger` 设计的输入。这里刻意描述**现状**（包括缺陷），而不是新库期望的行为。
> 范围：`scripts/select.py`、`scripts/select_batch.sh`、`scripts/lib/select_common.sh`、`scripts/utils/select_{deps_scan,done_scan}.py`、`scripts/utils/select_wrapper.sh`，以及 `src/darwin_fetch/selectors/**`。切片缓存脚本（`slice_hist.sh`、`slice_parquet.py`）仅在与 select 消费边界处涉及。

---

## 1. 文件清单

| 文件 | 行数 | 职责 |
|---|---:|---|
| `scripts/select.py` | 116 | CLI 门面：bootstrap → `Selector()` → 参数解析 → `select()` → 退出码 |
| `scripts/select_batch.sh` | 94 | 批量入口：两轮 CLI 解析，然后调 `select_run` |
| `scripts/lib/select_common.sh` | 715 | 差异集扫描、worker 编排、缓存准备、ct 隔离黑名单 |
| `scripts/utils/select_wrapper.sh` | 192 | 单任务包装：幂等检查、临时 done/manifest、原子提升 |
| `scripts/utils/select_done_scan.py` | 140 | 扫描 `data/done/select/**` → `(date, ct, input_latest_mtime)` |
| `scripts/utils/select_deps_scan.py` | 155 | 扫描 `select.d/*.json` 的 `depends_on` → `(st, exchange, dep, lags, source)` |
| `selectors/selector.py` | 708 | 门面/编排：两阶段、指纹、结果比对抑制、写盘 |
| `selectors/settings.py` | 174 | `selector.json` 加载，模块级缓存 |
| `selectors/config.py` | 324 | `Contract` = Clean 契约 + `select.d/{ct}.json` 叠加 |
| `selectors/context.py` | 216 | `InputFile`、`SelectContext`、路径推导 |
| `selectors/report.py` | 198 | 纯函数构造 manifest（不碰 IO） |
| `selectors/result.py` | 206 | `SelectOutput` / `SelectResult`，状态与退出码语义 |
| `selectors/exceptions.py` | 64 | 异常 → 退出码映射（1/2/5/6/7） |
| `selectors/stages/normalize.py` | 481 | Step 0 输入枚举 + Step 1 单文件归一 |
| `selectors/stages/intra_merge.py` | 241 | Step 2 同源合并与一致性标记 |
| `selectors/stages/cross_merge.py` | 312 | Step 3 跨源选值与统计 |
| `selectors/stages/derive.py` | 510 | 阶段 2 派生契约执行（新库范围外） |
| `selectors/stages/formula.py` | 360 | 公式编译/求值与拓扑排序（新库范围外） |
| `selectors/actions/print_select_types.py` | 48 | `--list_types` CLI action |
| `selectors/selector.json` | 55 | 全局设置 |
| `selectors/select.d/stk_base.json`、`stk_close.json` | 14 / 60 | Select 专属契约模板 |

`darwin-fetch/tests/` 中**没有任何 selectors 单元测试**；当前正确性依赖批量运行与 manifest 人工核查。

---

## 2. 整体架构与数据流

```
scripts/select_batch.sh  （调度；不进新库）
    └─ select_common.sh：扫 E/D → 差异集 F → worker_run → select_wrapper.sh
                                                        └─ scripts/select.py
                                                            └─ Selector.select(args)
                                                                ├─ 加载设置 + Clean/Select 契约
                                                                ├─ 阶段 1（多源合并）
                                                                │   Step 0  enumerate_inputs()
                                                                │   Step 1  normalize_file()      每个输入文件
                                                                │   Step 2  merge_source()        每个源
                                                                │   Step 3  merge_sources()       跨源
                                                                │   Step 4  _write_all()          parquet + manifest + done
                                                                └─ 阶段 2（派生）
                                                                    derive() → formula/拓扑/expect_zero → _write_all()
```

两阶段共用写盘路径，但输入路径完全不同：

- **阶段 1**：把某个 `clean_type` 在某交易日的多个清洗后文件合并。输入来自 `data/clean/{ct}/{source}/{date_key}/`，且**必须经时间切片缓存**；绝不直接读 N 个 symbol 文件。
- **阶段 2**：从已产出的 `data/select/` parquet 通过公式与时滞依赖派生新 `clean_type`，不走缓存，也不读 clean 目录。

退出码（与 clean 阶段对齐）：`0` 成功、`1` 业务失败、`2` 配置错误、`5` 跳过/无输入、`6` 跳过/输出已存在、`7` 缓存不可用、`130` 用户中断。

---

## 3. 配置体系

三层配置，均通过 `darwin-config` 全局树读取：

1. **`selector.json`**（挂载点 `selector`）——全局设置：
   - `cli_args`：供 `darwin-cli` 消费的参数声明，含 `--list_types` action；
   - `output.base_dir = "data/select"`；`cache.base_dir = "data/cache"`；
   - `exclude_clean_types = ["stk_xm"]`：分钟级数据不按交易日消费，直接拒绝（exit 2）；
   - `source_priority = ["tushare", "baostock", "ftshare", "tickflow", "ohlcvault"]`；
   - `on_conflict = "take_priority_and_flag"`，另允许 `take_priority`、`null_if_conflict`；
   - `field_override`：解析并校验，但**合并代码从未使用**；
   - 设置缓存在模块级 `_LOADED` / `_SETTINGS`，因为 `add_config` 不幂等。
2. **`clean.d/{ct}.json` + `clean.d/stk_base.json`**——经 `cleaners.contract.load_contract` 读取，提供 `fields / output / sort / types`。`sort` 同时充当两个合并阶段的**行标识键**（`list(sort.keys())`）。
3. **`select.d/{ct}.json`**——按类型的可选叠加层。`stk_base.json` 是通过 `_imports` 引入的模板；`{ct}.json` 用 `_mount: selector.select_type` 与 `_merge: ${_self.base}`。主要键：`preconditions`、`depends_on`、`fields`（只有带 `formula` 的条目才成为派生字段）、`expect_zero`、`tolerance`、`output`、`sort`、`first_row_policy`、`on_prev_missing`。`depends_on` 非空即为派生契约（阶段 2）；阶段由契约推断，显式 `--stage` 与契约不一致时报错。

每个 `(date, ct)` 的路径约定：`data/select/{date}/{ct}/{ct}.parquet`，同目录 `_manifest.json`；`data/done/select/{date}/{ct}.json`。阶段号写在 done 内容里，不进路径。

---

## 4. 批量调度（上游，不迁移）

- `select_scan_stage1`：期望集 `E`（`clean_parquet_scan.py` 输出 `date, ct, max_mtime`）与完成集 `D`（`select_done_scan.py` 输出 `date, ct, input_latest_mtime`）比对。`--newer` 时 `E > D` 才跑，`--all` 忽略 `D`。`--date`、`--start_date`、`--end_date`、`--clean_type`、`--limit` 过滤差异集。
- `select_scan_stage2`：`select_deps_scan.py` 输出 `(st, exchange, dep_st, lags, source)`。派生类型的日期范围来自 `source: true` 的基表；依赖 mtime 取 `lag=0`（当日）与 `lag=1`（`trade_dates.py` 给出的前一交易日）中的最大值。因为有 DAG 依赖，阶段 2 串行（`--max-parallel 1`），阶段 1 有界并发（默认 4）。
- `select_prepare_slice` 在阶段 1 前对本批所有 ct 跑一次 `slice_hist.sh`。worker 返回 7 就把该 ct 写入**隔离名单**，本批剩余日期直接跳过，避免几千个日期反复撞同一堵墙（每次都要 stat 几千个文件）。
- `select_wrapper.sh` 做幂等检查（done 为 `success`/`skipped` → 6；`skip.*` 存在 → 5；`failed` → 重跑），写临时 done/manifest，调 `select.py`，然后按退出码提升临时文件（0/6）、写 `skip.*`（5）或 `fail.*`（其他）；`--fake` 抑制一切落盘。

这些全是编排与持久化，不属于合并库。

---

## 5. 阶段 1 细节

### 5.1 Step 0 — 输入枚举（`normalize.py`）

`enumerate_inputs(ct, D, clean_base, cache_base, stats)` 只扫描 `date_key` 覆盖 `D` 的 `data/clean/{ct}/{source}/{date_key}/` 目录（`YYYYMMDD` 或 `start_end`），不做全树遍历。每个目录三种出口：

| 条件 | 结果 |
|---|---|
| 目录里恰好 1 个 parquet | `cat = classify_cat(date_key, stem)`，直读（`stats.single += 1`） |
| 多文件，存在 `_slice.json` 且 `rows_by_date[D]` 已登记、`{D}.parquet` 存在 | `cat = "cache"`，只读当日子文件（`stats.hit += 1`） |
| 多文件，marker 缺失/损坏/日文件丢失 | `stats.unusable.append(source/date_key)` → `Selector` 抛 `SelectorCacheUnavailableError`（exit 7） |

已登记但当天无数据记为 `no_date`，直接跳过。**读侧刻意不判新鲜度**：算“目录内最新文件 mtime”每个任务要几千次 `stat`；新鲜度由 `slice_hist.sh` 独家负责，并在批处理前重切过期目录。marker 按 `(path, mtime_ns)` 在进程内最多解析一次，缓存上限 64 项。

### 5.2 Step 1 — 单文件归一

`normalize_file(inp, D, contract)`：

1. 只读 `columns = output + ["trade_date"]`；失败后回退整文件读取（缺列稍后补）；
2. 筛 `trade_date == D`。兼容 `datetime64`（`strftime("%Y%m%d")`）、`object`/`str`（去 `-`）、`StringDtype`；
3. 列对齐 `contract.output`：缺列补 `pd.NA` + warning；多列丢弃；
4. 按 `contract.fields[col].type_def.converter` 归一 dtype：
   - `string` → `astype("string")`；原 dtype 是数值则告警；
   - `numeric` → `pd.to_numeric(errors="coerce")` → `float64`；`type == "boolean"` → `round().astype("Int8")`；转换后非空减半以上则告警；
   - `timestamp_ms` → 转数值 → `float64`；
   - 未知 converter → 告警，保持原样；
5. 不做值校验（`high >= low` 等已在 clean 做过），也不假设各文件行数或行序相同。

### 5.3 Step 2 — 源内合并（`intra_merge.py`）

`merge_source(source, dfs, contract) -> SourceFrame`：

- 行键 = `contract.sort.keys()`；`sort` 为空时兜底 `["symbol", "trade_date"]`（代码注释指明这是 Clean 契约的问题，Select 不校验）。值列 = `output - key`。
- 每个文件先 `drop_duplicates(subset=key, keep="first")`——**静默去重，无策略开关**。
- 单文件：所有字段标记 `consistent`，输出即去重后的帧。
- 多文件：非键列加后缀 `__i`，按 key 做 outer join。逐字段用 `_classify_row` 对每行分类：
  - `consistent`：非空值 ≤1（没有可比对象）；
  - `inconsistent`：非空值中 ≥2 个不同值；
  - `has_null`：非空值一致，但部分文件为 null。
- 字段整体状态：任一行 `inconsistent` → `inconsistent`；否则任一行 `has_null` → `has_null`；否则 `consistent`。`intra_inconsistent[field]` 记录涉及的 symbol 供审计。
- 合并值 = `vals.bfill(axis=1).iloc[:, 0]`，即**取第一个非空，不裁决**；即使不一致也保留值，留给跨源阶段降级使用。

### 5.4 Step 3 — 跨源合并（`cross_merge.py`）

`merge_sources(frames, contract, settings) -> MergedFrame`：

- 每源非键列加 `__{source}` 后缀，按 key outer join → 行集取**并集**而非交集；
- `source_rows`：各源行数；`source_unique_rows`：只在一个源出现的 symbol 数（按 `symbol` 或首个 key 列做集合差）；
- 每个值字段逐行处理：
  - 收集各源非空候选 `(source, value)`；
  - **可信源** = `intra_status[field] != "inconsistent"` 的源；
  - `_pick_value` 按 `source_priority` 排序候选（未列出的源排最后，稳定排序），取第一个非空；
  - 有其他可信候选与选中值相同 → `consensus`；有不同 → `conflict`；
  - **没有任何可信候选**时，兜底使用不一致源的值并告警（贯彻“不丢数据”原则）；
  - 相等判断用 `darwin_fetch.utils.values.values_equal`：缺失值相等；数值 `abs(a-b) <= 0.01`（A 股 tick size）**或**相对差 `<= 1e-4`；字符串/bool/日期严格相等。tick size 是业务常量，不能进通用库。
- 冲突策略：`take_priority`（静默）、`take_priority_and_flag`（默认，取值 + 告警 + `conflicts` 统计）、`null_if_conflict`（选中值与来源都置空）；
- 统计：`field_source_usage[field][source] = 行数`、`conflicts[field] = {count, sources, strategy}`、`consensus[field] = 行数`，以及 warnings；
- 结果只保留 key + output 列，`RangeIndex`。

### 5.5 Step 4 — 写盘（`selector.py::_write_all`）

- 按 `contract.sort`（dict 顺序即优先级）用 `kind="stable"` 排序；缺的排序列忽略；
- 用 `DataFrame.equals` + 列顺序 + 长度比较旧 parquet 与新帧。若完全一致则**抑制更新**：不替换 parquet、不写 manifest，只在 done 里写 `changed=False` 并刷新 `input_fingerprint` / `output_hash`；
- 否则原子写 parquet（`.tmp` → `replace`），更新 `output_hash`，写 manifest 与 done；
- `input_fingerprint`（阶段 1）是排序后 `(source, cat, date_key, rel_path, mtime, size)` 的 SHA-256——基于 mtime 而非内容；`output_hash` 是 parquet 文件字节的 SHA-256；
- manifest（`schema_version=2`）记录行数、来源分布、源内不一致、冲突、共识、dtype 告警、warnings 与输入清单。`build_missing_manifest` 输出可审计的“为何没产出”记录。

---

## 6. 阶段 2 — 派生类型（仅用于边界判断，不迁移）

- `depends_on` 条目：`{clean_type, lag ∈ {0,1}, source: bool}`。基表 = 第一个非空的 `source: true` `lag:0` 输出（兜底：第一个非空 `lag:0`）；
- `t-1` 解析：先查 `trd_calendar` parquet（`is_open == 1` 且日期 `< D` 的最大值），再找最新的 `data/select/{date}` 目录，都没有则按 `on_prev_missing` 处理；
- 依赖按 `symbol` 对齐到基表行序（`drop_duplicates(keep="first").set_index("symbol")` + `map`），公式中以 `_deps["{ct}@lag{N}"]["{field}"]` 访问；裸字段为 `_self["field"]`；
- `formula.py` 通过三遍正则与 `__P{n}__` 占位符编译 `ct(t-1).field`、`ct.field`、`field.isna()` 和裸字段，再用 `{"__builtins__": {}, "pd": pd, "np": np, "abs": abs}` 做受限 `eval`。字段依赖用 Kahn 算法拓扑排序，环依赖抛 `FormulaError`；
- `expect_zero` 求值表达式，记录 `zero_pct` / `abs_max`，非零行告警；`first_row_policy=drop` 删除 `close_prev` 为空的行；输出最终投影到 `contract.output`；
- 该阶段是业务派生（时间序列、交易日历、字段公式），不是数据合并。新库不应迁移。

---

## 7. 耦合点与已知缺口

**对 darwin-fetch / 其他库的耦合**

1. `darwin-config`：全局配置树、`add_config`（不幂等）、`get_config`；`darwin-cli` 的 actions 与 `cli_args`；
2. `cleaners.contract`：提供 `fields/output/sort/types`，间接定义行键；
3. `darwin_fetch.utils.bootstrap`：`PROJECT_ROOT`、`PACKAGE_ROOT`、`to_rel`、logger；
4. 文件系统布局：`data/clean`、`data/cache`、`data/select`、`data/done`，以及外部生产者 `slice_hist.sh`；
5. 业务标识：`clean_type`、`trade_date`、`source`、`symbol`、交易日历；
6. `values_equal` 写死 A 股 tick size（0.01）与相对容差（1e-4）；
7. `selector.py` 负责全部持久化与退出码；合并阶段本身除日志外是纯函数。

**观察到的缺口 / 粗糙之处**

- 仓库里没有任何 selectors 单元测试；
- `field_override` 被解析并出现在 `--check` 输出中，但从未影响选值；
- 源内重复键被静默丢弃（`keep="first"`），跨源合并也没有按行键去重；
- 跨源选值是**逐行 Python 循环**（`for idx in merged.index`），几千行可接受，百万行不可行；
- “不一致源兜底”会注入已被判定为不可靠的值，显式的信任策略会更清晰；
- `input_fingerprint` 用 mtime，内容不变但重写文件会被视为变更；`output_hash` 依赖 parquet 字节格式；
- 阶段 2 `--check` 只打印契约元信息，不执行也不预演 `derive()`；
- `_MARKER_CACHE` 是进程级全局，按 marker mtime 作键；同纳秒重写是理论风险，增长已用 64 项上限控制；
- `SelectorDataEmptyError` 声明但从未抛出；空结果会写盘并报 `empty`；
- `--stage` 要与 `contract.is_derived` 校验，但阶段完全由契约决定，这个参数基本冗余；
- `classify_cat` 区分 `daily/hist/single`，但只用于 manifest 审计，不影响合并行为。

---

## 8. 迁移到 darwin-merger 的取舍

| 现有逻辑 | 新库处理 |
|---|---|
| `intra_merge.merge_source`（outer join、一致性标记、首个非空） | **迁移并泛化**：通用 key/列、显式重复策略，去掉 source/clean_type |
| `cross_merge.merge_sources`（优先级选值、共识/冲突、策略、统计） | **迁移并泛化**：可注入策略与比较器，去掉业务容差 |
| `values.values_equal` | **迁移为通用可配置比较器**；去掉 A 股 tick 常量 |
| `normalize._align_columns` / `_unify_dtypes` | **不作为清洗迁移**；库只对齐声明列并检查前置条件 |
| `normalize.enumerate_inputs` / 缓存逻辑 / `slice_hist.sh` | **不迁移**（上层负责输入发现） |
| `selector.py` 写盘路径、指纹、done/manifest | **不迁移**（上层持久化）；如幂等需要，可保留一个内容指纹辅助函数 |
| `settings.py` / `config.py` / `select.d` / `selector.json` | **不迁移**；上层构造值对象注入 |
| `derive.py` / `formula.py` / 交易日历 | **不迁移**（业务派生） |
| `report.py` / `result.py` / `exceptions.py` | **迁移概念**：统计项都有真实写入方、结果为数据 + 报告、精简异常层级且无退出码 |
| 批量脚本 / wrapper / CLI actions | **不迁移** |
