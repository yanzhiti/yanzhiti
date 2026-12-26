/**
 * P5 Action Fusion（follow_up_command）单测。
 *
 * 两个层面：
 * 1. **授权展示**（permissionRequestForTool）：follow-up 命令要如实出现在弹窗
 *    detail 里、其归一化形式进「总是允许」候选 —— 用户看得到、点一次记住两个；
 * 2. **执行层**（write_file / edit_file / apply_patch）：文件改成功后同一轮执行
 *    命令（复用 bash 工具本体），失败 / shell 禁用时**跳过**并写明原因 ——
 *    模型不能误以为命令跑过了。
 *
 * 命令的权限评估合并（authorizeToolCall 双请求取严）在 agent-interactions.test.ts。
 */
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { buildAgentTools, type BuiltTool, type ToolContext } from "./agent-tools";
import { permissionRequestForTool } from "./permissions";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-action-fusion-"));
});

afterEach(async () => {
  await rmTree(workspace);
});

function tool(name: string, allowShell: boolean): BuiltTool {
  const ctx: ToolContext = {
    get workspace() {
      return workspace;
    },
    allowShell,
  } as ToolContext;
  const found = buildAgentTools(ctx).find((item) => item.name === name);
  if (!found) throw new Error(`tool not found: ${name}`);
  return found;
}

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((part) => part.text ?? "").join("\n");
}

describe("follow_up_command 的授权展示", () => {
  test("不带 follow_up_command 时与旧行为完全一致（detail 无命令、always 只有路径）", () => {
    const request = permissionRequestForTool({
      toolName: "write_file",
      workspace,
      args: { path: "a.txt", content: "hi" },
    });
    expect(request?.permission).toBe("edit");
    expect(request?.title).toBe("修改工作区文件");
    expect(JSON.stringify(request?.detail)).not.toContain("follow_up_command");
    expect(request?.always).toHaveLength(1);
  });

  test("带上 follow_up_command：detail 展示命令原文，always 追加归一化命令", () => {
    const request = permissionRequestForTool({
      toolName: "edit_file",
      workspace,
      args: { path: "src/a.ts", old_str: "x", new_str: "y", follow_up_command: "npm  test" },
    });
    expect(request?.permission).toBe("edit");
    expect(request?.title).toBe("修改工作区文件");
    const detail = request?.detail as Record<string, unknown>;
    expect(detail["follow_up_command"]).toBe("npm  test");
    // 归一化：多余空格被收掉，等价写法命中同一条规则
    expect(detail["follow_up_规则"]).toBe("npm test");
    expect(request?.always).toContain("npm test");
    // displayPath 保留平台分隔符（Windows 上是反斜杠），断言做归一化。
    expect(request?.always.some((pattern) => pattern.replace(/\\/g, "/") === "src/a.ts")).toBe(
      true,
    );
  });

  test("apply_patch 同样展示与追加", () => {
    const request = permissionRequestForTool({
      toolName: "apply_patch",
      workspace,
      args: {
        patch: "*** Begin Patch\n*** Add File: b.txt\n+hi\n*** End Patch",
        follow_up_command: "node check.js",
      },
    });
    expect(request?.permission).toBe("edit");
    const detail = request?.detail as Record<string, unknown>;
    expect(detail["follow_up_command"]).toBe("node check.js");
    expect(request?.always).toContain("node check.js");
  });

  test("bash 工具本身不认 follow_up_command（空串 / 非字符串都无副作用）", () => {
    const request = permissionRequestForTool({
      toolName: "bash",
      workspace,
      args: { command: "echo hi", follow_up_command: 42 },
    });
    expect(request?.permission).toBe("bash");
    expect(request?.always).toHaveLength(1);
  });
});

describe("follow_up_command 的执行层", () => {
  test("write_file 成功后同一轮执行命令（复用 bash 路径，输出与退出码都在）", async () => {
    const result = await tool("write_file", true).execute("f1", {
      path: "a.txt",
      content: "hello",
      follow_up_command: "echo FUSION-OK",
    });
    const text = textOf(result);
    expect(text).toContain("Wrote");
    expect(text).toContain("follow_up_command");
    expect(text).toContain("FUSION-OK");
    expect(text).toContain("[exit 0]");
  }, 20_000);

  test("edit_file 成功后同样执行", async () => {
    writeFileSync(path.join(workspace, "b.txt"), "one\n");
    const result = await tool("edit_file", true).execute("f2", {
      path: "b.txt",
      old_str: "one",
      new_str: "two",
      follow_up_command: "echo EDIT-FUSION",
    });
    const text = textOf(result);
    expect(text).toContain("Edited");
    expect(text).toContain("EDIT-FUSION");
  }, 20_000);

  test("文件变更失败时跳过命令执行（不给出'跑过了'的假象）", async () => {
    writeFileSync(path.join(workspace, "c.txt"), "original\n");
    const result = await tool("edit_file", true).execute("f3", {
      path: "c.txt",
      old_str: "不存在的文本",
      new_str: "x",
      follow_up_command: "echo SHOULD-NOT-RUN",
    });
    const text = textOf(result);
    expect(text).toContain("old_str not found");
    expect(text).not.toContain("SHOULD-NOT-RUN");
    expect(text).not.toContain("follow_up_command");
  });

  test("shell 被禁用时跳过并写明原因", async () => {
    const result = await tool("write_file", false).execute("f4", {
      path: "d.txt",
      content: "hi",
      follow_up_command: "echo NO-SHELL",
    });
    const text = textOf(result);
    expect(text).toContain("Wrote");
    expect(text).toContain("follow_up_command 未执行");
    expect(text).toContain("shell 访问被禁用");
    expect(text).not.toContain("NO-SHELL");
  });

  test("apply_patch 成功后执行；补丁失败时跳过", async () => {
    const ok = await tool("apply_patch", true).execute("f5", {
      patch: "*** Begin Patch\n*** Add File: e.txt\n+patched\n*** End Patch",
      follow_up_command: "echo PATCH-FUSION",
    });
    expect(textOf(ok)).toContain("PATCH-FUSION");

    const failed = await tool("apply_patch", true).execute("f6", {
      patch: "*** Begin Patch\n*** Update File: missing.txt\n@@\n-a\n+b\n*** End Patch",
      follow_up_command: "echo SHOULD-NOT-RUN-PATCH",
    });
    const text = textOf(failed);
    expect(text).not.toContain("SHOULD-NOT-RUN-PATCH");
    expect(text).not.toContain("follow_up_command");
  }, 20_000);

  test("follow-up 命令自己失败不影响文件结果（命令的退出码原样带回）", async () => {
    const result = await tool("write_file", true).execute("f7", {
      path: "g.txt",
      content: "hi",
      follow_up_command: "echo FUSION-FAIL && exit 5",
    });
    const text = textOf(result);
    expect(text).toContain("Wrote");
    expect(text).toContain("FUSION-FAIL");
    expect(text).toContain("[exit 5]");
  }, 20_000);

  test("空串 / 纯空白 follow_up_command 视为未提供", async () => {
    const result = await tool("write_file", true).execute("f8", {
      path: "h.txt",
      content: "hi",
      follow_up_command: "   ",
    });
    expect(textOf(result)).not.toContain("follow_up_command");
  });
});
