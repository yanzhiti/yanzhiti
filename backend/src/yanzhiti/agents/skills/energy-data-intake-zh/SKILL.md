---
name: energy-data-intake-zh
description: 能源数据汇聚。采集负荷、发电出力、电价与碳强度数据，归一化为调度输入。
metadata:
  type: skill
  industry: energy
---

# 能源数据汇聚 (energy-data-intake-zh)

## 用途
把分散在 SCADA/EMS/市场接口的负荷、发电、电价、碳强度数据归一化。

## 输出
- `load`/`generator`/`grid` 实体快照 + 当前碳强度

## 约束
仅采集与归一化，不做任何下发。
