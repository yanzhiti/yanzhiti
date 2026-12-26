import { describe, test, expect, afterAll } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import * as schema from "./schema";
import { join } from "node:path";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { rmTree } from "../test-support/rm-tree";

const tmpDir = mkdtempSync(join(tmpdir(), "b3-t1-org-share-"));
const dbPath = join(tmpDir, "test.db");
const sqlite = new Database(dbPath);
sqlite.exec("PRAGMA journal_mode = WAL;");
const db = drizzle({ client: sqlite, schema });

const migrationsFolder = join(import.meta.dir, "migrations");
migrate(db, { migrationsFolder });

afterAll(async () => {
  sqlite.close();
  try {
    await rmTree(tmpDir);
  } catch {
    // Windows: close() 后文件仍可能被锁，忽略 cleanup 失败
  }
});

describe("B3-T1+T3 组织共享字段迁移", () => {
  test("skills 表含 4 个组织共享字段", () => {
    const cols = sqlite.query("PRAGMA table_info(skills)").all() as { name: string }[];
    const names = cols.map((c) => c.name);
    expect(names).toContain("org_visibility");
    expect(names).toContain("submitted_by");
    expect(names).toContain("org_id");
    expect(names).toContain("org_skill_id");
  });

  test("memories 表含 6 个组织共享字段", () => {
    const cols = sqlite.query("PRAGMA table_info(memories)").all() as { name: string }[];
    const names = cols.map((c) => c.name);
    expect(names).toContain("shared_to_org");
    expect(names).toContain("org_scope");
    expect(names).toContain("org_id");
    expect(names).toContain("department_id");
    expect(names).toContain("project_id");
    expect(names).toContain("shared_by");
  });

  test("memories 3 个新索引存在", () => {
    const idxs = sqlite.query("PRAGMA index_list(memories)").all() as { name: string }[];
    const names = idxs.map((i) => i.name);
    expect(names).toContain("memories_shared_to_org_idx");
    expect(names).toContain("memories_org_scope_idx");
    expect(names).toContain("memories_org_id_idx");
  });

  test("skills 新字段可写入并读回", () => {
    sqlite.exec(
      "INSERT INTO skills (id, name, org_visibility, submitted_by, org_id, org_skill_id) " +
        "VALUES ('test-skill-1', '测试技能', 'public', 'user-a', 'org-1', 'org-skill-1');",
    );
    const row = sqlite
      .query(
        "SELECT org_visibility, submitted_by, org_id, org_skill_id FROM skills WHERE id = 'test-skill-1'",
      )
      .get() as {
      org_visibility: string;
      submitted_by: string;
      org_id: string;
      org_skill_id: string;
    };
    expect(row.org_visibility).toBe("public");
    expect(row.submitted_by).toBe("user-a");
    expect(row.org_id).toBe("org-1");
    expect(row.org_skill_id).toBe("org-skill-1");
    sqlite.exec("DELETE FROM skills WHERE id = 'test-skill-1';");
  });

  test("memories 新字段可写入并读回", () => {
    sqlite.exec(
      "INSERT INTO memories (content, shared_to_org, org_scope, org_id, department_id, project_id, shared_by) " +
        "VALUES ('测试记忆', 1, 'department', 'org-1', 'dept-1', 'proj-1', 'user-a');",
    );
    const row = sqlite
      .query(
        "SELECT shared_to_org, org_scope, org_id, department_id, project_id, shared_by FROM memories WHERE content = '测试记忆'",
      )
      .get() as {
      shared_to_org: number;
      org_scope: string;
      org_id: string;
      department_id: string;
      project_id: string;
      shared_by: string;
    };
    expect(row.shared_to_org).toBe(1);
    expect(row.org_scope).toBe("department");
    expect(row.org_id).toBe("org-1");
    expect(row.department_id).toBe("dept-1");
    expect(row.project_id).toBe("proj-1");
    expect(row.shared_by).toBe("user-a");
    sqlite.exec("DELETE FROM memories WHERE content = '测试记忆';");
  });

  test("skills 默认 org_visibility 为 private", () => {
    sqlite.exec("INSERT INTO skills (id, name) VALUES ('test-skill-default', '默认测试');");
    const row = sqlite
      .query("SELECT org_visibility FROM skills WHERE id = 'test-skill-default'")
      .get() as { org_visibility: string };
    expect(row.org_visibility).toBe("private");
    sqlite.exec("DELETE FROM skills WHERE id = 'test-skill-default';");
  });

  test("memories 默认 shared_to_org 为 0", () => {
    sqlite.exec("INSERT INTO memories (content) VALUES ('默认共享测试');");
    const row = sqlite
      .query("SELECT shared_to_org FROM memories WHERE content = '默认共享测试'")
      .get() as { shared_to_org: number };
    expect(row.shared_to_org).toBe(0);
    sqlite.exec("DELETE FROM memories WHERE content = '默认共享测试';");
  });
});
