---
name: pm-master
description: "产品交付总控技能：不必记住各 pm-* 技能的名字，由它把一句需求拆成阶段链并调度执行。通常通过 product-delivery 流水线（pipeline_runner）调用；也可单独咨询排期建议。触发词包括「从调研推进到埋点」「pm-master」「跑一遍产品流程」。"
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🎯"
    requires: {}
---

# PM Master（总控）

职责：接收一句需求，规划阶段链，逐环调度，保证环环交接。

## 默认执行链

| 序 | 环节 | 技能 | 说明 |
|----|------|------|------|
| 1 | 调研 | pm-survey | 先审假设再出问卷 |
| 2 | 竞品 | pm-competitor | 四层拆解 + 对比矩阵 |
| 3 | PRD | pm-prd | MVP 收敛，可测试需求 |
| 4 | 评审 | pm-review-board | 可否决第 3 环产物 |
| 5 | 埋点 | pm-tracking | 事件须引用上游结论 ID |

## 调度规则

1. 开跑前先盘点工作区已有材料，能复用的不重做。
2. 每步产出独立文件落盘（pipeline_runner 的 artifacts 目录），
   并生成 ≤250 字交接摘要注入下一环。
3. 第 3 环挂评审门：不通过自动携带阻断项修订复评
   （默认最多 1 轮修订，可配 max_revisions）。
4. 全链结束输出 report.md：阶段状态 + 决策登记册 +
   阻断项覆盖检查。

## 使用方式

```
# 对话内
用 pm-master 从调研一路推进到埋点：<一句话需求>

# CLI 冒烟
python -m yanzhiti.agents.skills.pipeline_runner run product-delivery --goal "<需求>"
```
