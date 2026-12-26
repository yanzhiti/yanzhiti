import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { buildMailTools } from "./agent-mail";
import { permissionRequestForTool } from "./permissions";
import { updateSettings } from "./db/settings";
import type { BuiltTool, ToolContext } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-mail-"));
});

afterEach(async () => {
  await rmTree(workspace);
});

const ctx: ToolContext = {
  get workspace() {
    return workspace;
  },
  allowShell: true,
} as ToolContext;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

function findTool(tools: BuiltTool[], name: string): BuiltTool {
  const found = tools.find((t) => t.name === name);
  if (!found) throw new Error(`tool not found: ${name}`);
  return found;
}

describe("send_mail 工具", () => {
  test("buildMailTools 在未启用时返回空数组", () => {
    updateSettings({ AGENT_MAIL_ENABLED: "0" });
    const tools = buildMailTools(ctx);
    expect(tools.length).toBe(0);
  });

  test("buildMailTools 在启用时返回 send_mail 工具", () => {
    updateSettings({ AGENT_MAIL_ENABLED: "1" });
    const tools = buildMailTools(ctx);
    // send_mail + read_mail + search_mail + reply_mail
    expect(tools.length).toBe(4);
    expect(tools[0]!.name).toBe("send_mail");
    expect(tools.map((t) => t.name)).toEqual([
      "send_mail",
      "read_mail",
      "search_mail",
      "reply_mail",
    ]);
  });

  test("缺少 to 参数时报错", async () => {
    updateSettings({ AGENT_MAIL_ENABLED: "1" });
    const tools = buildMailTools(ctx);
    const tool = findTool(tools, "send_mail");
    const result = await tool.execute("t1", { subject: "test", body: "hello" }, undefined);
    expect(textOf(result)).toContain("需要 to");
  });

  test("无效邮箱地址报错", async () => {
    updateSettings({ AGENT_MAIL_ENABLED: "1" });
    const tools = buildMailTools(ctx);
    const tool = findTool(tools, "send_mail");
    const result = await tool.execute(
      "t1",
      { to: "not-an-email", subject: "test", body: "hello" },
      undefined,
    );
    expect(textOf(result)).toContain("无效的邮箱");
  });

  test("缺少 body 参数报错", async () => {
    updateSettings({ AGENT_MAIL_ENABLED: "1" });
    const tools = buildMailTools(ctx);
    const tool = findTool(tools, "send_mail");
    const result = await tool.execute("t1", { to: "test@example.com", subject: "test" }, undefined);
    expect(textOf(result)).toContain("需要 body");
  });

  test("SMTP 未配置时报错并给出设置指引", async () => {
    updateSettings({
      AGENT_MAIL_ENABLED: "1",
      AGENT_SMTP_HOST: "",
      AGENT_SMTP_USER: "",
      AGENT_SMTP_PASS: "",
    });
    const tools = buildMailTools(ctx);
    const tool = findTool(tools, "send_mail");
    const result = await tool.execute(
      "t1",
      {
        to: "test@example.com",
        subject: "test",
        body: "hello",
      },
      undefined,
    );
    expect(textOf(result)).toContain("SMTP 未配置");
    expect(textOf(result)).toContain("设置");
  });

  test("附件不存在时报错", async () => {
    updateSettings({
      AGENT_MAIL_ENABLED: "1",
      AGENT_SMTP_HOST: "smtp.example.com",
      AGENT_SMTP_USER: "user@example.com",
      AGENT_SMTP_PASS: "pass",
      AGENT_SMTP_FROM: "user@example.com",
    });
    const tools = buildMailTools(ctx);
    const tool = findTool(tools, "send_mail");
    const result = await tool.execute(
      "t1",
      {
        to: "test@example.com",
        subject: "test",
        body: "hello",
        attachments: ["nonexistent.txt"],
      },
      undefined,
    );
    expect(textOf(result)).toContain("附件不存在");
  });
});

describe("send_mail 权限", () => {
  test("permissionRequestForTool 为 send_mail 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "send_mail",
      args: { to: "test@example.com", subject: "hello", body: "world" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("mail");
    expect(req!.pattern).toBe("test@example.com");
    expect(req!.title).toContain("发送邮件");
    expect(req!.title).toContain("test@example.com");
  });

  test("permissionRequestForTool 为 send_mail 带附件生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "send_mail",
      args: {
        to: "test@example.com",
        subject: "report",
        body: "see attached",
        attachments: ["report.pdf", "data.csv"],
      },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.detail).toHaveProperty("附件", "report.pdf, data.csv");
  });
});
