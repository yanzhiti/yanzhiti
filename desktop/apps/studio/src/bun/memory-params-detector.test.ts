/**
 * 记忆衰减参数自适应单测。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { memories } from "./db/schema";
import {
  DEFAULT_ARCHIVE_BELOW_IMPORTANCE,
  DEFAULT_RECENCY_HALF_LIFE_DAYS,
  getMemoryParams,
  invalidateMemoryParamsCache,
} from "./memory-params-detector";

beforeEach(() => {
  db.delete(memories).run();
  invalidateMemoryParamsCache();
});

describe("getMemoryParams：默认参数", () => {
  test("空库时返回默认参数", () => {
    const p = getMemoryParams();
    expect(p.recencyHalfLifeDays).toBe(DEFAULT_RECENCY_HALF_LIFE_DAYS);
    expect(p.archiveBelowImportance).toBe(DEFAULT_ARCHIVE_BELOW_IMPORTANCE);
  });
});

describe("getMemoryParams：记忆多时更积极清理", () => {
  test(">200 条 → 半衰期≤25, 归档阈值≥0.60", () => {
    for (let i = 0; i < 250; i++) {
      db.insert(memories)
        .values({ content: `mem-${i}`, category: "fact", importance: 0.5, status: "active" })
        .run();
    }
    const p = getMemoryParams();
    expect(p.recencyHalfLifeDays).toBeLessThanOrEqual(25);
    expect(p.archiveBelowImportance).toBeGreaterThanOrEqual(0.6);
  });

  test(">500 条 → 半衰期≤20, 归档阈值≥0.65", () => {
    for (let i = 0; i < 550; i++) {
      db.insert(memories)
        .values({ content: `mem-${i}`, category: "fact", importance: 0.5, status: "active" })
        .run();
    }
    const p = getMemoryParams();
    expect(p.recencyHalfLifeDays).toBeLessThanOrEqual(20);
    expect(p.archiveBelowImportance).toBeGreaterThanOrEqual(0.65);
  });
});

describe("getMemoryParams：记忆少时尽量保留", () => {
  test("<20 条 → 半衰期≥45, 归档阈值≤0.45", () => {
    for (let i = 0; i < 10; i++) {
      db.insert(memories)
        .values({ content: `mem-${i}`, category: "fact", importance: 0.5, status: "active" })
        .run();
    }
    const p = getMemoryParams();
    expect(p.recencyHalfLifeDays).toBeGreaterThanOrEqual(45);
    expect(p.archiveBelowImportance).toBeLessThanOrEqual(0.45);
  });
});

describe("getMemoryParams：稳定记忆多时半衰期更长", () => {
  test("preference+skill >70% → 半衰期≥45", () => {
    for (let i = 0; i < 70; i++) {
      db.insert(memories)
        .values({ content: `pref-${i}`, category: "preference", importance: 0.7, status: "active" })
        .run();
    }
    for (let i = 0; i < 30; i++) {
      db.insert(memories)
        .values({ content: `fact-${i}`, category: "fact", importance: 0.5, status: "active" })
        .run();
    }
    const p = getMemoryParams();
    expect(p.recencyHalfLifeDays).toBeGreaterThanOrEqual(45);
  });
});

describe("getMemoryParams：易失记忆多时半衰期更短", () => {
  test("experience+other >50% → 半衰期≤20", () => {
    for (let i = 0; i < 60; i++) {
      db.insert(memories)
        .values({ content: `exp-${i}`, category: "experience", importance: 0.5, status: "active" })
        .run();
    }
    for (let i = 0; i < 40; i++) {
      db.insert(memories)
        .values({ content: `fact-${i}`, category: "fact", importance: 0.5, status: "active" })
        .run();
    }
    const p = getMemoryParams();
    expect(p.recencyHalfLifeDays).toBeLessThanOrEqual(20);
  });
});

describe("getMemoryParams：TTL 缓存", () => {
  test("连续调用返回缓存值（不重复查库）", () => {
    db.insert(memories)
      .values({ content: "test", category: "fact", importance: 0.5, status: "active" })
      .run();
    const p1 = getMemoryParams();
    // 插入更多记忆但不刷新缓存
    for (let i = 0; i < 300; i++) {
      db.insert(memories)
        .values({ content: `more-${i}`, category: "fact", importance: 0.5, status: "active" })
        .run();
    }
    const p2 = getMemoryParams();
    expect(p2).toEqual(p1); // 缓存命中，参数不变
  });

  test("刷新缓存后反映新数据", () => {
    db.insert(memories)
      .values({ content: "test", category: "fact", importance: 0.5, status: "active" })
      .run();
    const p1 = getMemoryParams();
    for (let i = 0; i < 300; i++) {
      db.insert(memories)
        .values({ content: `more-${i}`, category: "fact", importance: 0.5, status: "active" })
        .run();
    }
    invalidateMemoryParamsCache();
    const p2 = getMemoryParams();
    expect(p2.recencyHalfLifeDays).toBeLessThanOrEqual(25);
    expect(p1.recencyHalfLifeDays).toBeGreaterThan(p2.recencyHalfLifeDays);
  });
});
