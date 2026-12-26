/**
 * RSI 存储层：JSONL 账本 + 原子写入。
 * 数据只落在 rsiConfig().dataDir，零侵入仓库其它位置（沙箱源码除外）。
 */
import {
  appendFileSync,
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { dirname, resolve } from "node:path";
import { rsiConfig } from "./config";

function ensureParent(file: string): void {
  try {
    mkdirSync(dirname(file), { recursive: true });
  } catch {
    // no_raise
  }
}

export function dataPath(...parts: string[]): string {
  return resolve(rsiConfig().dataDir, ...parts);
}

/** JSONL 追加型账本：读失败返回空数组，写失败静默（no_raise）。 */
export class JsonlStore<T extends Record<string, unknown>> {
  readonly file: string;

  constructor(name: string, fileOverride?: string) {
    this.file = fileOverride ?? dataPath(name);
  }

  append(value: T): boolean {
    try {
      ensureParent(this.file);
      appendFileSync(this.file, `${JSON.stringify(value)}\n`, "utf8");
      return true;
    } catch {
      return false;
    }
  }

  all(): T[] {
    try {
      if (!existsSync(this.file)) return [];
      const rows: T[] = [];
      for (const line of readFileSync(this.file, "utf8").split(/\r?\n/)) {
        const text = line.trim();
        if (!text) continue;
        try {
          const parsed: unknown = JSON.parse(text);
          if (typeof parsed === "object" && parsed !== null && !Array.isArray(parsed)) {
            rows.push(parsed as T);
          }
        } catch {
          // 跳过损坏行
        }
      }
      return rows;
    } catch {
      return [];
    }
  }

  tail(n: number): T[] {
    const rows = this.all();
    return rows.slice(Math.max(0, rows.length - Math.max(0, n)));
  }

  clear(): void {
    try {
      if (existsSync(this.file)) unlinkSync(this.file);
    } catch {
      // no_raise
    }
  }
}

/** 原子写入：先写临时文件再 rename，避免截断半截文件被后续验证读到。 */
export function writeAtomic(target: string, content: string): boolean {
  const tmp = `${target}.rsi-tmp-${process.pid}-${Date.now()}`;
  try {
    ensureParent(target);
    writeFileSync(tmp, content, "utf8");
    renameSync(tmp, target);
    return true;
  } catch {
    try {
      if (existsSync(tmp)) unlinkSync(tmp);
    } catch {
      // no_raise
    }
    return false;
  }
}

export function readText(file: string): string | undefined {
  try {
    return readFileSync(file, "utf8");
  } catch {
    return undefined;
  }
}

export function exists(file: string): boolean {
  try {
    return existsSync(file);
  } catch {
    return false;
  }
}

/** 简单 KEY→JSON 状态存储（用于配置/断点）。 */
export function saveJson(name: string, value: unknown): boolean {
  try {
    ensureParent(dataPath(name));
    writeFileSync(dataPath(name), JSON.stringify(value, null, 2), "utf8");
    return true;
  } catch {
    return false;
  }
}

export function loadJson<T>(name: string): T | undefined {
  const text = readText(dataPath(name));
  if (!text) return undefined;
  try {
    return JSON.parse(text) as T;
  } catch {
    return undefined;
  }
}
