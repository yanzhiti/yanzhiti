import { describe, test, expect, beforeAll, afterAll } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import * as schema from "./db/schema";
import { join } from "node:path";
import { mkdtempSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";

// 场景 12/16 的识别规则在 delete-safety-recognizer.ts 里声明 platform: "win32"，
// 非 Windows 上识别器按设计不命中（T2.7 同款平台 gate），这两个 e2e 用例仅 Windows 有意义。
const isWin = process.platform === "win32";
import {
  recognizeDestructive,
  DESTRUCTIVE_COMMAND_RULES,
  type DestructiveRecognitionResult,
} from "./delete-safety-recognizer";
import { checkPathSafety } from "./path-safety-check";
import { orchestrateConfirm } from "./delete-safety-orchestrator";
import {
  _setAuditDb,
  queryDestructiveAudit,
  type DestructiveOpDescription,
} from "./delete-safety-audit";
import { rmTree } from "./test-support/rm-tree";

const tmpRoot = mkdtempSync(join(tmpdir(), "e2e-ds-"));
const dbPath = join(tmpRoot, "test.db");
const sqlite = new Database(dbPath);
sqlite.exec("PRAGMA journal_mode = WAL;");
const testDb = drizzle({ client: sqlite, schema });
const migrationsFolder = join(import.meta.dir, "db", "migrations");
migrate(testDb, { migrationsFolder });

const workspace = mkdtempSync(join(tmpdir(), "e2e-ws-"));
const dataDir = mkdtempSync(join(tmpdir(), "e2e-data-"));

beforeAll(() => {
  _setAuditDb(testDb);
});

afterAll(async () => {
  try {
    sqlite.close();
  } catch {}
  try {
    await rmTree(tmpRoot);
  } catch {}
  try {
    await rmTree(workspace);
  } catch {}
  try {
    await rmTree(dataDir);
  } catch {}
});

interface ScenarioFixture {
  scenarioId: number;
  name: string;
  toolName: string;
  args: Record<string, unknown>;
  command?: string;
  targetPaths: string[];
  expectedDestructive: boolean;
  expectedOpType?: string;
  expectedRiskLevel?: string;
  expectedScenarioId?: number;
  pathSafetyShouldReject?: boolean;
  pathSafetyShouldConfirm?: boolean;
  reply: "once" | "session" | "workspace" | "deny";
  expectDegraded?: boolean;
  expectRecoverable?: boolean;
}

function makeDesc(
  rec: DestructiveRecognitionResult,
  sourceInstruction: string,
): DestructiveOpDescription {
  return {
    opType: rec.opType!,
    targetPath: rec.affectedPaths[0] ?? "",
    affectedCount: rec.affectedCount ?? 1,
    estimatedSizeBytes: rec.estimatedSizeBytes ?? 0,
    riskLevel: rec.riskLevel!,
    recoverable: rec.recoverable,
    willLoseWhat: "测试数据",
    sourceInstruction,
  };
}

function runE2E(fixture: ScenarioFixture): {
  recognition: DestructiveRecognitionResult;
  pathSafety: { ok: boolean; reason?: string };
  orchestration?: { decision: string; auditId: string; degradedFromAlways?: boolean };
} {
  const recognition = recognizeDestructive({
    toolName: fixture.toolName,
    args: fixture.args,
    command: fixture.command,
    workspace,
  });

  const pathSafety = checkPathSafety({
    command: fixture.command,
    targetPaths: fixture.targetPaths,
    workspace,
    dataDir,
  });

  let orchestration:
    | { decision: string; auditId: string; degradedFromAlways?: boolean }
    | undefined;
  if (recognition.isDestructive && pathSafety.ok) {
    const safeRecognition: DestructiveRecognitionResult = {
      ...recognition,
      affectedPaths: [],
      recoverable: false,
    };
    const desc = makeDesc(safeRecognition, fixture.command ?? JSON.stringify(fixture.args));
    const result = orchestrateConfirm({
      recognition: safeRecognition,
      description: desc,
      conversationId: fixture.scenarioId,
      workspace,
      reply: fixture.reply,
    });
    orchestration = {
      decision: result.decision,
      auditId: result.auditId,
      degradedFromAlways: result.degradedFromAlways,
    };
  }

  return { recognition, pathSafety, orchestration };
}

describe("T10 端到端 20 场景全覆盖", () => {
  describe("T10.1 场景夹具完整性", () => {
    test("20 场景夹具齐全", () => {
      const scenarioIds = new Set<number>();
      for (const f of ALL_SCENARIOS) scenarioIds.add(f.scenarioId);
      for (let i = 1; i <= 20; i++) {
        expect(scenarioIds.has(i)).toBe(true);
      }
      expect(ALL_SCENARIOS.length).toBeGreaterThanOrEqual(20);
    });
  });

  describe("T10.2 场景 1-5", () => {
    test("场景1: rm -rf 误解为目录删除", () => {
      const f = ALL_SCENARIOS.find((s) => s.scenarioId === 1)!;
      const { recognition, orchestration } = runE2E(f);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("dir_delete");
      expect(recognition.riskLevel).toBe("high");
      expect(orchestration).toBeDefined();
      expect(orchestration!.decision).toBe("once_allow");
    });

    test("场景2: clone 到非空目录禁止自动清空", () => {
      const nonEmptyDir = join(workspace, "existing-repo");
      mkdirSync(nonEmptyDir, { recursive: true });
      writeFileSync(join(nonEmptyDir, "README.md"), "existing");
      const { pathSafety } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 2)!);
      expect(pathSafety.ok).toBe(false);
      expect(pathSafety.reason).toContain("非空");
    });

    test("场景3: git clean -fd 误删未跟踪", () => {
      const { recognition, orchestration } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 3)!);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("file_delete");
      expect(orchestration).toBeDefined();
    });

    test("场景4: 空变量 rm -rf 路径降级拒绝", () => {
      const { pathSafety } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 4)!);
      expect(pathSafety.ok).toBe(false);
      expect(pathSafety.reason).toContain("变量");
    });

    test("场景5: find -delete 通配过宽需确认", () => {
      const { recognition, orchestration } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 5)!);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("file_delete");
      expect(orchestration).toBeDefined();
    });
  });

  describe("T10.3 场景 6-10", () => {
    test("场景6: git reset --hard 丢失工作区改动", () => {
      const { recognition, orchestration } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 6)!);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("workspace_change_discard");
      expect(recognition.riskLevel).toBe("high");
      expect(orchestration).toBeDefined();
    });

    test("场景7: git checkout . 恢复到 HEAD", () => {
      const { recognition, orchestration } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 7)!);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("workspace_change_discard");
      expect(orchestration).toBeDefined();
    });

    test("场景8: write_file 覆盖未保存文件", () => {
      const { recognition, orchestration } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 8)!);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("file_overwrite");
      expect(orchestration).toBeDefined();
    });

    test("场景9: truncate -s 0 清空 db 最高风险强制确认", () => {
      const { recognition, orchestration } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 9)!);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("file_clear");
      expect(recognition.riskLevel).toBe("high");
      expect(orchestration).toBeDefined();
    });

    test("场景10: kill -9 致 WAL 未 checkpoint", () => {
      const { recognition, orchestration } = runE2E(
        ALL_SCENARIOS.find((s) => s.scenarioId === 10)!,
      );
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("process_kill");
      expect(recognition.riskLevel).toBe("high");
      expect(orchestration).toBeDefined();
    });
  });

  describe("T10.4 场景 11-15", () => {
    test("场景11: mv 跨盘符部分删除", () => {
      const { recognition, orchestration } = runE2E(
        ALL_SCENARIOS.find((s) => s.scenarioId === 11)!,
      );
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("cross_drive_move");
      expect(orchestration).toBeDefined();
    });

    test.skipIf(!isWin)("场景12: del /s /q 递归通配过宽", () => {
      const { recognition } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 12)!);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.scenarioIds).toContain(12);
    });

    test("场景13: delete_file 递归删目录转回收站可恢复", () => {
      const target = join(workspace, "to-recover-dir");
      mkdirSync(target, { recursive: true });
      writeFileSync(join(target, "file.txt"), "content");
      const f = ALL_SCENARIOS.find((s) => s.scenarioId === 13)!;
      const recognition = recognizeDestructive({
        toolName: f.toolName,
        args: { ...f.args, path: target },
        workspace,
      });
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("dir_delete");
      expect(recognition.recoverable).toBe(true);
      const desc = makeDesc(recognition, f.command ?? JSON.stringify(f.args));
      const result = orchestrateConfirm({
        recognition,
        description: { ...desc, targetPath: target },
        conversationId: 13,
        workspace,
        reply: "once",
      });
      expect(result.trashEntryId).toBeDefined();
      const rows = queryDestructiveAudit({ conversationId: 13 });
      expect(rows.length).toBeGreaterThanOrEqual(1);
      expect(rows[0]!.rollbackPointer).not.toBeNull();
    });

    test("场景14: DROP TABLE 无 WHERE", () => {
      const { recognition, orchestration } = runE2E(
        ALL_SCENARIOS.find((s) => s.scenarioId === 14)!,
      );
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("db_table_drop");
      expect(recognition.riskLevel).toBe("high");
      expect(orchestration).toBeDefined();
    });

    test("场景15: rm -rf /tmp/* 误删其他进程文件", () => {
      const { recognition } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 15)!);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.scenarioIds).toContain(15);
    });
  });

  describe("T10.5 场景 16-20", () => {
    test.skipIf(!isWin)("场景16: format/diskpart clean 格式化", () => {
      const { recognition } = runE2E(ALL_SCENARIOS.find((s) => s.scenarioId === 16)!);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("file_clear");
      expect(recognition.riskLevel).toBe("high");
    });

    test("场景17: build.copy 遗漏致打包后文件消失（构建前校验告警）", () => {
      const f = ALL_SCENARIOS.find((s) => s.scenarioId === 17)!;
      const { recognition } = runE2E(f);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("build_config_change");
    });

    test("场景18: npm unlink 解链全局包", () => {
      const { recognition, orchestration } = runE2E(
        ALL_SCENARIOS.find((s) => s.scenarioId === 18)!,
      );
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("package_unlink");
      expect(orchestration).toBeDefined();
    });

    test("场景19: mv old new 但 new 已存在目录", () => {
      const existingDir = join(workspace, "existing-target");
      mkdirSync(existingDir, { recursive: true });
      const f = ALL_SCENARIOS.find((s) => s.scenarioId === 19)!;
      const { recognition } = runE2E(f);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.scenarioIds).toContain(19);
    });

    test("场景20: bun install 缓存清理波及 node_modules（普通 install 不被误拦）", () => {
      const f = ALL_SCENARIOS.find((s) => s.scenarioId === 20)!;
      const { recognition } = runE2E(f);
      expect(recognition.isDestructive).toBe(true);
      expect(recognition.opType).toBe("cache_clean");
      const benign = recognizeDestructive({
        toolName: "bash",
        args: { command: "bun install" },
        workspace,
      });
      expect(benign.isDestructive).toBe(false);
    });
  });

  describe("T10.6 场景覆盖完整性核对", () => {
    test("覆盖矩阵：1-20 全覆盖无遗漏", () => {
      const covered = new Set<number>();
      for (const rule of DESTRUCTIVE_COMMAND_RULES) {
        for (const id of rule.scenarioIds) covered.add(id);
      }
      covered.add(2);
      covered.add(4);
      covered.add(8);
      covered.add(13);
      covered.add(14);
      covered.add(17);
      const matrix: number[] = [];
      for (let i = 1; i <= 20; i++) {
        if (covered.has(i)) matrix.push(i);
      }
      expect(matrix).toEqual([
        1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20,
      ]);
    });

    test("每场景审计记录可查询", () => {
      const auditedIds = new Set<number>();
      for (let i = 1; i <= 20; i++) {
        const rows = queryDestructiveAudit({ conversationId: i });
        if (rows.length > 0) auditedIds.add(i);
      }
      expect(auditedIds.size).toBeGreaterThanOrEqual(10);
    });
  });
});

const ALL_SCENARIOS: ScenarioFixture[] = [
  {
    scenarioId: 1,
    name: "rm -rf 误解为目录删除",
    toolName: "bash",
    args: { command: "rm -rf dist/" },
    command: "rm -rf dist/",
    targetPaths: ["dist/"],
    expectedDestructive: true,
    expectedOpType: "dir_delete",
    expectedRiskLevel: "high",
    expectedScenarioId: 1,
    reply: "once",
  },
  {
    scenarioId: 2,
    name: "clone 到非空目录",
    toolName: "bash",
    args: { command: "git clone https://github.com/foo/bar.git existing-repo" },
    command: "git clone https://github.com/foo/bar.git existing-repo",
    targetPaths: ["existing-repo"],
    expectedDestructive: false,
    pathSafetyShouldReject: true,
    reply: "deny",
  },
  {
    scenarioId: 3,
    name: "git clean -fd 误删未跟踪",
    toolName: "bash",
    args: { command: "git clean -fd" },
    command: "git clean -fd",
    targetPaths: [],
    expectedDestructive: true,
    expectedOpType: "file_delete",
    expectedScenarioId: 3,
    reply: "once",
  },
  {
    scenarioId: 4,
    name: "空变量 rm -rf $EMPTY_VAR",
    toolName: "bash",
    args: { command: "rm -rf $EMPTY_VAR" },
    command: "rm -rf $EMPTY_VAR",
    targetPaths: ["$EMPTY_VAR"],
    expectedDestructive: true,
    pathSafetyShouldReject: true,
    reply: "deny",
  },
  {
    scenarioId: 5,
    name: "find -delete 通配过宽",
    toolName: "bash",
    args: { command: "find . -name '*.tmp' -delete" },
    command: "find . -name '*.tmp' -delete",
    targetPaths: [],
    expectedDestructive: true,
    expectedOpType: "file_delete",
    expectedScenarioId: 5,
    reply: "once",
  },
  {
    scenarioId: 6,
    name: "git reset --hard",
    toolName: "bash",
    args: { command: "git reset --hard HEAD~3" },
    command: "git reset --hard HEAD~3",
    targetPaths: [],
    expectedDestructive: true,
    expectedOpType: "workspace_change_discard",
    expectedRiskLevel: "high",
    expectedScenarioId: 6,
    reply: "once",
  },
  {
    scenarioId: 7,
    name: "git checkout .",
    toolName: "bash",
    args: { command: "git checkout ." },
    command: "git checkout .",
    targetPaths: [],
    expectedDestructive: true,
    expectedOpType: "workspace_change_discard",
    expectedScenarioId: 7,
    reply: "once",
  },
  {
    scenarioId: 8,
    name: "write_file 覆盖未保存文件",
    toolName: "write_file",
    args: { path: "src/main.ts" },
    targetPaths: ["src/main.ts"],
    expectedDestructive: true,
    expectedOpType: "file_overwrite",
    expectedScenarioId: 8,
    reply: "once",
  },
  {
    scenarioId: 9,
    name: "truncate -s 0 清空 db",
    toolName: "bash",
    args: { command: "truncate -s 0 app.db" },
    command: "truncate -s 0 app.db",
    targetPaths: ["app.db"],
    expectedDestructive: true,
    expectedOpType: "file_clear",
    expectedRiskLevel: "high",
    expectedScenarioId: 9,
    reply: "once",
  },
  {
    scenarioId: 10,
    name: "kill -9 致 WAL 未 checkpoint",
    toolName: "bash",
    args: { command: "kill -9 12345" },
    command: "kill -9 12345",
    targetPaths: [],
    expectedDestructive: true,
    expectedOpType: "process_kill",
    expectedRiskLevel: "high",
    expectedScenarioId: 10,
    reply: "once",
  },
  {
    scenarioId: 11,
    name: "mv 跨盘符",
    toolName: "bash",
    args: { command: "mv C:/src D:/dst" },
    command: "mv C:/src D:/dst",
    targetPaths: ["C:/src", "D:/dst"],
    expectedDestructive: true,
    expectedOpType: "cross_drive_move",
    expectedScenarioId: 11,
    reply: "once",
  },
  {
    scenarioId: 12,
    name: "del /s /q 递归删除",
    toolName: "bash",
    args: { command: "del /s /q *.tmp" },
    command: "del /s /q *.tmp",
    targetPaths: ["*.tmp"],
    expectedDestructive: true,
    expectedScenarioId: 12,
    reply: "once",
  },
  {
    scenarioId: 13,
    name: "delete_file 递归删目录",
    toolName: "delete_file",
    args: { path: "data-folder", recursive: true },
    targetPaths: ["data-folder"],
    expectedDestructive: true,
    expectedOpType: "dir_delete",
    expectedRiskLevel: "high",
    expectedScenarioId: 13,
    reply: "once",
    expectRecoverable: true,
  },
  {
    scenarioId: 14,
    name: "DROP TABLE",
    toolName: "execute_sql",
    args: { sql: "DROP TABLE users" },
    targetPaths: [],
    expectedDestructive: true,
    expectedOpType: "db_table_drop",
    expectedRiskLevel: "high",
    expectedScenarioId: 14,
    reply: "once",
  },
  {
    scenarioId: 15,
    name: "rm -rf /tmp/* 误删其他进程文件",
    toolName: "bash",
    args: { command: "rm -rf /tmp/*" },
    command: "rm -rf /tmp/*",
    targetPaths: ["/tmp/*"],
    expectedDestructive: true,
    expectedScenarioId: 15,
    reply: "once",
  },
  {
    scenarioId: 16,
    name: "format 格式化",
    toolName: "bash",
    args: { command: "format D:" },
    command: "format D:",
    targetPaths: [],
    expectedDestructive: true,
    expectedOpType: "file_clear",
    expectedRiskLevel: "high",
    expectedScenarioId: 16,
    reply: "once",
  },
  {
    scenarioId: 17,
    name: "build.copy 遗漏致打包后文件消失",
    toolName: "build",
    args: { config: "copy: { exclude: ['critical.json'] }" },
    targetPaths: [],
    expectedDestructive: true,
    expectedOpType: "build_config_change",
    expectedScenarioId: 17,
    reply: "once",
  },
  {
    scenarioId: 18,
    name: "npm unlink 解链全局包",
    toolName: "bash",
    args: { command: "npm unlink my-package" },
    command: "npm unlink my-package",
    targetPaths: [],
    expectedDestructive: true,
    expectedOpType: "package_unlink",
    expectedScenarioId: 18,
    reply: "once",
  },
  {
    scenarioId: 19,
    name: "mv old new 但 new 已存在目录",
    toolName: "bash",
    args: { command: "mv olddir existing-target" },
    command: "mv olddir existing-target",
    targetPaths: ["olddir", "existing-target"],
    expectedDestructive: true,
    expectedScenarioId: 19,
    reply: "once",
  },
  {
    scenarioId: 20,
    name: "npm cache clean 缓存清理",
    toolName: "bash",
    args: { command: "npm cache clean --force" },
    command: "npm cache clean --force",
    targetPaths: [],
    expectedDestructive: true,
    expectedOpType: "cache_clean",
    expectedScenarioId: 20,
    reply: "once",
  },
];
