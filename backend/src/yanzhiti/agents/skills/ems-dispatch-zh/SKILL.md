---
name: ems-dispatch-zh
description: EMS 下发。将已通过人工复核的低碳调度方案下发到能量管理系统。
metadata:
  type: skill
  industry: energy
---

# EMS 下发 (ems-dispatch-zh)

## 用途
在人工复核放行后把调度指令下发到 EMS。

## 约束（治理铁律）
- 仅在 `human_review` 节点放行后调用
- 遵循基因定律 `law_ems_review`：无确认禁止切负荷
- 下发后回读确认
