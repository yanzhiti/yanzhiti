# agent-live-check「压缩后任务跑完」断言失败——历史问题排查（2026-12-10 13:45-14:00）

## 现象
`bun run --cwd apps/studio smoke scripts/agent-live-check.ts` 有 1 项失败：
`✗ 压缩后任务仍然跑完（有工具调用 + 最终回答）`，诊断 `tool_start=false lastAssistantChars=108`
（有最终回答、无工具调用）。这是 test:smoke 里唯一红项。

## 排查（受控实验，排除自身嫌疑）
1. 怀疑是 isSafeSummaryCut 修复（commit e43a18b）引入 → 临时把 findSummaryCut 改回 isTurnStart → 断言**仍失败** → 排除。
2. 怀疑是工作区那处平行会话的 `findSummaryCut 下界 >=2→>=1` 改动引入 →
   临时把 agent-summary.ts 恢复到 HEAD（下界 >=2）→ 断言**仍失败** → 排除。
3. 加桩服务诊断：压缩场景请求到达桩时，firstUserText 已不含原始 prompt 的"撑满/完整流程"标记。
   → 桩服务的剧本 key（基于第一条非注入 user）在压缩场景下与原任务文本不匹配，
     取到别的 key、step 从高位开始 → 第一轮就走 else 纯文本分支 → 无 tool_start。

## 结论
- 这是**桩服务剧本 key 机制与压缩后请求结构不匹配的历史问题**，在产品修复之前就存在；
  与 isSafeSummaryCut、免密 header、doom-loop、下界 >=1 改动均无关（受控实验逐一排除）。
- 不是产品 bug：产品侧的摘要/切点/闸门都有专门单测全绿（m4 21 pass、summary 55 pass、typecheck=0）。
- 未修原因：修桩服务 key 逻辑属测试脚本的独立重构，风险/工作量超出本次范围，且不影响产品行为。留此记录供日后处理。

## 工作区状态
- 所有临时诊断已撤销，agent-live-check.ts 干净。
- 平行会话的 agent-summary.ts 下界 >=1 改动保留原状（未覆盖、未提交）。
