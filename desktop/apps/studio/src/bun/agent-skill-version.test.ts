import { afterAll, beforeEach, describe, expect, test } from "bun:test";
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
 * 循环采纳检测（P2 去退化）单测：行级 Jaccard + 连续近似判定。
 * 隔离套路同 evolution.test（临时 DB + mock settings/app-log/central-repo）。
 */
const tmpDb = join(tmpdir(), `skill-version-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "./db/migrations") });

await mockModulePartial<typeof import("./db")>("./db", { db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: () => "",
  getNumericSetting: () => 0,
} as any);
await mockModulePartial<typeof import("./app-log")>("./app-log", { logEvent: () => {} } as any);
await mockModulePartial<typeof import("./skills/central-repo")>("./skills/central-repo", {
  centralSkillDir: (id: string) => join(tmpdir(), `skill-version-central-${process.pid}`, id),
  ensureCentralRepo: () => {},
  muteSelfWrites: () => {},
} as any);

const SV = await import("./agent-skill-version");

const lines = (n: number, tag: string) =>
  Array.from({ length: n }, (_, i) => `${tag}-line-${i}`).join("\n");

let seq = 0;
function insertVersion(skillId: string, adoptedContent: string | null): string {
  const versionId = `v-test${(seq += 1).toString(16).padStart(8, "0")}`;
  db.insert(schema.agentSkillVersions)
    .values({
      skillId,
      versionId,
      snapshotContent: null,
      adoptedContent,
      parentVersion: null,
      evolutionRound: seq,
      competenceSnapshot: null,
      active: 0,
      createdAt: Date.now() + seq,
    })
    .run();
  return versionId;
}

beforeEach(() => {
  db.delete(schema.agentSkillVersions).run();
  seq = 0;
});
afterAll(async () => {
  try {
    await rmTree(tmpDb);
  } catch {}
});

describe("detectAdoptionLoop（循环采纳检测）", () => {
  test("历史不足 2 条 → none", () => {
    insertVersion("sk-a", lines(100, "a"));
    const v = SV.detectAdoptionLoop("sk-a", lines(100, "a"));
    expect(v.severity).toBe("none");
  });

  test("新内容与上一版差异大 → none", () => {
    insertVersion("sk-b", lines(100, "old"));
    const v = SV.detectAdoptionLoop("sk-b", lines(100, "new"));
    expect(v.severity).toBe("none");
  });

  test("新内容 ≈ 上一版，但上两版之间差异大 → warn（不误伤首次近似）", () => {
    // V1 与 V2 差异大（换了 10 行内容）
    insertVersion("sk-c", lines(90, "gen1") + "\n" + lines(10, "uniq1"));
    insertVersion("sk-c", lines(90, "gen1") + "\n" + lines(10, "uniq2"));
    // 新内容只比 V2 多一行（100 行基准 → jaccard ≈ 0.99 ≥ 0.97）
    const v = SV.detectAdoptionLoop(
      "sk-c",
      lines(90, "gen1") + "\n" + lines(10, "uniq2") + "\nuniq2-extra",
    );
    expect(v.severity).toBe("warn");
    expect(v.jaccard).toBeGreaterThanOrEqual(0.97);
  });

  test("连续三轮几乎不变 → loop（YANZHITI07 rounds 2-15 空转形态）", () => {
    insertVersion("sk-d", lines(100, "base"));
    insertVersion("sk-d", lines(100, "base") + "\nbase-extra-1");
    const v = SV.detectAdoptionLoop("sk-d", lines(100, "base") + "\nbase-extra-1\nbase-extra-2");
    expect(v.severity).toBe("loop");
    expect(v.jaccard).toBeGreaterThanOrEqual(0.97);
  });

  test("单次小改进不误伤：大文件改 1 行但上两版差异大 → warn 不到 loop", () => {
    insertVersion("sk-e", lines(100, "v1"));
    insertVersion("sk-e", lines(100, "v2"));
    const v = SV.detectAdoptionLoop("sk-e", lines(100, "v2") + "\nv2-extra");
    // jCurrent ≈ 0.99 ≥ 0.97（新 vs V2），jPrev（V2 vs V1）≈ 0（全换）→ warn
    expect(v.severity).toBe("warn");
  });

  test("lookback 窗口外的不参与判定", () => {
    // 5 条历史，前 3 条与新内容几乎相同但已滑出 lookback=4 窗口之外的历史不影响；
    // 窗口内最近两条差异大 → none
    insertVersion("sk-f", lines(100, "far1"));
    insertVersion("sk-f", lines(100, "far2"));
    insertVersion("sk-f", lines(100, "far3"));
    insertVersion("sk-f", lines(100, "near-a"));
    const v = SV.detectAdoptionLoop("sk-f", lines(100, "near-b"), 2);
    expect(v.severity).toBe("none");
  });

  test("快照为 null 的版本跳过", () => {
    insertVersion("sk-g", null);
    insertVersion("sk-g", null);
    const v = SV.detectAdoptionLoop("sk-g", lines(50, "x"));
    expect(v.severity).toBe("none");
  });
});

describe("lineJaccard 语义（经 detectAdoptionLoop 间接验证）", () => {
  test("逐字相同 → 必然达到 loop/warn 阈值", () => {
    insertVersion("sk-h", lines(30, "same"));
    insertVersion("sk-h", lines(30, "same"));
    const v = SV.detectAdoptionLoop("sk-h", lines(30, "same"));
    expect(v.severity).toBe("loop");
    expect(v.jaccard).toBe(1);
  });
});
