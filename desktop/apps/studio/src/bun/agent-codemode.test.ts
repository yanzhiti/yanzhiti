/**
 * codemode 工具（pi-codemode 沙箱）的真实链路测试。
 *
 * 不 mock 沙箱：QuickJS wasm 真跑，桥接的是 agent-tools 的**真实**只读工具
 * （read_file / list_dir / glob / grep），验证四件事：
 *
 * 1. 脚本能通过桥接工具读工作区文件，text()/return 都能回到模型侧；
 * 2. 工具白名单之外的（write_file / bash）不会出现在沙箱的 ALL_TOOLS 里；
 * 3. 工作区之外的读取被工具内部的 assertReadable 拒绝（安全红线：沙箱不是越狱通道）；
 * 4. store/load 跨执行保持。
 */
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { buildReadOnlyTools, type ToolContext } from "./agent-tools";
import { createCodemodeTool } from "./agent-codemode";
import { rmTree } from "./test-support/rm-tree";

const workspace = join(import.meta.dir, "fixtures-codemode-tmp");

beforeAll(async () => {
  await rmTree(workspace);
  mkdirSync(workspace, { recursive: true });
  writeFileSync(
    join(workspace, "package.json"),
    JSON.stringify({ name: "codemode-demo", version: "3.1.4" }),
  );
  writeFileSync(join(workspace, "notes.txt"), "alpha\nbeta\ngamma\n");
});

afterAll(async () => {
  await rmTree(workspace);
});

const ctx: ToolContext = {
  workspace,
  allowShell: false,
  vision: false,
  conversationId: undefined,
  messageId: null,
};

const readOnlyTools = buildReadOnlyTools(ctx);
const codemode = createCodemodeTool({ tools: readOnlyTools });

describe("codemode（pi-codemode 沙箱桥接）", () => {
  test("桥接工具读文件：text() 输出与 return 值都回到模型侧", async () => {
    const result = await codemode.execute("call-1", {
      code: `
        const pkg = await tools.read_file({ path: "package.json" });
        const clean = pkg.replace(/^\\s*\\d+ \\| /gm, "").replace(/\\n\\n（[\\s\\S]*）\\s*$/, "");
        const version = JSON.parse(clean).version;
        text("version: " + version);
        return { version };
      `,
    });
    expect(result.isError).toBeFalsy();
    const text = result.content.map((b) => (b.type === "text" ? b.text : "")).join("\n");
    expect(text).toContain("version: 3.1.4");
    expect(text).toContain('"version": "3.1.4"');
  });

  test("白名单：ALL_TOOLS 只含只读工具，write/bash 不在", async () => {
    const result = await codemode.execute("call-2", {
      code: `
        text(JSON.stringify(ALL_TOOLS.map(t => t.name).sort()));
        return "ok";
      `,
    });
    const text = result.content.map((b) => (b.type === "text" ? b.text : "")).join("\n");
    const names = JSON.parse(text.split("\n")[0]!);
    expect(names).toEqual(["glob", "grep", "list_dir", "read_file"]);
  });

  test("沙箱无宿主能力：没有 fetch / process / require", async () => {
    const result = await codemode.execute("call-3", {
      code: `
        return {
          fetch: typeof fetch,
          process: typeof process,
          require: typeof require,
          Date: typeof Date,
        };
      `,
    });
    expect(result.isError).toBeFalsy();
    const text = result.content.map((b) => (b.type === "text" ? b.text : "")).join("\n");
    const value = JSON.parse(text.replace(/^return: /m, ""));
    expect(value).toEqual({
      fetch: "undefined",
      process: "undefined",
      require: "undefined",
      Date: "function",
    });
  });

  test("工作区之外的读取被拒（assertReadable 在工具内部生效）", async () => {
    const outside = join(workspace, "..", "..", "..", "package.json");
    const result = await codemode.execute("call-4", {
      code: `
        try {
          await tools.read_file({ path: ${JSON.stringify(outside)} });
          return "ESCAPED";
        } catch (e) {
          return "BLOCKED: " + e.message.slice(0, 20);
        }
      `,
    });
    expect(result.isError).toBeFalsy();
    const text = result.content.map((b) => (b.type === "text" ? b.text : "")).join("\n");
    expect(text).toContain("BLOCKED");
    expect(text).not.toContain("ESCAPED");
  });

  test("store/load 跨执行保持", async () => {
    await codemode.execute("call-5", {
      code: `store("counter", (load("counter") ?? 0) + 1); return load("counter");`,
    });
    const result = await codemode.execute("call-6", {
      code: `store("counter", (load("counter") ?? 0) + 1); return load("counter");`,
    });
    const text = result.content.map((b) => (b.type === "text" ? b.text : "")).join("\n");
    expect(text).toContain("2");
  });

  test("脚本抛错：isError + 错误信息回到模型侧", async () => {
    const result = await codemode.execute("call-7", {
      code: `throw new Error("boom-intentional");`,
    });
    expect(result.isError).toBe(true);
    const text = result.content.map((b) => (b.type === "text" ? b.text : "")).join("\n");
    expect(text).toContain("boom-intentional");
    expect((result.details as { error?: { kind?: string } }).error?.kind).toBe("script");
  });

  test("glob + grep 组合：多工具协作聚合", async () => {
    const result = await codemode.execute("call-8", {
      code: `
        const files = await tools.glob({ pattern: "**/*.json" });
        const notes = await tools.grep({ pattern: "beta", path: "." });
        text("json files: " + files.length + ", beta lines: " + notes.length);
        return "done";
      `,
    });
    expect(result.isError).toBeFalsy();
    const text = result.content.map((b) => (b.type === "text" ? b.text : "")).join("\n");
    expect(text).toContain("json files: 1");
  });
});
