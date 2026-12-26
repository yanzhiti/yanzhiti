import { describe, it, expect, mock, beforeEach } from "bun:test";
import { mockModulePartial } from "./test-mocks";

// 隔离 ocr-quality-gate 的两条重依赖：jev-engine（会拉 Python worker）、
// db/settings（读库）、app-log。只验证门禁的纯逻辑与 no_raise 契约。
const settingsStore: Record<string, string> = {};
const jevMock = {
  getJevActive: mock((): unknown => null),
  jevScore: mock(async () => ({ ok: true as const, scores: [1, 0], seconds: 0.01 })),
  startJevWorker: mock(async () => ({ ok: true as const })),
};

mock.module("./jev-engine", () => jevMock);
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (k: string) => settingsStore[k] ?? "",
} as any);
await mockModulePartial<typeof import("./app-log")>("./app-log", { logEvent: () => {} } as any);

const { scoreOcrQuality, ensureOcrGateWorker } = await import("./ocr-quality-gate");

beforeEach(() => {
  for (const k of Object.keys(settingsStore)) delete settingsStore[k];
  jevMock.getJevActive.mockImplementation(() => null);
  jevMock.jevScore.mockImplementation(async () => ({ ok: true, scores: [1, 0], seconds: 0.01 }));
  jevMock.startJevWorker.mockImplementation(async () => ({ ok: true }));
});

describe("ocr-quality-gate", () => {
  it("门禁关闭时返回未启用、未评估，不触达 jev", async () => {
    const r = await scoreOcrQuality("任意文本");
    expect(r.enabled).toBe(false);
    expect(r.evaluated).toBe(false);
    expect(r.accept).toBe(true);
    expect(jevMock.jevScore).not.toHaveBeenCalled();
  });

  it("开启且 worker 运行时：高分差 → 通过（置信度高）", async () => {
    settingsStore.OCR_QUALITY_GATE_ENABLED = "1";
    jevMock.getJevActive.mockImplementation(() => ({}));
    jevMock.jevScore.mockImplementation(async () => ({ ok: true, scores: [2, -1], seconds: 0.01 }));
    const r = await scoreOcrQuality("连贯的文档转录内容");
    expect(r.enabled).toBe(true);
    expect(r.evaluated).toBe(true);
    expect(r.accept).toBe(true);
    expect(r.needsReview).toBe(false);
    expect(r.confidence).toBeGreaterThan(0.9);
  });

  it("开启且 worker 运行时：低分差（OCR 文本不如低质量锚点）→ 建议复核", async () => {
    settingsStore.OCR_QUALITY_GATE_ENABLED = "1";
    jevMock.getJevActive.mockImplementation(() => ({}));
    jevMock.jevScore.mockImplementation(async () => ({ ok: true, scores: [-1, 2], seconds: 0.01 }));
    const r = await scoreOcrQuality("乱码重复内容");
    expect(r.evaluated).toBe(true);
    expect(r.accept).toBe(false);
    expect(r.needsReview).toBe(true);
    expect(r.confidence).toBeLessThan(0.5);
  });

  it("开启但 worker 未运行：返回未评估，不抛错（no_raise）", async () => {
    settingsStore.OCR_QUALITY_GATE_ENABLED = "1";
    jevMock.getJevActive.mockImplementation(() => null);
    const r = await scoreOcrQuality("文本");
    expect(r.enabled).toBe(true);
    expect(r.evaluated).toBe(false);
    expect(r.accept).toBe(true);
  });

  it("阈值可配：调高阈值使原本通过的结果转为复核", async () => {
    settingsStore.OCR_QUALITY_GATE_ENABLED = "1";
    settingsStore.OCR_QUALITY_GATE_THRESHOLD = "0.95";
    jevMock.getJevActive.mockImplementation(() => ({}));
    jevMock.jevScore.mockImplementation(async () => ({
      ok: true,
      scores: [0.4, 0.0],
      seconds: 0.01,
    }));
    const r = await scoreOcrQuality("中等质量转录");
    // 分差 0.4 → 置信度 ≈ 0.598 < 0.95 → 复核
    expect(r.accept).toBe(false);
    expect(r.needsReview).toBe(true);
  });

  it("ensureOcrGateWorker：未开启返回 false 且不启动 worker", async () => {
    const ok = await ensureOcrGateWorker();
    expect(ok).toBe(false);
    expect(jevMock.startJevWorker).not.toHaveBeenCalled();
  });

  it("ensureOcrGateWorker：开启且 worker 已运行直接返回 true", async () => {
    settingsStore.OCR_QUALITY_GATE_ENABLED = "1";
    jevMock.getJevActive.mockImplementation(() => ({}));
    const ok = await ensureOcrGateWorker();
    expect(ok).toBe(true);
    expect(jevMock.startJevWorker).not.toHaveBeenCalled();
  });
});
