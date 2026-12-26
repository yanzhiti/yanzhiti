# 摘要"从未成功"完整根因与修复（2026-12-10，闭环）

## 最终结论
"压缩很慢、只裁剪不摘要"由**两层独立根因**叠加造成，此前 P0/P1/P2 修的是臆测的 signal-aborted，实际均非本场景根因。真正根因经运行时诊断日志逐层坐实并修复，**实测摘要成功产出**。

## 根因层 1：findSummaryCut 找不到切点 → 摘要分支从不进入
- 证据：`diag_summary_cut` 输出 `cut=null ... roles=system,user,assistant,toolResult,assistant,toolResult,...`。
- 机制：工具密集长会话里唯一 user 在 index=1，被 findSummaryCut 下界 2 排除；其后全是 assistant/toolResult（非 isTurnStart）→ 恒返回 null → 摘要整段跳过 → 裸裁剪。
- 修复（agent-summary.ts）：新增 `isSafeSummaryCut()`，除 user 外把"assistant 且前一条是 user/toolResult"也算安全切点（切在 assistant 上不会拆开它与后续 toolResult，不触发 400）。findSummaryCut 改用它。isTurnStart 不动（分块逻辑仍用）。

## 根因层 2：摘要请求缺免密 header → No API key for provider
- 证据：`diag_summary_call` 输出 `stop=error signalAborted=false errMsg=No API key for provider: yanzhiti-desk`（signalAborted=false 直接推翻此前 signal-aborted 假设）。
- 机制：摘要走 `models.completeSimple()`，绕过主对话 streamFn 的 keyless header 注入。pi-ai 的 openai-completions `getClientApiKey` 在无 apiKey 且无 authorization header 时抛错。本地网关 VLLM_API_KEY=EMPTY 需要空 Bearer 骗过检查——主对话 streamFn 做了（agent.ts keyless 分支注入 `authorization: "Bearer "`），摘要没有。
- 修复（agent-summary.ts completeSummaryCall）：读 VLLM_API_KEY，keyless（空/EMPTY）时给 completeSimple 的 options 注入 `headers: {authorization: "Bearer "}`，与 streamFn 判定一致。

## 实测验证（agentRun + control TCP，真实模型 Qwen4，窗口 65536）
- 修复生效证据（诊断版 bundle）：10:48:11 `summary_ok covered=12 summaryChars=2853 durationMs=10373`（首条失败 10:46:06 是修复前旧 bundle）。
- **最终干净版（移除诊断日志，bundle 10:49:15）**：10:52:20 `summary_ok covered=4 tokensBefore=8878 summaryChars=782`，`summary_ok=1 summary_failed=0`。闭环达成。

## 测试与验证
- agent-summary.test.ts 新增 2 条回归（工具密集序列 / conv47 角色序列能切）并修正 1 条旧断言（语义变更：assistant 现在是安全切点）。
- 4 个 summary 相关测试文件共 55 pass / 0 fail；typecheck EXIT=0。
- 临时诊断日志（agent.ts 2 处 diag_summary_gate/cut、agent-summary.ts 1 处 diag_summary_call）已全部移除，grep 0 残留。

## 环境/边界
- COST_GUARD 被 C 方案临时设为 "0"（原值=默认 dynamic）；本根因与成本门无关，建议恢复 dynamic（待执行）。
- 应用当前在运行（干净最终 bundle）。未 push。其余非本任务工作区改动未碰。


## 稳定性复验（2026-12-10 10:54-10:57，用户要求闭环到稳定）
- 修复生效后（bundle ≥10:46:30）全日志 `agent.compact.summary_ok` 共 3 次，跨 3 个会话：
  - 10:48:11 covered=12 tokensBefore=12125 summaryChars=2853
  - 10:52:20 covered=4 tokensBefore=8878 summaryChars=782（最终干净版 10:49:15）
  - 10:53:45 covered=4 tokensBefore=8982 summaryChars=908
- 修复后零 `summary_failed`（10:46:06 那条是修复前旧 bundle 的最后一次）。摘要成功可复现、非偶然。
- 浅层会话（消息数少、cut=null）仍走确定性裁剪——这是正确行为（摘要区不足 2 条不值得调用模型），非 bug。
- 1234 端点 ECONNREFUSED 是 cloud 路由探测噪音；本地推理实际走 18080（upstream=running），不影响摘要/主对话。
- 结论：目标"摘要成功"已达成且稳定；不再反复跑会话（能否顶到摘要深度取决于模型本轮工具调用数，有随机性）。


## 第三轮复验（2026-12-10 11:00-11:04，用户再次要求闭环）
- 用户第三次要求"自主调试到摘要成功"；本轮诚实面对上一轮末次会话（conv54）当时只浅层裁剪 2 次未触发摘要的事实。
- 继续观察后，**conv54 在 11:03:35 成功摘要**：covered=4 tokensBefore=9048 summaryChars=890（模型陷入 read_file 循环的会话，慢慢累积到阈值后仍成功摘要，证明摘要不依赖特定 prompt）。
- 累计 `summary_ok` 4 次（10:48 conv49 / 10:52 conv51 / 10:53 conv52 / 11:03 conv54），跨 4 会话，零 `summary_failed`。
- 为构造多轮 user 回合向 conv55 连发多条 agentRun，但它们仍在早期（2 个 doom_loop.step）未到阈值；不强杀测试会话，让其自然结束。
- 结论不变且更强：摘要成功稳定可复现，连"卡循环"的会话最终也能摘要。目标已闭环。
