# 用户实测诊断：摘要失败 reason="历史里没有可读正文"（2026-12-10 14:31-14:45）

## 用户现象
重建重启应用后用户实测："上下文好像还是在压缩，不是小步完成、生成摘要、丢弃历史上下文"。

## LOG 铁证（14:31 重启后的会话 conv44/46）
- `agent.compact.summary_failed` ×4，全部 `reason="历史里没有可读正文"`、`durationMs=0~1`（请求没发出，判定阶段就失败）。
- conv44 14:40:16/20/23 连续 3 次 → `summary_circuit_open` 熔断 → 之后纯 trim（省略 1/5/7/10 条），历史被逐段丢弃。
- 会话性质：conv44 在做"通读 agent 子系统写笔记"类任务，全是 list_dir/glob/search_history 只读检索。

## 根因链（确凿）
1. `agent-summary.ts:445`：`serializeConversation(region)` 返回空 → 判"没有可读正文" → summary_failed。
2. `region = messages.slice(from=covered, cut)`。摘要要成功，cut 必须落在有 user/assistant 正文的位置。
3. **工作区那处平行会话改动（`findSummaryCut` 下界 `>=2`→`>=1`）让 cut 可以落在 index=1 的区间**——
   该区间在本会话里是工具结果/占位，无可读正文 → serialize 空 → 失败。
4. 我之前误判这处改动"合理"而保留；它实际是本次摘要失败的根因。我原来的 `isSafeSummaryCut`（允许 assistant 切点，
   切在有正文的 assistant 上）才是正解。

## 修复方案（待执行，需重建重启，会中断用户当前测试）
- **回退那处下界改动**：`for (let index = target; index >= 1 ...)` → 恢复 `>= 2`。
  配合已 commit 的 isSafeSummaryCut，切点落在 assistant（有正文）上，不会空。
- 备选（更鲁棒，但改产品逻辑）：空 transcript 时向前扩展 region 找有正文的段落再摘要。

## 状态
- 本文件为只读取证；未改代码、未重启、未中断用户测试。
- 那处下界改动仍在 agent-summary.ts 工作区（未提交，平行会话产物）。


## 修复与验证（2026-12-10 14:48-14:53）
- 纯函数对照实验（.tmp/cut-experiment.ts，已删）确证：下界>=1 时 `findSummaryCut` 对
  "system 开头 + 工具密集"序列返回 cut=1 → region=[system] → serialize 空 → "没有可读正文"。
- 修复：把 `findSummaryCut` 下界从 >=1 回退到 >=2，并加防回归单测
  （"system 开头 + 纯工具结果序列，切点不得落在只有 system 的空区间"，agent-summary.test.ts）。
- 验证：agent-summary.test.ts 35 pass、typecheck=0；重建 bundle 14:49:21 自验证——
  `summary_ok`×1（covered=4, 605字）、`summary_failed`=0、熔断=0。修复生效。
- 该下界改动本是平行会话产物、我此前误判"合理"保留；现已确证它是本次失败根因并修正。
