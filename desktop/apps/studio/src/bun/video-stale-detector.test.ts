import { describe, expect, it } from "bun:test";
import { detectVideoStaleMs } from "./video-stale-detector";

describe("detectVideoStaleMs", () => {
  it("ComfyUI 默认场景返回 30min（匹配原默认值）", () => {
    const result = detectVideoStaleMs({
      backend: "comfyui",
      duration: 5,
      resolution: null,
      steps: 20,
      width: 832,
      height: 480,
    });
    expect(result).toBe(30 * 60_000);
  });

  it("云端默认场景返回 15min", () => {
    const result = detectVideoStaleMs({
      backend: "cloud",
      duration: 5,
      resolution: "480p",
      steps: null,
      width: null,
      height: null,
    });
    expect(result).toBe(15 * 60_000);
  });

  it("云端 1080p 增加超时", () => {
    const result = detectVideoStaleMs({
      backend: "cloud",
      duration: 5,
      resolution: "1080p",
      steps: null,
      width: null,
      height: null,
    });
    expect(result).toBe(20 * 60_000);
  });

  it("长视频增加超时", () => {
    const result = detectVideoStaleMs({
      backend: "cloud",
      duration: 15,
      resolution: "480p",
      steps: null,
      width: null,
      height: null,
    });
    // (15-5)/5 * 3min = 6min, + 15min = 21min
    expect(result).toBe(21 * 60_000);
  });

  it("ComfyUI 多步骤增加超时", () => {
    const result = detectVideoStaleMs({
      backend: "comfyui",
      duration: 5,
      resolution: null,
      steps: 40,
      width: 832,
      height: 480,
    });
    // (40-20)/10 * 5min = 10min, + 30min = 40min
    expect(result).toBe(40 * 60_000);
  });

  it("ComfyUI 高分辨率增加超时", () => {
    const result = detectVideoStaleMs({
      backend: "comfyui",
      duration: 5,
      resolution: null,
      steps: 20,
      width: 1280,
      height: 720,
    });
    // pixelFactor = 10min, + 30min = 40min
    expect(result).toBe(40 * 60_000);
  });

  it("ComfyUI 中等分辨率增加超时", () => {
    const result = detectVideoStaleMs({
      backend: "comfyui",
      duration: 5,
      resolution: null,
      steps: 20,
      width: 900,
      height: 600,
    });
    // 900*600=540000 > 800*600=480000, pixelFactor = 5min, + 30min = 35min
    expect(result).toBe(35 * 60_000);
  });

  it("所有因素叠加", () => {
    const result = detectVideoStaleMs({
      backend: "comfyui",
      duration: 15,
      resolution: "1080p",
      steps: 50,
      width: 1920,
      height: 1080,
    });
    // base: 30, duration: 6, resolution: 5, steps: 15, pixel: 10 = 66min → cap 60min
    expect(result).toBe(60 * 60_000);
  });

  it("封顶 60min", () => {
    const result = detectVideoStaleMs({
      backend: "comfyui",
      duration: 60,
      resolution: "1080p",
      steps: 100,
      width: 1920,
      height: 1080,
    });
    expect(result).toBe(60 * 60_000);
  });

  it("null 字段安全处理", () => {
    const result = detectVideoStaleMs({
      backend: null,
      duration: null,
      resolution: null,
      steps: null,
      width: null,
      height: null,
    });
    // null backend → not local → cloud base 15min, duration defaults to 5
    expect(result).toBe(15 * 60_000);
  });

  it("minimax 后端视为云端", () => {
    const result = detectVideoStaleMs({
      backend: "minimax",
      duration: 5,
      resolution: "768P",
      steps: null,
      width: null,
      height: null,
    });
    // cloud base 15min + resolution 2min = 17min
    expect(result).toBe(17 * 60_000);
  });
});
