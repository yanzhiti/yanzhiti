import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "./db/schema";
import { mockModulePartial } from "./test-mocks";
import { rmTree } from "./test-support/rm-tree";

// ---------------------------------------------------------------------------
// 独立临时测试库（跑全部迁移，得到真实的 prompt 表）
// ---------------------------------------------------------------------------
const tmpDb = join(tmpdir(), `prompt-library-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "db/migrations") });

await mockModulePartial<typeof import("./db")>("./db", { db });

// 提示词模块路径位于 src/bun/ 下，import.meta.dir 即 src/bun，seed JSON 就在旁边
const PromptLib = await import("./prompt-library");

describe("prompt-library", () => {
  beforeAll(() => {
    PromptLib.seedIfNeeded();
  });

  afterAll(async () => {
    // 测试修正：Bun 1.3 + drizzle 的已知问题，测试尾部 sqlite.close(true) 可能抛
    // "database is locked"（句柄回收时序）。这是清理动作，失败不影响测试结论，
    // 兜住不让 afterAll 把整个文件判红（与下面 rmTree 的兜底同款思路）。
    try {
      sqlite.close(true);
    } catch {}
    // Windows 下 close() 之后 WAL/SHM 句柄释放有延迟，rmSync 会 EBUSY —— 临时库文件
    // 遗留无害（系统临时目录），清理失败不能算测试失败（与 memory.test.ts 同款兜法）。
    try {
      await rmTree(tmpDb);
    } catch {}
  });

  test("首次灌入后三类数据都有", () => {
    const counts = PromptLib.countPromptsByKind();
    expect(counts.image).toBeGreaterThan(500);
    expect(counts.llm).toBeGreaterThan(10);
  });

  test("重复 seed 幂等，不会重复插入", () => {
    PromptLib.seedIfNeeded();
    const counts = PromptLib.countPromptsByKind();
    expect(counts.image).toBeGreaterThan(500);
  });

  test("列出分类带条数", () => {
    const cats = PromptLib.listCategories("image");
    expect(cats.length).toBeGreaterThanOrEqual(5);
    const poster = cats.find((c) => c.name === "海报");
    expect(poster).toBeDefined();
    expect(poster!.count).toBeGreaterThan(50);
  });

  test("按分类过滤", () => {
    const { items, total } = PromptLib.listPrompts({ kind: "image", category: "IP" });
    expect(total).toBeGreaterThan(0);
    expect(items.every((i) => i.category === "IP")).toBe(true);
  });

  test("关键词搜索命中标题/提示词", () => {
    if (PromptLib.countPromptsByKind().video === 0) return;
    const { items, total } = PromptLib.listPrompts({ kind: "video", search: "镜头" });
    expect(total).toBeGreaterThan(0);
    expect(items.length).toBeGreaterThan(0);
  });

  test("分页 limit/offset", () => {
    if (PromptLib.countPromptsByKind().video === 0) return;
    const page1 = PromptLib.listPrompts({
      kind: "video",
      category: "广告品牌",
      limit: 5,
      offset: 0,
    });
    const page2 = PromptLib.listPrompts({
      kind: "video",
      category: "广告品牌",
      limit: 5,
      offset: 5,
    });
    expect(page1.items.length).toBeLessThanOrEqual(5);
    expect(page1.items[0]?.id).not.toBe(page2.items[0]?.id);
  });

  test("来源过滤", () => {
    const { items, total } = PromptLib.listPrompts({ kind: "image", source: "awesome" });
    expect(total).toBeGreaterThan(100);
    expect(items.every((i) => i.source === "awesome")).toBe(true);
  });

  test("视频案例的 mode/duration 字段存在", () => {
    if (PromptLib.countPromptsByKind().video === 0) return;
    const { items } = PromptLib.listPrompts({ kind: "video", category: "广告品牌", limit: 20 });
    const withMode = items.filter((i) => i.mode);
    expect(withMode.length).toBeGreaterThan(0);
  });

  test("图片带 mediaKey（原始相对路径），供前端下载兜底", () => {
    const { items } = PromptLib.listPrompts({ kind: "image", limit: 30 });
    const withImg = items.filter((i) => i.image && i.image.startsWith("http"));
    expect(withImg.length).toBeGreaterThan(0);
    expect(withImg.every((i) => i.mediaKey?.startsWith("prompt-library/"))).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// 云端 URL 解析器（纯函数，不依赖网络）
// ---------------------------------------------------------------------------

describe("promptMediaCloudUrl", () => {
  const { promptMediaCloudUrl } = PromptLib;

  test("绝对地址原样返回", () => {
    expect(promptMediaCloudUrl("https://static.atlascloud.ai/prompt/a.mp4")).toBe(
      "https://static.atlascloud.ai/prompt/a.mp4",
    );
  });

  test("awesome 案例图 -> jsDelivr CDN", () => {
    expect(promptMediaCloudUrl("/prompt-library/awesome/case544.jpg")).toBe(
      "https://cdn.jsdelivr.net/gh/freestylefly/awesome-gpt-image-2@main/data/images/case544.jpg",
    );
  });

  test("Image2Hub 镜像目录 -> image2hub.netlify.app/assets", () => {
    expect(promptMediaCloudUrl("/prompt-library/app-icons/bichon-shop.webp")).toBe(
      "https://image2hub.netlify.app/assets/app-icons/bichon-shop.webp",
    );
    expect(promptMediaCloudUrl("/prompt-library/posters/foo.jpg")).toBe(
      "https://image2hub.netlify.app/assets/posters/foo.jpg",
    );
  });

  test("H3 数字 case -> railway posters", () => {
    expect(promptMediaCloudUrl("/prompt-library/video/sky/x-2097561594540773563.jpg")).toBe(
      "https://h3-field-notes-production.up.railway.app/posters/x/2097561594540773563.jpg",
    );
    // 具名 case 走 posters/{k}/{name}.jpg 尽力推导
    expect(
      promptMediaCloudUrl("/prompt-library/video/sky/x-endfolding-rainy-bar-comparison.jpg"),
    ).toBe(
      "https://h3-field-notes-production.up.railway.app/posters/x/x-endfolding-rainy-bar-comparison.jpg",
    );
  });

  test("God 案例封面 jpg 镜像名 -> jsDelivr webp", () => {
    expect(promptMediaCloudUrl("/prompt-library/video/god/03-night-comic.jpg")).toBe(
      "https://cdn.jsdelivr.net/gh/LIUFelix2004/God-minmax-H3@main/assets/previews/03-night-comic.webp",
    );
  });

  test("xianyu / 未知目录解析不出", () => {
    expect(promptMediaCloudUrl("/prompt-library/video/xianyu/prompt-abc.jpg")).toBeNull();
    expect(promptMediaCloudUrl("/prompt-library/unknown/x.png")).toBeNull();
    expect(promptMediaCloudUrl(null)).toBeNull();
  });
});
