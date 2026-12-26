---
name: load-forecast-zh
description: 负荷与供需预测。基于历史与实时数据预测短中期负荷缺口与可再生出力。
metadata:
  type: skill
  industry: energy
---

# 负荷预测 (load-forecast-zh)

## 用途
预测未来窗口的负荷曲线与发电出力，识别供需缺口。

## 输出
- 负荷预测序列、缺口窗口、置信区间

## 约束
预测不得作为下发指令；需经调度阶段与人工复核。
