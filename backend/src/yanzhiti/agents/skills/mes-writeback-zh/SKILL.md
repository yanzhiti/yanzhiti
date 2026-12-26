---
name: mes-writeback-zh
description: MES 下发。将已通过人工复核的工艺改动安全下发到 MES/PLC。
metadata:
  type: skill
  industry: manufacturing
---

# MES 下发 (mes-writeback-zh)

## 用途
在人工复核节点放行后，把工艺改动下发到制造执行系统。

## 约束（治理铁律）
- 仅在 `human_review` 节点已由人工放行后调用
- 遵循基因定律 `law_mes_review`：无确认禁止改产线参数
- 下发后回读确认并写回执行结果
