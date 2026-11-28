# 示例

[English](README.md) · 简体中文

所有示例均可在仓库根目录直接运行，不需要文件 I/O 或网络：

```bash
uv run --extra test python examples/01_quick_start.py
```

如果未安装包、直接用 `python` 运行，请设置 `PYTHONPATH=src`。`tests/test_examples.py` 会执行每个脚本并断言退出码为 0。

| 示例 | 说明 |
| --- | --- |
| `01_quick_start.py` | README 示例：双谱系、容差与字段权重覆盖 |
| `02_complement_columns.py` | 行并集与缺失列填 `pd.NA` |
| `03_conflict_policies.py` | 同一冲突在三种 `on_conflict` 策略下的结果 |
| `04_lineage_weights.py` | `source_id`、谱系内惩罚与字段权重覆盖 |
| `05_duplicates_and_audit.py` | 重复行移除与审计报告字段 |
| `06_custom_comparator.py` | 自定义 `ValueComparator` 做大小写不敏感比较 |

注意：

- 所有脚本只使用内存中的 DataFrame，不写磁盘。
- `04_lineage_weights.py` 展示谱系内冲突如何先把该来源权重减半，再参与跨谱系裁决。
- 语义背景见[设计文档](../docs/design.cn.md)。
