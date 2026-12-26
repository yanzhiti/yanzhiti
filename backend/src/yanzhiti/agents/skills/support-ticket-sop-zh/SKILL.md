---
name: support-ticket-sop
description: 客服工单行业 SOP。从钉钉收取工单，多 Agent 协作诊断，人工复核后通过微信回复客户，替代原客服团队的工单处理流程段。
metadata:
  type: sop
  industry: support
---

# 客服工单流 (support-ticket-sop)

## 用途
替代企业内"收工单 → 诊断 → 回复"的客服流程段，保留人工复核以兜底风险。

## 触发条件
- 钉钉收到客户工单
- 需多角色协作诊断并给出回复

## 流程
1. **intake**：通过钉钉渠道收取工单（无人工复核）
2. **diagnose**：多 Agent 协作诊断（无人工复核）
3. **review**：人工复核诊断结论（**人工复核节点**）
4. **reply**：通过微信 MCP 回复客户（无人工复核）

> 本 SOP 遵循治理铁律：至少含 1 个人工复核节点，绝不全自动承诺。
