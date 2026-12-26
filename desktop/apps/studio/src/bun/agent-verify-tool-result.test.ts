import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { buildAgentTools } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(join(tmpdir(), "verify-tool-result-"));
});

afterEach(async () => {
  await rmTree(workspace);
});

function writePackage(lint: string): void {
  writeFileSync(join(workspace, "package.json"), JSON.stringify({ scripts: { lint } }), "utf8");
}

async function runVerify(): Promise<Record<string, unknown>> {
  const tool = buildAgentTools({ workspace, allowShell: true }).find((t) => t.name === "verify");
  if (!tool) throw new Error("verify tool not found");
  const result = await tool.execute("verify-call", { scope: "lint" });
  return result.details as Record<string, unknown>;
}

describe("verify 工具结果信号", () => {
  test("lint 失败时 details.verificationFailed=true（hook 据此不标记已验证）", async () => {
    writePackage("exit 1");
    expect((await runVerify()).verificationFailed).toBe(true);
  });

  test("lint 成功时不带失败标记", async () => {
    writePackage("exit 0");
    expect((await runVerify()).verificationFailed).toBeUndefined();
  });
});
