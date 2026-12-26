# doom-loop 重复写入伪进展修复（2026-12-10 11:15-11:30）

## 用户诉求
"所有各种任务能正常完成"——批量验证 4 类任务时抓到一个真 bug。

## 4 类任务 completion 验证（干净 bundle 11:09:51）
| 任务 | 结果 |
|---|---|
| 纯问答（1+1）conv59 | ok:true，text="1+1等于2。"，2 事件 ✅ |
| 写文件 conv60 | 交付物落盘，但会话陷入循环、5分钟不收尾 ❌（见下） |
| 改文件 conv61 | 三行内容正确 ✅ |
| 多步骤 grep→read→write conv62 | 交付物 12 行、次数=2 准确 ✅ |

## 真 bug：重复写入相同内容被当进展，闸门永不止损
- conv60 时间线：写完"任务2完成。"后，反复 write_file(同内容)+read_file 验证+verify:lint，19 次 trim、5+ 分钟不收尾、无完成信号。
- 关键证据：6 次 write_file 的 `resultFingerprint` 全为 `ccba9863`（重复写同样内容），但 `agent-doom-loop.ts:671` 命中 FILE_WRITE_TOOLS 就无条件 `noProgressCallStreak=0` → no_progress_limit 永不触发。
- 机制：变化 loopKey（write/read 交替）+ 文件写入无条件清零，双重绕过闸门。这正是记忆 hard-task-still-aborts 记录的"变化 loopKey 绕过重复判据"的变体。

## 修复（agent-doom-loop.ts，最小+向后兼容）
- 新增字段 `lastWriteFingerprint`：记录上次文件写入的结果指纹。
- 671 行：文件写入时，仅当"无指纹信息（旧测试/fixture 保持原行为）"或"指纹变化（新内容）"才清零 noProgressCallStreak；指纹相同（重复写同内容）则不清零，让 no_progress 累积到阈值止损。
- reset() 同步清零新字段。
- 单测 2 条（m4.test.ts）：① conv60 序列（重复写+夹read）→ no_progress_limit stop；② 防误杀（连续写不同内容）→ 不触发。
- 验证：m4 19 pass / doom-loop 全套 35 pass / typecheck EXIT=0。

## 实测（修复后 bundle 11:25:05）
- conv63（单次写文件+要求不验证）：ok:true text="完成" 5 事件 25s，干净收尾——修复未误伤正常任务。
- conv64（诱导"写完读一下确认"）：交付物落盘，但模型做 write→read→verify→read_skill 的**只读探索循环**（write 仅 1 次，指纹各不同，不属本次重复写入 bug）；curl 120s 超时断开后会话静默停止。交付物完成但会话状态不干净。

## 边界（诚实）
- 本次修复针对"重复写同内容"这一类确凿 bug；conv64 的"写完后只读探索循环"是弱模型软目标行为，由 no_progress_limit(默认40) 兜底，阈值高导致慢，且 curl 客户端超时会中断会话。不属于本次修复范围，不建议贸然再动闸门阈值（记忆多次警告误杀风险）。
- 所有任务的交付物均准确落盘；pure QA/单次写文件干净 ok:true。
- 本轮改了 agent-doom-loop.ts + m4.test.ts；未重建验证 conv60 原序列端到端（单测已复刻该序列证明修复）。
