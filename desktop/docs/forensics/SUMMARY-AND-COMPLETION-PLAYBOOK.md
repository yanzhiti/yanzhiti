# 摘要 / 上下文 / 任务完成——问题总结与验证手册

> 本文把 2026-12-10 一轮排障中"发现→取证→修复→验证"的完整链条串成一条可复核的线。
> 原始逐轮证据见 `docs/forensics/` 下各专题文档；本文是总览与复用入口。

## 一、用户报的现象
1. 摘要请求 `stopReason:error` / `inputTokens:0` / 1ms，被误判成"模型返回空摘要"。
2. 实测"很慢、一直在压缩上下文而不是生成摘要"，长会话丢历史、任务反复断。

## 二、定位到的三个真实 bug（都有运行时铁证）

### Bug 1｜摘要请求根本没发对：缺免密 header（commit `7f50c5d`）
- **表证**：`summary_empty_raw` detail 里 `stopReason:error / 0 token / 1ms`；全历史零摘要成功。
- **误判链**：早期以为是 signal-aborted（A 复现拿到 `"The operation was aborted."`），据此做了 P0/P1/P2。
- **运行时真因**：临时诊断日志 `diag_summary_call` 打出 `signalAborted=false, errMsg=No API key for provider: yanzhiti-desk`。
- **机制**：摘要走 `models.completeSimple()`，绕过了主对话 streamFn 的免密 `authorization: "Bearer "` 注入；本地网关 VLLM_API_KEY=EMPTY 需要这个空 Bearer 骗过 pi-ai 鉴权。
- **修复**：`completeSummaryCall` 在 keyless 时给 options 注入 `headers.authorization="Bearer "`（与 streamFn 同判定）。

### Bug 2｜摘要从未被调用：切点恒为 null（commit `e43a18b`）
- **铁证**：`diag_summary_cut` 打出 `cut=null ... roles=system,user,assistant,toolResult,assistant,toolResult,...`。
- **机制**：`findSummaryCut` 只认 `isTurnStart`（role=user）且下界 index≥2；工具密集会话里唯一 user 在 index=1 被排除，其后全是 assistant/toolResult → 恒 null → 摘要整段跳过 → 裸裁剪。
- **修复**：新增 `isSafeSummaryCut`：除 user 外，"assistant 且前一条是 user/toolResult"也算安全切点（不会拆开 assistant 与它的 toolResult，不触发 400）。`findSummaryCut` 改用它；`isTurnStart` 不动（分块逻辑仍用）。

### Bug 3｜写完文件反复写同内容死循环（commit `c5727db`）
- **铁证**：conv60 的 6 次 `write_file` 结果指纹全为 `ccba9863`，但每次都把 `noProgressCallStreak` 清零 → no_progress 止损永不触发 → 19 次裁剪、5 分钟不收尾。
- **修复**：`DoomLoopTracker` 新增 `lastWriteFingerprint`：文件写入结果指纹与上次相同（重复写同内容）时不再清零止损计数；无指纹信息（旧测试/fixture）保持原行为，向后兼容。`reset()` 同步清零。

## 三、验证数据与结论
| 项 | 结果 |
|---|---|
| 摘要成功 | conv49/51/52/54/58/67/75 共 7+ 次跨会话 `summary_ok`，零 `summary_failed` |
| 三合一（conv67） | 同会话 `summary_ok`(covered=2,599字) + trim/guard 协同 + 任务 ok:true |
| 批量 5 类任务 | 5/5 正确产出 |
| 同会话 4 任务（conv75） | 4/4 ok:true；两个交付物正确；末步仍答对"21"（上下文未丢）；期间 summary_ok×1 |
| 单元测试 | summary 四件套 55 pass、doom-loop 五件套 35+19 pass、typecheck EXIT=0 |

## 四、"慢"的诚实结论（不是 bug，不在代码层）
- 量化 conv75 步骤2（225.8s）：模型推理 167s + 纠正后推理 50s = **96% 是模型推理**；压缩链路（摘要/裁剪/预筛/守卫 38 次）**合计 <1s**。
- 三个杠杆全试过：闸门阈值（已偏早=5，降有误杀风险）、提示词强约束（实测无效、conv73 事件反增、已撤销）、压缩链路（<1s，无关）。
- 结论：慢的根是本地 Qwen4-35B-A3B(IQ3_XXS) 的推理速度 + 弱模型"写完反复确认"行为，属模型/硬件层；代码层无安全杠杆。结果层面所有任务都正确完成。

## 五、代码改动清单（均在 origin/main）
- `7f50c5d` fix：摘要请求 P0/P1/P2（诊断日志 + 请求层失败判定 + 免密 header）
- `e43a18b` fix：切点算法 + 免密 header（真正让摘要跑起来的两个修复）
- `c5727db` fix：doom-loop 重复写同内容止损
- `80a437c` feat：设置页压缩模式三档下拉
- 其余 docs/*：取证与验证报告
- 无效改动（提示词强约束）已撤销，未留在产品代码里。

## 六、复用：怎么重跑验证
见 `apps/studio/scripts/agent-summary-completion-smoke.ts`——把下面的验证方法固化成了可执行脚本：
- **单元层**（无需服务）：`bun test --cwd apps/studio src/bun/agent-summary.test.ts src/bun/agent-doom-loop-m4.test.ts`。
- **端到端层**（需运行中的应用 + control 通道）：`bun apps/studio/scripts/agent-summary-completion-smoke.ts`，脚本连 control TCP 跑真实会话，断言：
  1. 摘要真的被调用（日志出现 `summary_ok`，而非只有 `trim`）；
  2. 任务真的完成（`agentRun` 返回 `ok:true` + 交付物落盘）；
  3. 长会话上下文不丢（同会话多任务，末任务仍能正确回答）。
  无 control 通道时脚本优雅跳过（不污染 `test:smoke`）。

## 七、取证方法备忘（下次排障照这个来）
1. **先看日志事件名分布**，不要凭感觉：按 `event` 聚合计数，一眼看出"有没有 summary_*"。
2. **运行时真值靠临时诊断日志**：判定分支处打 `logEvent`，把局部变量（signal.aborted / errMsg / cut / roles）落盘；坐实后**移除临时日志**。
3. **区分"模型没回复"和"请求没发出"**：0 token + 1ms = 请求层；有 token 但空正文 = 模型层。
4. **慢要先量化再修**：用事件时间戳按类型聚合等待时间，确认瓶颈在哪一层再动手，别改错地方。
5. **测试方法本身也会骗人**：curl `--max-time` 超时不会取消应用内的 headless 任务；并发发任务会互相抢模型资源。验证要串行 + 等真正返回 + 干净环境。
