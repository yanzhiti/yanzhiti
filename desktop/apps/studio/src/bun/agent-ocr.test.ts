import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, beforeEach, describe, expect, test } from "bun:test";

import { rmTree } from "./test-support/rm-tree";
import { mockModulePartial } from "./test-mocks";

/**
 * OCR 工具壳的契约：
 *   - ocr_image 走 PP-OCR，返回带行框坐标的稳定 JSON；
 *   - layout=false 时只回文本（不塞坐标）；
 *   - OCR_ENGINE 不是 paddleocr 时临时切换、调用后恢复；
 *   - ocr_document 走 VLM，auto 时有远程 provider 用 remote，否则 local；
 *   - 引擎缺失时给出明确的下一步（安装引擎 / 改用 ocr_document）。
 *
 * 不跑真引擎：./ppocr 与 ./ocr 都用替身，只验证工具的归一化与路由。
 */

const SETTINGS: Record<string, string> = {};
let ppocrResult: any = null;
let ppocrError: Error | null = null;
let vlmResult: any = null;
const vlmCalls: { imageRef: string; source?: string }[] = [];
let engineDuringPpocr = "";

await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key: string) => SETTINGS[key] ?? "",
  updateSettings: (patch: Record<string, string>) => {
    Object.assign(SETTINGS, patch);
  },
});

await mockModulePartial<typeof import("./ppocr")>("./ppocr", {
  runPpOcr: (async () => {
    engineDuringPpocr = SETTINGS.OCR_ENGINE ?? "";
    if (ppocrError) throw ppocrError;
    return ppocrResult;
  }) as any,
});

await mockModulePartial<typeof import("./ocr")>("./ocr", {
  stageOcrImage: (async (paths: string[]) =>
    paths.map((p, i) => ({ ref: `ocr/in/staged-${i}.png`, url: "views://x" }))) as any,
  runOcrVlm: (async (input: { imageRef: string; source?: string }) => {
    vlmCalls.push({ imageRef: input.imageRef, source: input.source });
    return vlmResult;
  }) as any,
  getOcrProviderConfig: (() => ({
    providerId: SETTINGS.OCR_PROVIDER_ID ?? "",
    base: SETTINGS.OCR_PROVIDER_ID ? "https://example.test/v1" : "",
    apiKey: "",
    model: SETTINGS.OCR_PROVIDER_MODEL ?? "",
  })) as any,
});

const { buildOcrTools } = await import("./agent-ocr");
import type { ToolContext } from "./agent-tools";

const ws = mkdtempSync(join(tmpdir(), "yz-agent-ocr-"));
writeFileSync(join(ws, "shot.png"), "fake-image");
writeFileSync(join(ws, "doc.pdf"), "fake-pdf");
const ctx = { workspace: ws, allowShell: false } as ToolContext;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => ("text" in c ? c.text : "")).join("\n");
}

function tool(name: string) {
  const found = buildOcrTools(ctx).find((t) => t.name === name);
  if (!found) throw new Error(`missing tool ${name}`);
  return found;
}

beforeEach(() => {
  for (const key of Object.keys(SETTINGS)) delete SETTINGS[key];
  ppocrError = null;
  ppocrResult = {
    text: "第一行\n第二行",
    engine: "paddleocr",
    modelLabel: "PP-OCRv6 mobile",
    modelCode: "mobile",
    lines: [
      { left: 10, top: 20, right: 110, bottom: 60, conf: 0.97, text: "第一行", words: [] },
      { left: 10, top: 70, right: 210, bottom: 110, conf: 0.9, text: "第二行", words: [] },
    ],
  };
  vlmCalls.length = 0;
  vlmResult = {
    markdown: "# 标题\n正文",
    raw: "<h1>标题</h1>",
    engine: "vlm",
    modelLabel: "glm-test",
    pages: [
      { text: "# 标题\n正文", raw: "<h1>标题</h1>", images: [] },
      { text: "第二页", raw: "第二页", images: [] },
    ],
  };
});

afterAll(async () => {
  await rmTree(ws);
});

describe("OCR 工具壳", () => {
  test("注册 ocr_image 与 ocr_document", () => {
    expect(
      buildOcrTools(ctx)
        .map((t) => t.name)
        .sort(),
    ).toEqual(["ocr_document", "ocr_image"]);
  });

  test("ocr_image 返回带行框坐标的 JSON", async () => {
    const res = await tool("ocr_image").execute("t", { image: "shot.png" }, undefined);
    const payload = JSON.parse(textOf(res));
    expect(payload.ok).toBe(true);
    expect(payload.engine).toBe("paddleocr");
    expect(payload.lineCount).toBe(2);
    expect(payload.text).toContain("第一行");
    expect(payload.lines[0]).toEqual({
      text: "第一行",
      conf: 0.97,
      box: { x: 10, y: 20, width: 100, height: 40 },
    });
    expect(payload.lines[1].box).toEqual({ x: 10, y: 70, width: 200, height: 40 });
  });

  test("layout=false 只回文本，不带坐标", async () => {
    const res = await tool("ocr_image").execute(
      "t",
      { image: "shot.png", layout: false },
      undefined,
    );
    const payload = JSON.parse(textOf(res));
    expect(payload.text).toContain("第二行");
    expect(payload.lines).toBeUndefined();
  });

  test("OCR_ENGINE 不是 paddleocr 时临时切换并恢复", async () => {
    SETTINGS.OCR_ENGINE = "tesseract";
    await tool("ocr_image").execute("t", { image: "shot.png" }, undefined);
    expect(engineDuringPpocr).toBe("paddleocr");
    expect(SETTINGS.OCR_ENGINE).toBe("tesseract");
  });

  test("引擎缺失时给出下一步（安装引擎 / 改用 ocr_document）", async () => {
    ppocrError = new Error("PaddleOCR 引擎未安装，请先点击「下载引擎」");
    const res = await tool("ocr_image").execute("t", { image: "shot.png" }, undefined);
    const text = textOf(res);
    expect(text).toContain("ocr_document");
    expect(text).toContain("引擎");
    expect((res as { details?: { error?: string } }).details?.error).toBeTruthy();
  });

  test("ocr_document：有远程 provider 时 auto 走 remote，并返回分页 JSON", async () => {
    SETTINGS.OCR_PROVIDER_ID = "custom-1";
    SETTINGS.OCR_PROVIDER_MODEL = "glm-test";
    const res = await tool("ocr_document").execute("t", { file: "doc.pdf" }, undefined);
    const payload = JSON.parse(textOf(res));
    expect(payload.ok).toBe(true);
    expect(payload.engine).toBe("vlm");
    expect(payload.pageCount).toBe(2);
    expect(payload.modelLabel).toBe("glm-test");
    expect(payload.markdown).toContain("标题");
    expect(payload.pages[1]).toMatchObject({ page: 2, text: "第二页" });
    expect(vlmCalls).toHaveLength(1);
    expect(vlmCalls[0]!.source).toBe("remote");
  });

  test("ocr_document：未配远程 provider 时 auto 走 local；显式 local 同样", async () => {
    await tool("ocr_document").execute("t", { file: "doc.pdf" }, undefined);
    expect(vlmCalls[0]!.source).toBe("local");
    await tool("ocr_document").execute("t", { file: "doc.pdf", mode: "local" }, undefined);
    expect(vlmCalls[1]!.source).toBe("local");
  });

  test("ocr_document 显式 remote 但未配置 provider 时返回可行动的报错", async () => {
    vlmResult = null;
    const res = await tool("ocr_document").execute(
      "t",
      { file: "doc.pdf", mode: "remote" },
      undefined,
    );
    const text = textOf(res);
    expect(text).toContain("远程");
    expect(text.length).toBeGreaterThan(5);
  });

  test("文件不存在时给出明确错误", async () => {
    const res = await tool("ocr_image").execute("t", { image: "nope.png" }, undefined);
    expect(textOf(res)).toContain("不存在");
  });
});
