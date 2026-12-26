import { describe, it, expect } from "bun:test";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { BACKUP_SCOPES, DEVICE_DB_TABLES } from "../../shared/backup";

describe("drizzle migration journal ordering", () => {
  const journalPath = join(import.meta.dir, "migrations", "meta", "_journal.json");
  const journal = JSON.parse(readFileSync(journalPath, "utf8")) as {
    entries: { idx: number; when: number; tag: string }[];
  };

  it("journal idx is contiguous and starts at 0", () => {
    journal.entries.forEach((e, i) => {
      expect(e.idx).toBe(i);
    });
  });

  it("idx > 12 entries have strictly increasing `when` above legacy max (AGENTS.md hard rule)", () => {
    // 与 migrations-smoke.ts 同策略：idx <= 12 的早期条目（0006/0007）
    // `when` 历史遗留倒挂，但所有已发布版本已按数组顺序应用过它们；0006 是
    // ALTER TABLE ADD COLUMN，改 `when` 会让老库重复执行而报 duplicate column，
    // 故原值保持不动。真正致命的是「新迁移的 when 低于老库已记录的最大 when」——
    // drizzle (sqlite-core/dialect.cjs:679) 用 SELECT MAX(created_at) 判断跳过，
    // 新迁移 when 倒挂会被静默跳过，老用户升级缺表。idx >= 13 起强制递增。
    const LEGACY_MAX_IDX = 12;
    expect(journal.entries.length).toBeGreaterThan(LEGACY_MAX_IDX + 1);
    const legacyMaxWhen = Math.max(
      ...journal.entries.filter((e) => e.idx <= LEGACY_MAX_IDX).map((e) => e.when),
    );
    for (const e of journal.entries.filter((e) => e.idx > LEGACY_MAX_IDX)) {
      if (e.when <= legacyMaxWhen) {
        expect().fail(
          `迁移 ${e.tag} (idx=${e.idx}) when=${e.when} 未高于历史最大值 ${legacyMaxWhen}，` +
            `老库升级时 drizzle 会跳过它，导致缺表/缺列。`,
        );
      }
      const prev = journal.entries[e.idx - 1]!;
      if (e.when <= prev.when) {
        expect().fail(
          `迁移 ${e.tag} (idx=${e.idx}) when=${e.when} 未高于前一条 ${prev.tag} when=${prev.when}`,
        );
      }
    }
  });

  it("every migration SQL file is registered in the journal (and vice versa)", () => {
    const dir = join(import.meta.dir, "migrations");
    const sqlTags = new Set(
      readdirSync(dir)
        .filter((f) => f.endsWith(".sql"))
        .map((f) => f.replace(/\.sql$/, "")),
    );
    const journalTags = journal.entries.map((e) => e.tag);
    // 合并分支时 SQL 文件可以按文件名共存，但 _journal.json 冲突取了某一侧，
    // 未登记的迁移会被 drizzle 静默跳过 —— 老库升级直接缺表。这里双向 fail-closed。
    const unregistered = [...sqlTags].filter((t) => !journalTags.includes(t));
    const missingSql = journalTags.filter((t) => !sqlTags.has(t));
    expect(unregistered).toEqual([]);
    expect(missingSql).toEqual([]);
    expect(new Set(journalTags).size).toBe(journalTags.length);
  });

  it("设备级表单一事实源：备份 scope / 主库 DROP / 设备库建表三者一致", () => {
    const mainDir = join(import.meta.dir, "migrations");
    const deviceDir = join(import.meta.dir, "device-migrations");
    const sqlOf = (dir: string): string =>
      readdirSync(dir)
        .filter((f) => f.endsWith(".sql"))
        .map((f) => readFileSync(join(dir, f), "utf8"))
        .join("\n");
    const mainSql = sqlOf(mainDir);
    const deviceSql = sqlOf(deviceDir);
    const settings = BACKUP_SCOPES.find((s) => s.id === "settings")!;
    for (const table of DEVICE_DB_TABLES) {
      // 设备库迁移必须真的建出这张表
      expect(deviceSql).toContain(`CREATE TABLE \`${table}\``);
      // 主库必须已 DROP（否则布局又漂移回单库，而备份仍按三库分流）
      expect(new RegExp(`DROP TABLE IF EXISTS ${table}`, "i").test(mainSql)).toBe(true);
      // 备份 scope 必须声明它，漏声明 = 静默丢设备数据
      expect(settings.tables).toContain(table);
    }
  });
});
