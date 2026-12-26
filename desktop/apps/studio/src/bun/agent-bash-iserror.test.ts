import { describe, expect, test } from "bun:test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { buildAgentTools, type BuiltTool } from "./agent-tools";

/**
 * H1（第三批）：bash 命令级失败必须被标为工具失败（details.error），
 * 否则内核把 exit 255 / "命令不存在" 全记成 is_error=0，模型看不见失败、
 * 诊断日志也失真（conv29 F5：7 条隐藏失败）。
 */
describe("H1 bash 命令级失败应标记 isError", () => {
  let workspace: string;
  let bash: BuiltTool;

  const setup = () => {
    workspace = mkdtempSync(join(tmpdir(), "yanzhiti-h1-bash-"));
    bash = buildAgentTools({ workspace, allowShell: true }).find((t) => t.name === "bash")!;
  };
  const teardown = () => rmSync(workspace, { recursive: true, force: true });

  test("非零退出码（exit 7）应返回 details.error", async () => {
    setup();
    try {
      const result = await bash.execute("h1-exit7", { command: "exit 7" });
      const details = (result as { details?: { error?: string } }).details;
      expect(details?.error).toBeTruthy();
      expect(JSON.stringify(result)).toContain("[exit 7]");
    } finally {
      teardown();
    }
  });

  test("命令不存在（不认的命令名）应返回 details.error", async () => {
    setup();
    try {
      const command = process.platform === "win32"
        ? "yanzhiti-no-such-command-9f7a"
        : "yanzhiti-no-such-command-9f7a";
      const result = await bash.execute("h1-nocmd", { command });
      const details = (result as { details?: { error?: string } }).details;
      expect(details?.error).toBeTruthy();
    } finally {
      teardown();
    }
  });

  test("成功命令（exit 0）不应带 details.error", async () => {
    setup();
    try {
      const result = await bash.execute("h1-ok", { command: "echo H1_OK" });
      const details = (result as { details?: { error?: string } }).details;
      expect(details?.error).toBeFalsy();
      expect(JSON.stringify(result)).toContain("H1_OK");
    } finally {
      teardown();
    }
  });
});
