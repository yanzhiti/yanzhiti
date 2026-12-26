---
name: contract-approval-sop
description: 合同审批行业 SOP。从微信收取合同需求，起草 docx 初稿，经人工复核后通过钉钉审批，替代原 3 人经手的合同审批流程段。
metadata:
  type: sop
  industry: legal
---

# 合同审批流 (contract-approval-sop)

## 用途
替代企业内"收合同 → 起草 → 审批"的人工流程段，减少人力投入并保留人工兜底。

## 触发条件
- 客户在微信中发送合同起草/审批需求
- 需生成可编辑 docx 并走钉钉审批流

## 流程
1. **intake**：通过微信 MCP 收取需求（无人工复核）
2. **draft**：调用 docx 技能起草初稿（**人工复核节点**）
3. **approve**：通过钉钉渠道发起审批（**人工复核节点**）

> 本 SOP 遵循治理铁律：至少含 1 个人工复核节点，绝不全自动承诺。
