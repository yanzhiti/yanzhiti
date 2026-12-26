---
name: low-carbon-dispatch-zh
description: 低碳调度生成。在供需缺口上生成满足碳约束且可解释的调度方案。
metadata:
  type: skill
  industry: energy
---

# 低碳调度 (low-carbon-dispatch-zh)

## 用途
生成兼顾经济性与低碳的机组组合/储能调度方案。

## 流程
1. 读入预测缺口与碳强度
2. 生成候选调度（优先可再生、储能削峰）
3. 校验低碳约束（总碳排不超阈值）
4. 输出方案 + 可解释性说明

## 约束
遵循基因定律 `law_low_carbon`：方案须满足低碳约束且可解释。
