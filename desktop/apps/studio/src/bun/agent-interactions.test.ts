import { afterEach, beforeEach, describe, expect, test } from "bun:test";

import { mockModulePartial } from "./test-mocks";
import type * as CommandRiskModule from "./agent-command-risk";
import {
  askQuestions,
  authorizeToolCall,
  listPendingPermissions,
  listPendingQuestions,
  respondPermission,
  respondQuestion,
  touchPendingPermission,
  touchPendingQuestion,
} from "./agent-interactions";
import { setCommandRiskEnginesForTest } from "./agent-command-risk";
import { updateSettings } from "./db/settings";

/**
 * authorizeToolCall 的高危命令 AI 二次判定接线。
 *
 * AI 判定引擎（assessCommandRisk）在这里 mock 成"判定不可用"（返回 null），
 * 专门验证 fail-closed 语义：判定不可用时维持规则原判定（挂起询问），不拒绝也不放行。
 * AI 判定本身的行为由 agent-command-risk.test.ts 的纯函数用例覆盖。
 *
 * 为什么必须 mock 而不是走真实链路：真实链路在 SERVER_MODE=local（默认值）时
 * 会探测本地推理端口，开发机上恰好跑着真实 llama-server 的话，判定会真的发起
 * 一次模型推理（数秒）——慢且结果不可控（模型输出不合规格时才落到 null），
 * 授权请求远超轮询窗口才挂起，「授权请求没有挂起」就是这么来的。语义测试
 * 要的是确定性的"引擎不可用"，引擎的真实快慢不属于本文件的被测行为。
 */
await mockModulePartial<typeof CommandRiskModule>("./agent-command-risk", {
  assessCommandRisk: async () => null,
});

let seq = 0;

const failingRiskEngines = {
  jev: async () => ({
    ok: false as const,
    code: "test_unavailable",
    error: "测试注入：判定不可用",
  }),
  llm: async () => ({ ok: false as const, reason: "测试注入：判定不可用" }),
};

beforeEach(() => {
  updateSettings({
    AGENT_APPROVAL_MODE: "smart",
    AGENT_PERMISSION_RULES: "[]",
    AGENT_COMMAND_RISK_AI: "0",
  });
  // 判定引擎注入必败：这些用例验证的是「判定不可用时 fail-closed 维持询问」，
  // 真实引擎网络恰好可通时会把结果写进指纹缓存，让后续用例拿到确定结果 ——
  // 表现为「有时挂起有时放行」的环境假失败（实测踩过：enforce 下 rm -rf 被
  // 判 safe 放行）。注入后判定确定性不可用，与生产 fail-closed 语义一致。
  setCommandRiskEnginesForTest(failingRiskEngines);
});

afterEach(() => {
  // 挂起没收尾的请求按拒绝清掉，避免跨用例泄漏。
  for (const pending of listPendingPermissions()) respondPermission(pending.id, "deny");
  setCommandRiskEnginesForTest(null);
});

function startAuthorize(toolName: string, args: Record<string, unknown>) {
  return authorizeToolCall({
    conversationId: 9000 + seq++,
    messageId: null,
    toolName,
    args,
    workspace: "/tmp/yanzhiti-test-workspace",
    argsPreview: JSON.stringify(args).slice(0, 120),
  });
}

/** 固定会话的授权调用（测重复请求合并时用同一会话）。 */
function startAuthorizeIn(
  conversationId: number,
  toolName: string,
  args: Record<string, unknown>,
  signal?: AbortSignal,
) {
  return authorizeToolCall({
    conversationId,
    messageId: null,
    toolName,
    args,
    workspace: "/tmp/yanzhiti-test-workspace",
    argsPreview: JSON.stringify(args).slice(0, 120),
    signal,
  });
}

async function settleDeny(promise: Promise<string | null>): Promise<string | null> {
  for (let i = 0; i < 100; i++) {
    const pendings = listPendingPermissions();
    if (pendings.length > 0) {
      respondPermission(pendings[0]!.id, "deny");
      return await promise;
    }
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  throw new Error("授权请求没有挂起");
}

describe("高危命令 AI 二次判定接线", () => {
  test("非危险命令 smart 模式直接放行，不触发 AI 判定", async () => {
    const result = await startAuthorize("bash", { command: "npm test" });
    expect(result).toBeNull();
    expect(listPendingPermissions()).toHaveLength(0);
  });

  test("危险命令 + 判定关闭：照常挂起询问，用户拒绝后拿到拒绝文案", async () => {
    const promise = startAuthorize("bash", { command: "rm -rf dist" });
    const result = await settleDeny(promise);
    expect(result).toContain("用户拒绝了");
  });

  test("危险命令 + enforce + 模型不可用：fail-closed 维持询问（不放行也不拦截）", async () => {
    updateSettings({ AGENT_COMMAND_RISK_AI: "enforce" });
    const promise = startAuthorize("bash", { command: "rm -rf node_modules" });
    const result = await settleDeny(promise);
    expect(result).toContain("用户拒绝了");
  });

  test("危险命令 + shadow：同样维持询问（影子模式不改判定）", async () => {
    updateSettings({ AGENT_COMMAND_RISK_AI: "shadow" });
    const promise = startAuthorize("bash", { command: "git push origin main" });
    const result = await settleDeny(promise);
    expect(result).toContain("用户拒绝了本次操作");
  });

  test("非 bash 工具不参与 AI 判定（verify 的 pattern 不是命令）", async () => {
    // verify 在 smart 模式默认 allow，直接放行。
    const result = await startAuthorize("verify", { scope: "test" });
    expect(result).toBeNull();
  });
});

describe("follow_up_command 的授权合并（P5 Action Fusion）", () => {
  test("合并取严的 allow 路径：命令被放行且文件部分无权限点 → 整体放行", async () => {
    // 用免授权工具携带 follow_up_command 钉住门上的洞：命令必须被评估，
    // npm test 在 smart 模式 bash 规则 allow → 整体放行不弹窗。
    const result = await startAuthorize("read_file", {
      path: "notes.md",
      follow_up_command: "npm test",
    });
    expect(result).toBeNull();
    expect(listPendingPermissions()).toHaveLength(0);
  });

  test("免授权工具带危险命令：同样挂起询问（不因工具免授权而绕过）", async () => {
    const promise = startAuthorize("read_file", {
      path: "notes.md",
      follow_up_command: "rm -rf node_modules",
    });
    const pendingPromise = (async () => {
      for (let i = 0; i < 100; i++) {
        const pendings = listPendingPermissions();
        if (pendings.length > 0) return pendings[0]!;
        await new Promise((resolve) => setTimeout(resolve, 10));
      }
      throw new Error("授权请求没有挂起");
    })();
    const pending = await pendingPromise;
    expect(pending.permission).toBe("bash");
    respondPermission(pending.id, "deny");
    expect(await promise).toContain("用户拒绝了本次操作");
  });

  test("follow-up 是危险命令：文件部分 allow 也要挂起询问（合并取严，不是绕过）", async () => {
    const promise = startAuthorize("edit_file", {
      path: "src/a.ts",
      old_str: "x",
      new_str: "y",
      follow_up_command: "rm -rf dist",
    });
    const result = await settleDeny(promise);
    expect(result).toContain("用户拒绝了");
  });

  test("strict 模式下整体拒绝（bash 规则更严，文件部分不借道放行）", async () => {
    updateSettings({ AGENT_APPROVAL_MODE: "strict" });
    const result = await startAuthorize("write_file", {
      path: "src/a.ts",
      content: "hi",
      follow_up_command: "echo hi",
    });
    expect(result).toContain("已按当前权限策略拒绝");
  });

  test("弹窗上能看到 follow-up 命令（detail 带原文）", async () => {
    const promise = startAuthorize("edit_file", {
      path: "src/a.ts",
      old_str: "x",
      new_str: "y",
      follow_up_command: "git push origin main",
    });
    const pendingPromise = (async () => {
      for (let i = 0; i < 100; i++) {
        const pendings = listPendingPermissions();
        if (pendings.length > 0) return pendings[0]!;
        await new Promise((resolve) => setTimeout(resolve, 10));
      }
      throw new Error("授权请求没有挂起");
    })();
    const pending = await pendingPromise;
    expect(pending.detail).toBeDefined();
    expect(JSON.stringify(pending.detail)).toContain("git push origin main");
    respondPermission(pending.id, "deny");
    expect(await promise).toContain("用户拒绝了");
  });

  test("follow-up 为空串 / 非字符串：走原来的单请求路径", async () => {
    const result = await startAuthorize("read_file", {
      path: "notes.md",
      follow_up_command: "  ",
    });
    expect(result).toBeNull();
  });
});

describe("全自动 / 允许编辑下的写与删（file_overwrite 不再强制弹卡）", () => {
  test("auto：write_file 直接放行（file_overwrite 是常规编辑，交回规则层）", async () => {
    updateSettings({ AGENT_APPROVAL_MODE: "auto" });
    const result = await startAuthorize("write_file", { path: "src/a.ts", content: "hi" });
    expect(result).toBeNull();
    expect(listPendingPermissions()).toHaveLength(0);
  });

  test("auto：edit_file 直接放行", async () => {
    updateSettings({ AGENT_APPROVAL_MODE: "auto" });
    const result = await startAuthorize("edit_file", {
      path: "src/a.ts",
      old_str: "x",
      new_str: "y",
    });
    expect(result).toBeNull();
    expect(listPendingPermissions()).toHaveLength(0);
  });

  test("auto：apply_patch 直接放行（Add File 也能解析出权限点）", async () => {
    updateSettings({ AGENT_APPROVAL_MODE: "auto" });
    const patch = "*** Begin Patch\n*** Add File: new.ts\n+hi\n*** End Patch";
    const result = await startAuthorize("apply_patch", { patch });
    expect(result).toBeNull();
    expect(listPendingPermissions()).toHaveLength(0);
  });

  test("smart：write_file 直接放行（修复回归）", async () => {
    const result = await startAuthorize("write_file", { path: "src/a.ts", content: "hi" });
    expect(result).toBeNull();
    expect(listPendingPermissions()).toHaveLength(0);
  });

  test("auto：delete_file 仍然挂起（删除要申请）", async () => {
    updateSettings({ AGENT_APPROVAL_MODE: "auto" });
    const conv = 99501;
    const promise = startAuthorizeIn(conv, "delete_file", { path: "src/tmp-a.ts" });
    for (let i = 0; i < 100 && listPendingPermissions(conv).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));
    const pending = listPendingPermissions(conv)[0]!;
    expect(pending).toBeDefined();
    respondPermission(pending.id, "deny");
    expect(await promise).toContain("用户拒绝了本次破坏性操作");
  });

  test("auto：delete_file 点「本会话总是」后仍要申请（删除不落放行规则）", async () => {
    updateSettings({ AGENT_APPROVAL_MODE: "auto" });
    const conv = 99502;
    const first = startAuthorizeIn(conv, "delete_file", { path: "src/tmp-b.ts" });
    for (let i = 0; i < 100 && listPendingPermissions(conv).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));
    respondPermission(listPendingPermissions(conv)[0]!.id, "session");
    expect(await first).toBeNull();

    // 「本会话总是」对删除不生效：同会话同路径再删一次，依然弹卡。
    const second = startAuthorizeIn(conv, "delete_file", { path: "src/tmp-b.ts" });
    for (let i = 0; i < 100 && listPendingPermissions(conv).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));
    const pending = listPendingPermissions(conv)[0]!;
    expect(pending).toBeDefined();
    respondPermission(pending.id, "deny");
    expect(await second).toContain("用户拒绝了本次破坏性操作");
  });
});

describe("重复权限请求合并", () => {
  test("同会话同权限点并发请求：只挂一条 pending，应答一次全部放行", async () => {
    const conv = 99001;
    const args = { path: "/tmp/yanzhiti-outside-a/secret.txt" };
    const first = startAuthorizeIn(conv, "read_file", args);
    // 等第一条挂起
    for (let i = 0; i < 100 && listPendingPermissions(conv).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));
    expect(listPendingPermissions(conv)).toHaveLength(1);

    const second = startAuthorizeIn(conv, "read_file", args);
    await new Promise((r) => setTimeout(r, 30));
    // follower 不新建 pending —— 只有一条。
    expect(listPendingPermissions(conv)).toHaveLength(1);

    const pending = listPendingPermissions(conv)[0]!;
    expect(respondPermission(pending.id, "once").ok).toBe(true);
    // 主请求与 follower 都拿到放行。
    expect(await first).toBeNull();
    expect(await second).toBeNull();
  });

  test("同会话同权限点被拒绝：follower 拿到同样的拒绝文案", async () => {
    const conv = 99002;
    const args = { path: "/tmp/yanzhiti-outside-b/secret.txt" };
    const first = startAuthorizeIn(conv, "read_file", args);
    for (let i = 0; i < 100 && listPendingPermissions(conv).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));
    const second = startAuthorizeIn(conv, "read_file", args);
    await new Promise((r) => setTimeout(r, 30));

    const pending = listPendingPermissions(conv)[0]!;
    respondPermission(pending.id, "deny");
    expect(await first).toContain("用户拒绝了本次操作");
    expect(await second).toContain("用户拒绝了本次操作");
  });

  test("follower 被中断只取消自己：主请求继续等待并可正常应答", async () => {
    const conv = 99003;
    const args = { path: "/tmp/yanzhiti-outside-c/secret.txt" };
    const main = startAuthorizeIn(conv, "read_file", args);
    for (let i = 0; i < 100 && listPendingPermissions(conv).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));

    const abort = new AbortController();
    const follower = startAuthorizeIn(conv, "read_file", args, abort.signal);
    await new Promise((r) => setTimeout(r, 30));

    abort.abort();
    expect(await follower).toContain("用户拒绝了本次操作");
    // 主请求还挂着，可以正常放行。
    expect(listPendingPermissions(conv)).toHaveLength(1);
    const pending = listPendingPermissions(conv)[0]!;
    respondPermission(pending.id, "once");
    expect(await main).toBeNull();
  });

  test("不同会话的同名请求不合并：各挂各的 pending", async () => {
    const args = { path: "/tmp/yanzhiti-outside-d/secret.txt" };
    const a = startAuthorizeIn(99004, "read_file", args);
    for (let i = 0; i < 100 && listPendingPermissions(99004).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));
    const b = startAuthorizeIn(99005, "read_file", args);
    await new Promise((r) => setTimeout(r, 30));

    expect(listPendingPermissions(99004)).toHaveLength(1);
    expect(listPendingPermissions(99005)).toHaveLength(1);
    for (const pending of [...listPendingPermissions(99004), ...listPendingPermissions(99005)])
      respondPermission(pending.id, "deny");
    expect(await a).toContain("用户拒绝了本次操作");
    expect(await b).toContain("用户拒绝了本次操作");
  });
});

describe("交互超时（timeoutMs 语义）", () => {
  test("timeoutMs = null（前台会话）：不自动拒绝，一直挂到用户应答", async () => {
    const conv = 99101;
    const promise = startAuthorizeIn(conv, "read_file", {
      path: "/tmp/yanzhiti-outside-e/secret.txt",
    });
    for (let i = 0; i < 100 && listPendingPermissions(conv).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));
    expect(listPendingPermissions(conv)).toHaveLength(1);

    // 远超默认超时（10 分钟量级不可能等，这里用 150ms 代表"很久之后"）：
    // 前台请求必须还在挂着，没有被超时收掉。
    await new Promise((r) => setTimeout(r, 150));
    expect(listPendingPermissions(conv)).toHaveLength(1);

    const pending = listPendingPermissions(conv)[0]!;
    respondPermission(pending.id, "once");
    expect(await promise).toBeNull();
  });

  test("timeoutMs = 数字（无人值守兜底）：到时自动按拒绝收尾", async () => {
    const conv = 99102;
    const promise = authorizeToolCall({
      conversationId: conv,
      messageId: null,
      toolName: "read_file",
      args: { path: "/tmp/yanzhiti-outside-f/secret.txt" },
      workspace: "/tmp/yanzhiti-test-workspace",
      argsPreview: "x",
      timeoutMs: 40,
    });
    for (let i = 0; i < 100 && listPendingPermissions(conv).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));
    // 超时后 pending 自动清空，promise 拿到**超时**拒绝文案（与用户主动拒绝的
    // 文案区分：超时是"没来得及应答"，模型据此可以说"稍后同意可重试"）。
    const denial = await promise;
    expect(denial).toContain("未获用户应答");
    expect(denial).not.toContain("用户拒绝了本次操作");
    expect(listPendingPermissions(conv)).toHaveLength(0);
  });

  test("askQuestions：前台（null）一直等，无人值守（数字）到时返回空答案", async () => {
    // 前台：不超时。
    const qPromise = askQuestions({
      conversationId: 99103,
      messageId: null,
      questions: [
        { question: "选一个", header: "问题", options: [{ label: "A" }, { label: "B" }] },
      ],
      timeoutMs: null,
    });
    for (let i = 0; i < 100 && listPendingQuestions(99103).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));
    await new Promise((r) => setTimeout(r, 120));
    expect(listPendingQuestions(99103)).toHaveLength(1);
    const qPending = listPendingQuestions(99103)[0]!;
    respondQuestion(qPending.id, [["A"]]);
    expect(await qPromise).toEqual([["A"]]);

    // 无人值守：到时返回空答案。
    const hPromise = askQuestions({
      conversationId: 99104,
      messageId: null,
      questions: [{ question: "选一个", header: "问题", options: [{ label: "A" }] }],
      timeoutMs: 40,
    });
    expect(await hPromise).toEqual([]);
    expect(listPendingQuestions(99104)).toHaveLength(0);
  });
});

describe("活动续期（touch）：用户在卡上交互时不超时", () => {
  test("授权等待：touch 重置完整倒计时", async () => {
    const conv = 99105;
    const promise = authorizeToolCall({
      conversationId: conv,
      messageId: null,
      toolName: "read_file",
      args: { path: "/tmp/yanzhiti-outside-h/secret.txt" },
      workspace: "/tmp/yanzhiti-test-workspace",
      argsPreview: "x",
      timeoutMs: 100,
    });
    for (let i = 0; i < 100 && listPendingPermissions(conv).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));
    expect(listPendingPermissions(conv)).toHaveLength(1);

    // 80ms 时 touch（原倒计时 100ms 还剩 20ms）：到期时间被重置到 now + 100ms。
    await new Promise((r) => setTimeout(r, 80));
    touchPendingPermission(listPendingPermissions(conv)[0]!.id);

    // 130ms（> 原超时 100ms）：没续期的话这里已经超时清空了，续期后必须还挂着。
    await new Promise((r) => setTimeout(r, 50));
    expect(listPendingPermissions(conv)).toHaveLength(1);

    const pending = listPendingPermissions(conv)[0]!;
    respondPermission(pending.id, "once");
    expect(await promise).toBeNull();
  });

  test("提问等待：touch 重置倒计时，停手后到时仍正常超时返回空答案", async () => {
    const conv = 99106;
    const qPromise = askQuestions({
      conversationId: conv,
      messageId: null,
      questions: [{ question: "选一个", header: "问题", options: [{ label: "A" }] }],
      timeoutMs: 100,
    });
    for (let i = 0; i < 100 && listPendingQuestions(conv).length === 0; i++)
      await new Promise((r) => setTimeout(r, 10));

    // 80ms touch：跨过原超时点（100ms）后必须还挂着。
    await new Promise((r) => setTimeout(r, 80));
    touchPendingQuestion(listPendingQuestions(conv)[0]!.id);
    await new Promise((r) => setTimeout(r, 50));
    expect(listPendingQuestions(conv)).toHaveLength(1);

    // 不再 touch：重置后的 100ms 倒计时到期，正常按空答案收尾。
    expect(await qPromise).toEqual([]);
    expect(listPendingQuestions(conv)).toHaveLength(0);
  });

  test("已落定 / 不存在的请求 touch 返回 false（迟到的活动上报无害）", () => {
    expect(touchPendingPermission("no-such-id")).toBe(false);
    expect(touchPendingQuestion("no-such-id")).toBe(false);
  });
});
