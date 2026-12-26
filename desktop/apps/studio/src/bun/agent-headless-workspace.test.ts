/**
 * 第十一批 F3：headless 通道工作区——新增配置项 + 启动日志写明，不改默认行为。
 *
 * 证据等级：纯构造（测纯函数 + 源码接线断言），非 app.log 重建。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { resolveHeadlessWorkspace, type WorkspaceSource } from "./agent-headless";

const WS = "D:\\YANZHITIDESK10";

describe("F3 headless 工作区解析", () => {
  test("显式 workspace 优先，来源 = explicit", () => {
    const r = resolveHeadlessWorkspace("  D:/explicit/proj  ", "", WS);
    expect(r.workspace.replace(/\\/g, "/")).toBe("D:/explicit/proj");
    expect(r.source).toBe("explicit");
  });

  test("未显式传、但配了 headless 工作区项 → 用它，来源 = setting", () => {
    const r = resolveHeadlessWorkspace(undefined, WS, "C:/fallback");
    expect(r.workspace).toBe(WS);
    expect(r.source).toBe("setting");
  });

  test("都没配 → 沿用现状默认工作区，来源 = default", () => {
    const r = resolveHeadlessWorkspace(undefined, "", "C:/Users/Admin/.yanzhiti-desk/workspace");
    expect(r.workspace).toBe("C:/Users/Admin/.yanzhiti-desk/workspace");
    expect(r.source).toBe("default");
  });

  test("新增配置项 AGENT_HEADLESS_WORKSPACE 已在 settings 注册（联合/scope/default）", () => {
    const settings = readFileSync(
      new URL("./db/settings.ts", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1"),
      "utf8",
    );
    expect(settings).toContain('"AGENT_HEADLESS_WORKSPACE"');
    expect(settings).toMatch(/AGENT_HEADLESS_WORKSPACE:\s*"account"/);
    expect(settings).toMatch(/AGENT_HEADLESS_WORKSPACE:\s*""[,}]/);
  });

  test("接线：runHeadlessAgent 启动写结构化日志 agent.headless.start 含 workspace", () => {
    const src = readFileSync(
      new URL("./agent-headless.ts", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1"),
      "utf8",
    );
    expect(src).toContain("agent.headless.start");
    expect(src).toMatch(/resolveHeadlessWorkspace\(/);
  });
});
