---
name: industry-experts-zh
description: 中国业务/行业专家角色库（营销、法务、供应链、政务 ToG、金融、HR、产品、技术、数据等域）。当用户需要某行业专家视角、人设化输出、或想把专家库分发到 Claude Code/Cursor/Trae/WorkBuddy 等宿主时使用。由 experts.yaml 驱动，可用 expert_dispatch.py 一键生成与分发。
---

# 行业专家角色库（Industry Experts）

本 skill 提供一批**结构化中国业务专家人设**，对标 `agency-agents-zh` 的
276 个专家角色，但深度集成 YanZhiTi 的治理与记忆体系。

## 何时使用
- 用户明确要求"以某专家身份"给出建议（如"以合同审查律师视角看这份协议"）。
- 用户需要行业化、可落地的交付物（公文、PRD、8D、估值备忘录等）。
- 用户希望把专家库一键安装到外部 AI 编程宿主（多工具分发）。

## 机制
1. 角色定义集中在 `experts.yaml`（身份/职责/工作流/交付物/治理铁律）。
2. `expert_dispatch.py` 负责：
   - 把任一专家渲染为独立 `SKILL.md`；
   - 分发到 Claude Code / Cursor / Trae / WorkBuddy 等宿主目录；
   - 生成宿主对应的格式（CLAUDE.md 片段 / .mdc / 配置项）。

## 关键贡献（来自 agency-agents 借鉴）
- **63 个中国场景**专家（小红书、抖音、飞书、政务公文、12345、PIPL 等）。
- **多工具分发**：一个专家定义，自动适配多个宿主，扩大落地面。

## 治理约束（YanZhiTi 强制）
每个专家自带 `guardrail`（至少 1 个人工复核节点）。激活专家前，须向用户
明确"AI 仅提供参考，关键决策需人工确认"，尤其法务/政务/财税类。

## 参考
- 上游灵感：`agency-agents-zh`（Agency 中文专家库）。
