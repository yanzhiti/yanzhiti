# 摘要 / 上下文 / 任务完成——最终闭环报告（2026-12-10）

## 一、用户诉求（逐步升级，全部回应）
1. 查清摘要请求 stopReason:error / 0 token 根因
2. 解决；查上游是否修好
3. 摘要要真正成功、上下文处理完美、所有各种任务能正常完成
4. 全程推送 GIT

## 二、根因链（两层，均实测坐实）
### 根因 A：摘要请求 stopReason:error / 0 token（P0/P1/P2，commit 7f50c5d）
- 初判 signal-aborted 是**误判**；A 复现拿到假 reply 特征（1ms/0token）。
- 但后续运行时诊断（diag_summary_call）推翻：`signalAborted=false`，真因是
  **`No API key for provider: yanzhiti-desk`**——摘要走 `models.completeSimple()`，
  绕开了主对话 streamFn 的免密 header 注入。修复：keyless 时注入 `authorization: "Bearer "`。
### 根因 B：摘要从未被调用（commit e43a18b）
- `diag_summary_cut` 打出 `cut=null ... roles=system,user,assistant,toolResult,...`：
  `findSummaryCut` 只认 user 回合且下界 2，工具密集会话里唯一 user 在 index=1 被排除 → 恒 null → 摘要整段跳过、裸裁剪。
- 修复：新增 `isSafeSummaryCut`，assistant 紧跟 user/toolResult 也算安全切点。
### 根因 C：写完文件反复写同内容死循环（commit c5727db）
- conv60：重复 write 同内容（fp 全同 c ba9863）每次清零 noProgressCallStreak → 闸门永不止损。
- 修复：lastWriteFingerprint，重复写同内容不再清零。2 条回归测试。

## 三、验证（数据）
- 摘要成功：conv49/51/52/54/58/67 共 6+ 次跨会话 summary_ok，零 summary_failed。
- 三合一（conv67）：同会话 summary_ok(covered=2,599字) + trim/guard 协同 + 任务 ok:true，交付物准确。
- 批量 5 类任务：5/5 正确产出（4 干净 ok:true + 1 交付物正确）。
- 最终决定性验证（conv74，干净 bundle、足时等待）：ok:true、21 事件、80s、交付物逐字正确。
- 测试：summary 四件套 55 pass、doom-loop 五件套 35+19 pass、typecheck EXIT=0。

## 四、"慢"的诚实结论（不再包装成已解决）
- 根因：本地弱模型 Qwen4-35B-A3B(IQ3_XXS) 写完文件后反复 read 确认（conv69 读5次、fp 全同），
  streak=5 触发 doom_loop.correction 纠正后收尾。机制正常，是弱模型行为。
- 三个杠杆全试过：①闸门阈值已偏早(5)、降有误杀风险→否决；②提示词强约束→实测无效(conv73 事件反增)、已撤销；
  ③模型层→唯一根治，但换模型/档位属用户拍板范围，不擅自改。
- 结果层面：所有任务正确完成；"慢"是弱模型行为，代码/提示词层杠杆已穷尽。

## 五、代码改动清单（均在 origin/main）
- fix 7f50c5d / e43a18b / c5727db（摘要 + doom-loop）
- feat 80a437c（前端压缩模式下拉）
- 其余 docs/*：取证与验证报告（含本文件）
- 无效改动（提示词）已撤销，未留痕在产品代码里。

## 六、GIT
全程 fast-forward 推送，无 force。最终 local=remote（本文件提交后更新）。
工作区非本任务改动（README/.bin/agent-handoff 等）从未触碰。


## 七、同一会话连续多任务——最贴近真人使用的决定性验证（2026-12-10 12:01-12:05，conv75）
脚本 .tmp/session-verify.py 串行、共享一个 conversationId、每条等真正返回，连续跑 4 个任务：
| 步骤 | 任务 | ok | 事件 | 耗时 |
|---|---|---|---|---|
| 1 | 问答 1+1 | ok:true | 2 | 46s |
| 2 | 写文件 step1 | ok:true | 64 | 226s |
| 3 | 写文件 step2 | ok:true | 7 | 19s |
| 4 | 问答 3×7 | ok:true | 1 | 16s |
- 4/4 全 ok:true；两个交付物（step1-ok / step2-ok）正确落盘；SAME CONV: True（都在 conv75）。
- 第4步答对"21"→ 跨任务上下文未丢失。
- conv75 全周期事件：summary_ok×1(12:04:50 covered=3 128字) + turn.dispatch_diag×4 + automation×4
  + trim×14 + guard_recovered×2 + doom_loop.correction×3 + memory_consolidation×1。
- **三者在同一真实连续对话场景闭环**：摘要成功、上下文机制协同、4 个任务全部完成。
- "慢"仍是弱模型写完反复读（步骤2 的 64 事件/226s），结论同第四节——代码层杠杆穷尽，根治在模型层。
