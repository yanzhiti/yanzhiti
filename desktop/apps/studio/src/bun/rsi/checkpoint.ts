/**
 * 检查点：落地前快照目标文件，验证门失败后原子回滚。
 * 快照只存引擎数据目录，不碰 git 工作区（用户已有的未提交改动保持原样）。
 */
import { existsSync, mkdirSync, readFileSync, unlinkSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { rsiConfig } from "./config";
import { dataPath, loadJson, readText, saveJson, writeAtomic } from "./store";
import { nowIso } from "./util";

export interface SnapshotFile {
  rel: string;
  existed: boolean;
}

export interface Snapshot {
  round: number;
  createdAt: string;
  files: SnapshotFile[];
}

function backupPath(round: number, rel: string): string {
  return dataPath("snapshots", String(round), `${rel.split("/").join("__")}.rsi-bak`);
}

/** 创建一次快照；读不到文件视为"原本不存在"，回滚时删除。 */
export class Checkpoint {
  create(round: number, rels: string[]): Snapshot | undefined {
    const cfg = rsiConfig();
    const files: SnapshotFile[] = [];
    for (const rel of rels) {
      const abs = resolve(cfg.repoRoot, rel);
      let content: string | undefined;
      try {
        content = readFileSync(abs, "utf8");
      } catch {
        content = undefined;
      }
      const existed = content !== undefined;
      if (existed && content !== undefined) {
        const target = backupPath(round, rel);
        try {
          mkdirSync(dirname(target), { recursive: true });
        } catch {
          return undefined;
        }
        if (!writeAtomic(target, content)) return undefined;
      }
      files.push({ rel, existed });
    }
    const snapshot: Snapshot = { round, createdAt: nowIso(), files };
    saveJson("checkpoint-latest.json", snapshot);
    return snapshot;
  }

  /** 回滚到给定快照（默认最近一次）。 */
  restore(snapshot?: Snapshot): boolean {
    const target = snapshot ?? this.latest();
    if (!target) return false;
    const cfg = rsiConfig();
    let allOk = true;
    for (const file of target.files) {
      const abs = resolve(cfg.repoRoot, file.rel);
      if (!file.existed) {
        try {
          if (existsSync(abs)) unlinkSync(abs);
        } catch {
          allOk = false;
        }
        continue;
      }
      const content = readText(backupPath(target.round, file.rel));
      if (content === undefined) {
        allOk = false;
        continue;
      }
      if (!writeAtomic(abs, content)) allOk = false;
    }
    return allOk;
  }

  latest(): Snapshot | undefined {
    return loadJson<Snapshot>("checkpoint-latest.json");
  }
}
