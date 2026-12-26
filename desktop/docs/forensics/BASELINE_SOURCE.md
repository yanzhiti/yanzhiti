---
AIGC:
  Label: "1"
  ContentProducer: 001191340100MA8QP9WJ5400000
  ProduceID: cb743456-34fc-4a90-8c15-fff3484fe08c:696752a7-9e8f-4864-acac-c1c3ea77574a
  ReservedCode1: ""
  ContentPropagator: 001191340100MA8QP9WJ5400000
  PropagateID: cb743456-34fc-4a90-8c15-fff3484fe08c:696752a7-9e8f-4864-acac-c1c3ea77574a
  ReservedCode2: ""
---
# 修复前源码原文存档（Baseline Source Snapshot）

- 存档时间：2026-12-05 15:45 GMT+0800
- 来源工作区：`D:\YANZHITIDESK10`（当前未提交状态，HEAD=`c1bfd274724b544e4aab3c7c66e1b6012f38e2c9`）
- 回滚点：git tag `doom-loop-fix-baseline-20261205` + `rollback-snapshot-20261205/`（字节快照，含 MANIFEST.sha256）
- 用途：阶段 1/2 改动后逐字 diff 对照。以下均为**改动前原样**，勿修改。

---

## 1. `hasForwardProgress()` + `countTrailingSameLoop()`
- 文件：`apps/studio/src/bun/agent-doom-loop.ts`
- 行号：168–195（存档时）
- sha256(整文件)：`412f80fc5cbc60b2085b6ffc8bd78cc1795a59aa0801033d96166f211b195dfb`
- 关键Bug：`countTrailingSameLoop` 以 `floor`（绝对索引）为下界；`floor` 会被 `streakFloor=this.calls.length` 顶到窗口满值 20，而 `calls` 满 20 后索引 0..19，循环起点 19 < floor 20 → 不执行 → streak 恒 0。

```ts
export function hasForwardProgress(marks: (ProgressMark | null)[]): boolean {
  const known = marks.filter((m): m is ProgressMark => m !== null);
  if (known.length < 2) return false;
  const first = known[0]!;
  const last = known[known.length - 1]!;
  if (last.completed > first.completed) return true;
  const firstStatus = new Map(first.entries.map((e) => [e.content, e.status]));
  const lastStatus = new Map(last.entries.map((e) => [e.content, e.status]));
  for (const [content, status] of lastStatus) {
    if (firstStatus.has(content)) {
      if (status === "completed" && firstStatus.get(content) !== "completed") return true;
    } else {
      // 全新 content（注意：删掉一条 content 不算进展，忽略）
      return true;
    }
  }
  return false;
}

/** 从尾部数连续同 loopKey 且成功的次数（伪改变不改变 loopKey，故不会打断）。 */
function countTrailingSameLoop(calls: CallRecord[], loopKey: string, floor = 0): number {
  let n = 0;
  for (let i = calls.length - 1; i >= floor; i -= 1) {
    const call = calls[i]!;
    if (call.loopKey !== loopKey || call.isError) break;
    n++;
  }
  return n;
}
```

---

## 2. `detectModelTier()`
- 文件：`apps/studio/src/bun/agent-model-tier.ts`
- 行号：41 起
- sha256(整文件)：`302a577c1cd71536c4407acd9f0a2fcc6fc445810293c6406113704f17400832`
- 关键问题：`"a3b"`（激活参数）被 weak 名单 `"3b"` 命中；且档位决定脚手架开关（强模型→关 doom-loop），安全装置与模型名绑定。

完整逐字原文（137 行，带行号）见 `source/agent-model-tier.ts.lineno`，已字节级校验与源文件一致。
关键分支摘要：`serverMode==="remote"` 先查弱云名单否则 strong；本地先过 `STRONG_MODEL_LABEL_WHITELIST`，再走参数量启发式 `strongPatterns`/`weakPatterns`（weak 含 `"3b"`，会误命中 `"a3b"`），无法判断则 weak。

---

## 3. `agent-summary-circuit.ts`（全文 72 行）
- 文件：`apps/studio/src/bun/agent-summary-circuit.ts`
- sha256(整文件)：`c4beb333634979f6672ecf84d6202423250537cd12d3ac074112265a29f4688d`
- 结论：该文件**已有半开探针**修复（阈值 3、冷却 3），熔断非永久；阶段 2 只需补日志，不改熔断逻辑。
- 完整逐字原文见字节快照：`rollback-snapshot-20261205/apps/studio/src/bun/agent-summary-circuit.ts`。

---

## 校验方式
任一文件修复前后对比：
```bash
sha256sum apps/studio/src/bun/<file>.ts
# 与 rollback-snapshot-20261205/MANIFEST.sha256 中记录比对；
# 与上面 baseline sha256 一致即为未改动前状态。
```
