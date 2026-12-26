---
name: human-review-only
description: 人工复核节点。暂停流并等待人工放行/驳回，是治理铁律的强制门禁。
metadata:
  type: skill
  industry: generic
---

# 人工复核节点 (human-review-only)

## 用途
在 SOP 流程中插入强制人工复核门禁。流在此暂停，等待操作员放行或驳回。

## 行为
- 挂起当前 stage，向审核队列投递待复核 payload
- 操作员放行 → 流继续；驳回 → 流终止并回写原因
- 任何行业 SOP 至少含 1 个此类节点，绝不全自动承诺

## 约束
- 不执行任何业务写操作，仅做门禁
- 与 channels 的 require_human_approval 机制对接（企微/桌面微信强制开启）
