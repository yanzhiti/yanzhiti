import { afterAll, describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "./db/schema";
import { mockModulePartial } from "./test-mocks";
import { rmTree } from "./test-support/rm-tree";

/**
 * irreversibilityOf 单测（Palantir 启示 10：按动作不可逆性自动分级）。
 * 纯函数测试 —— mock 掉 db/settings 让模块能加载，只测分级逻辑。
 */
const tmpDb = join(tmpdir(), `perm-irrev-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "./db/migrations") });

const settingsMap: Record<string, string> = {};
await mockModulePartial<typeof import("./db")>("./db", { db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key: string) => settingsMap[key] ?? "",
  updateSettings: () => {},
} as any);
await mockModulePartial<typeof import("./agent-spill")>("./agent-spill", {
  isSpillPath: () => false,
} as any);
await mockModulePartial<typeof import("./agent-verify")>("./agent-verify", {
  detectVerifyPlans: () => false,
  VERIFY_SCOPES: {},
} as any);
await mockModulePartial<typeof import("./app-log")>("./app-log", { logEvent: () => {} } as any);

const { irreversibilityOf, UNGATED_TOOLS } = await import("./permissions");

afterAll(async () => {
  try {
    await rmTree(tmpDb);
  } catch {}
});

describe("irreversibilityOf — 只读工具 → low", () => {
  test("UNGATED_TOOLS 里的工具 → low", () => {
    for (const tool of UNGATED_TOOLS) {
      const r = irreversibilityOf(tool, {}, { permission: "read", pattern: "" });
      expect(r).toBe("low");
    }
  });

  test("read / websearch / webfetch 权限 → low", () => {
    expect(irreversibilityOf("some_tool", {}, { permission: "read", pattern: "" })).toBe("low");
    expect(irreversibilityOf("some_tool", {}, { permission: "websearch", pattern: "" })).toBe(
      "low",
    );
    expect(irreversibilityOf("some_tool", {}, { permission: "webfetch", pattern: "" })).toBe("low");
  });

  test("knowledge / memory / media → low", () => {
    expect(irreversibilityOf("kb_search", {}, { permission: "knowledge", pattern: "" })).toBe(
      "low",
    );
    expect(irreversibilityOf("mem_search", {}, { permission: "memory", pattern: "" })).toBe("low");
    expect(irreversibilityOf("img_search", {}, { permission: "media", pattern: "" })).toBe("low");
  });

  test("todo / ask / task → low", () => {
    expect(irreversibilityOf("todo_write", {}, { permission: "todo", pattern: "" })).toBe("low");
    expect(irreversibilityOf("ask_user", {}, { permission: "ask", pattern: "" })).toBe("low");
    expect(irreversibilityOf("task_run", {}, { permission: "task", pattern: "" })).toBe("low");
  });
});

describe("irreversibilityOf — 高不可逆 → high", () => {
  test("bash + rm -rf → high", () => {
    const r = irreversibilityOf(
      "bash",
      { command: "rm -rf /" },
      { permission: "bash", pattern: "rm -rf /" },
    );
    expect(r).toBe("high");
  });

  test("bash + sudo → high", () => {
    const r = irreversibilityOf(
      "bash",
      { command: "sudo apt install" },
      { permission: "bash", pattern: "sudo apt install" },
    );
    expect(r).toBe("high");
  });

  test("mail → high", () => {
    expect(irreversibilityOf("send_mail", {}, { permission: "mail", pattern: "" })).toBe("high");
  });

  test("process_manage kill → high", () => {
    expect(
      irreversibilityOf("proc", { action: "kill" }, { permission: "process_manage", pattern: "" }),
    ).toBe("high");
    expect(
      irreversibilityOf(
        "proc",
        { action: "killall" },
        { permission: "process_manage", pattern: "" },
      ),
    ).toBe("high");
  });

  test("sandbox_escalation → high", () => {
    expect(
      irreversibilityOf("sandbox", {}, { permission: "sandbox_escalation", pattern: "" }),
    ).toBe("high");
  });

  test("doom_loop → high", () => {
    expect(irreversibilityOf("doom", {}, { permission: "doom_loop", pattern: "" })).toBe("high");
  });
});

describe("irreversibilityOf — 中等可恢复 → medium", () => {
  test("bash + 普通命令 → medium", () => {
    const r = irreversibilityOf(
      "bash",
      { command: "npm test" },
      { permission: "bash", pattern: "npm test" },
    );
    expect(r).toBe("medium");
  });

  test("process_manage 非 kill → medium", () => {
    expect(
      irreversibilityOf("proc", { action: "list" }, { permission: "process_manage", pattern: "" }),
    ).toBe("medium");
  });

  test("edit → medium", () => {
    expect(irreversibilityOf("write_file", {}, { permission: "edit", pattern: "src/a.ts" })).toBe(
      "medium",
    );
  });

  test("external_directory → medium", () => {
    expect(
      irreversibilityOf("read_file", {}, { permission: "external_directory", pattern: "/etc" }),
    ).toBe("medium");
  });

  test("image_edit / file_download / mcp → medium", () => {
    expect(irreversibilityOf("img_edit", {}, { permission: "image_edit", pattern: "" })).toBe(
      "medium",
    );
    expect(irreversibilityOf("download", {}, { permission: "file_download", pattern: "" })).toBe(
      "medium",
    );
    expect(irreversibilityOf("mcp_tool", {}, { permission: "mcp", pattern: "" })).toBe("medium");
  });

  test("未知权限 → medium（默认）", () => {
    expect(irreversibilityOf("unknown", {}, { permission: "unknown_perm", pattern: "" })).toBe(
      "medium",
    );
  });
});
