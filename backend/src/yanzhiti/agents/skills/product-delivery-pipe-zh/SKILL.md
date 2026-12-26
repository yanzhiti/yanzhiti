---
name: product-delivery-pipe
description: "产品交付流水线：一句需求 → 调研问卷 → 竞品拆解 → PRD（六角色评审门，否决自动复评）→ 埋点方案。产物落盘 artifacts/，跨阶段交接摘要 + 决策登记册保证零人工搬运。由 pipeline_runner 执行。"
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🏭"
    requires: {}
---

# Product Delivery Pipeline

本目录是**流水线定义**（pipeline.yaml），不是提示词技能。
执行入口：

```
# HTTP
POST /api/market/pipeline/run  {"pipeline_slug": "product-delivery", "inputs": {"goal": "..."}}

# CLI
python -m yanzhiti.agents.skills.pipeline_runner run product-delivery --goal "<一句话需求>"
```

运行目录布局（`~/.yanzhiti/pipeline_runs/<run_id>/`）：

| 文件 | 说明 |
|------|------|
| `artifacts/NN-<stage>.md` | 各环节落盘产物 |
| `NN-<stage>.review-K.json` | 第 K 轮评审结论 |
| `state.json` | 断点续跑状态 |
| `ledger.json` | 决策登记册（D1..Dn / R1..Rn 可追溯） |
| `report.md` | 最终报告（阶段状态 + 阻断项覆盖检查） |

未注入 completer 时以结构模式跑通全链（占位工件），便于冒烟验证。
