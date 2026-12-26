/**
 * 上下文交接单测：收网结论核验（InfiAgent 错误传播警告的确定性防线）。
 *
 * verifyRewindReport 是 fail-open 的：只给提醒、不阻断收网。这里钉住的是
 * "该提醒的必须提醒、不该提醒的绝不误报"。
 */
import { describe, expect, test } from "bun:test";

import { verifyRewindReport, handoffMessage, HANDOFF_SYSTEM_SECTION } from "./agent-handoff";

const WORKSPACE = "/tmp/yanzhiti-ws";
/** 注入的存在性判定：只认 WORKSPACE 下显式登记的路径（分隔符/大小写归一，抵消 join 的平台差异）。 */
const norm = (p: string) => p.replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
const makeExists =
  (existing: string[]) =>
  (p: string): boolean =>
    existing.map(norm).includes(norm(p));

describe("交接文案（2026-11-16 修复 B1：禁止把压缩点当终点）", () => {
  test("handoffMessage 明确声明不是任务结束、禁止只说继续就停", () => {
    const msg = handoffMessage(90, true);
    expect(msg).not.toBeNull();
    expect(msg).toContain("这不是任务结束");
    expect(msg).toContain("立即继续调用工具");
    expect(msg).toContain("禁止只回复");
    // 现有的 search_history 找回指引仍在
    expect(msg).toContain("search_history");
  });

  test("没有压缩时不注入（droppedCount<=0）", () => {
    expect(handoffMessage(0, false)).toBeNull();
    expect(handoffMessage(-1, false)).toBeNull();
  });

  test("系统交接指南含同样的禁令", () => {
    expect(HANDOFF_SYSTEM_SECTION).toContain("压缩不是任务结束");
    expect(HANDOFF_SYSTEM_SECTION).toContain("交接后必须立即继续调用工具");
  });
});

describe("verifyRewindReport", () => {
  const goodReport =
    "迁移已完成：src/bun/db/schema.ts 新增了 users 表字段，src/bun/db/index.ts 的迁移入口已接入。" +
    "验收：bun test src/bun/db/migrate-reconcile.test.ts 6 例全过，无行为回归。";

  test("路径都存在、结论够长 → null（不提醒）", () => {
    const exists = makeExists([
      "/tmp/yanzhiti-ws/src/bun/db/schema.ts",
      "/tmp/yanzhiti-ws/src/bun/db/index.ts",
      "/tmp/yanzhiti-ws/src/bun/db/migrate-reconcile.test.ts",
    ]);
    expect(verifyRewindReport(goodReport, WORKSPACE, exists)).toBeNull();
  });

  test("引用了不存在的路径 → 提醒列出缺失路径", () => {
    const exists = makeExists(["/tmp/yanzhiti-ws/src/bun/db/schema.ts"]);
    const caution = verifyRewindReport(
      "改动完成于 src/bun/db/schema.ts 与 src/bun/db/nonexistent-helper.ts，测试全过。",
      WORKSPACE,
      exists,
    );
    expect(caution).toContain("不存在的路径");
    expect(caution).toContain("src/bun/db/nonexistent-helper.ts");
    expect(caution).not.toContain("schema.ts 与");
  });

  test("结论过短 → 提醒自包含要求", () => {
    const caution = verifyRewindReport("完成了。", WORKSPACE, makeExists([]));
    expect(caution).toContain("自包含");
  });

  test("URL 不当路径检查（http 链接不误报）", () => {
    const report =
      "调研结论：参考 https://example.com/docs/api/reference 的认证流程，" +
      "在 src/auth/provider.ts 里实现了同样的握手，测试覆盖了全部边界，验收标准已满足。";
    const caution = verifyRewindReport(
      report,
      WORKSPACE,
      makeExists(["/tmp/yanzhiti-ws/src/auth/provider.ts"]),
    );
    expect(caution).toBeNull();
  });

  test("两个提醒可以同时出现", () => {
    const caution = verifyRewindReport("见 src/missing.ts", WORKSPACE, makeExists([]));
    expect(caution).toContain("自包含");
    expect(caution).toContain("不存在的路径");
  });
});
