/**
 * 工作区状态快照单测（InfiAgent file-centric state abstraction 的文本级实现）。
 *
 * 钉住三类行为：
 * 1. 提取正确性：文件台账（读/改/失败分列）、命令台账、证据原样保留不概括；
 * 2. 空输入/无工具历史返回 null（调用方回退普通占位，不注入空快照）；
 * 3. token 预算：超预算时丢弃低优先级段落，绝不超发。
 */
import { describe, expect, test } from "bun:test";

import {
  extractEvidenceLines,
  extractWorkspaceSnapshot,
  SNAPSHOT_MAX_TOKENS,
} from "./agent-workspace-snapshot";
import { estimateTokens } from "../shared/token-estimate";

/** 造一次「助手发起调用 → 收到结果」的配对。 */
const call = (id: string, name: string, args: Record<string, unknown>) => ({
  role: "assistant",
  content: [{ type: "toolCall", id, name, arguments: args }],
});
const result = (id: string, name: string, text: string) => ({
  role: "toolResult",
  toolCallId: id,
  toolName: name,
  content: [{ type: "text", text }],
});

describe("extractEvidenceLines", () => {
  test("只保留命中错误模式的行，且原样不概括", () => {
    const text = [
      "reading config...",
      "Error: ENOENT: no such file or directory, open '/x/y.json'",
      "3 files processed",
      "exit code 1",
    ].join("\n");
    const lines = extractEvidenceLines(text, 4);
    expect(lines).toHaveLength(2);
    expect(lines[0]).toContain("ENOENT");
    expect(lines[0]).toContain("/x/y.json");
    expect(lines[1]).toContain("exit code 1");
  });

  test("每行截断超长、按 maxLines 封顶", () => {
    const text = `${"x".repeat(500)} error\nanother failed line\nthird ERROR line`;
    const lines = extractEvidenceLines(text, 2);
    expect(lines).toHaveLength(2);
    expect(lines[0]!.length).toBeLessThanOrEqual(201); // 单行截断 200 + 省略号
  });

  test("stack trace 跟随行与错误行一起保留（缩进行 / Caused by）", () => {
    const text = [
      "Error: transaction failed during commit",
      "    at Transaction.commit (db/tx.ts:42)",
      "    at runMigration (db/migrate.ts:120)",
      "  Caused by: SQLITE_BUSY: database is locked",
      "at caller (main.ts:9)",
      "done",
    ].join("\n");
    const entries = extractEvidenceLines(text, 3);
    // 第一条证据块 = 错误行 + 缩进跟随行；顶格的 "at caller (main.ts:9)" 不被贪心吸收。
    expect(entries[0]).toContain("transaction failed");
    expect(entries[0]).toContain("at Transaction.commit (db/tx.ts:42)");
    expect(entries[0]).toContain("at runMigration (db/migrate.ts:120)");
    expect(entries[0]).toContain("SQLITE_BUSY");
    expect(entries[0]).not.toContain("caller");
  });

  test("非缩进的非跟随行不进证据块", () => {
    const text = "Error: build failed\n3 files changed\ndone";
    const entries = extractEvidenceLines(text, 3);
    expect(entries).toHaveLength(1);
    expect(entries[0]).toBe("Error: build failed");
  });

  test("无错误行返回空数组", () => {
    expect(extractEvidenceLines("all good\n42 files", 3)).toEqual([]);
    expect(extractEvidenceLines("", 3)).toEqual([]);
  });
});

describe("extractWorkspaceSnapshot", () => {
  test("无工具历史 → null（调用方回退普通占位）", () => {
    expect(extractWorkspaceSnapshot([])).toBeNull();
    expect(extractWorkspaceSnapshot([{ role: "user", content: "你好" }])).toBeNull();
    expect(
      extractWorkspaceSnapshot([
        { role: "assistant", content: [{ type: "text", text: "我在思考" }] },
      ]),
    ).toBeNull();
  });

  test("文件台账按读/改分列，路径去重保序并计数", () => {
    const messages = [
      call("c1", "read_file", { path: "src/a.ts" }),
      result("c1", "read_file", "export const x = 1;\n".repeat(50)),
      call("c2", "read_file", { path: "src/a.ts" }),
      result("c2", "read_file", "export const x = 2;\n".repeat(50)),
      call("c3", "edit_file", { path: "src/a.ts" }),
      result("c3", "edit_file", "edited ok"),
      call("c4", "read_file", { path: "src/b.ts" }),
      result("c4", "read_file", "content here"),
    ];
    const snapshot = extractWorkspaceSnapshot(messages)!;
    expect(snapshot).toContain("修改过的文件：src/a.ts");
    expect(snapshot).toContain("读过的文件/目录：src/a.ts（2 次）、src/b.ts");
  });

  test("读取失败进专门台账，错误证据原样保留", () => {
    const messages = [
      call("c1", "read_file", { path: "missing.json" }),
      result("c1", "read_file", "Error: ENOENT: no such file or directory, open 'missing.json'"),
    ];
    const snapshot = extractWorkspaceSnapshot(messages)!;
    expect(snapshot).toContain("读取失败：missing.json");
    expect(snapshot).toContain("ENOENT");
    expect(snapshot).toContain("missing.json");
  });

  test("命令台账保留命令原文，失败命令的证据行原样保留", () => {
    const messages = [
      call("c1", "bash", { command: "npm test" }),
      result("c1", "bash", "running...\nFAILED tests/a.test.ts\n  expected 2 to be 3\nexit code 1"),
      call("c2", "bash", { command: "git status" }),
      result("c2", "bash", "nothing to commit, working tree clean"),
    ];
    const snapshot = extractWorkspaceSnapshot(messages)!;
    expect(snapshot).toContain("npm test");
    expect(snapshot).toContain("git status");
    expect(snapshot).toContain("FAILED tests/a.test.ts");
    expect(snapshot).toContain("exit code 1");
  });

  test("未知工具不进台账（宁可少说，不可编造）", () => {
    const messages = [
      call("c1", "web_search", { query: "something" }),
      result("c1", "web_search", "10 results"),
    ];
    expect(extractWorkspaceSnapshot(messages)).toBeNull();
  });

  test("快照不超 token 预算：超限的低优先级段落被舍弃", () => {
    const messages = [];
    // 60 个不同文件的读取结果：台账远超 600 tokens，装配时应截断而不是硬塞。
    for (let i = 0; i < 60; i += 1) {
      messages.push(
        call(`c${i}`, "read_file", {
          path: `src/module${i}/very/long/path/that/keeps/going/file${i}.ts`,
        }),
      );
      messages.push(result(`c${i}`, "read_file", `content of module ${i}\n`.repeat(30)));
    }
    const snapshot = extractWorkspaceSnapshot(messages)!;
    expect(estimateTokens(snapshot)).toBeLessThanOrEqual(SNAPSHOT_MAX_TOKENS);
    // 截断发生时带"等共 N 项"的折叠提示，模型知道台账不完整。
    expect(snapshot).toContain("等共 60 项");
  });

  test("优先级：证据 > 修改 > 读取 > 命令（预算紧张时后段的先被丢）", () => {
    const messages = [
      call("e1", "bash", { command: "boom" }),
      result("e1", "bash", "Error: exploded badly\n".repeat(3)),
      call("w1", "write_file", { path: "out/important.ts" }),
      result("w1", "write_file", "written"),
    ];
    // 预算压到很小：证据必须活下来，文件台账可以被牺牲。
    const snapshot = extractWorkspaceSnapshot(messages, 60)!;
    expect(snapshot).toContain("exploded badly");
  });
});
