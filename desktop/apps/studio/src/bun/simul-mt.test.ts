import { describe, it, expect } from "bun:test";
import { isInterleaveModel, streamEchoFlush, streamEchoStep, stripInterleaveEcho } from "./simul-mt";

describe("isInterleaveModel", () => {
  it("识别 SimulMT + Interleave 模型", () => {
    expect(isInterleaveModel("Hy-SimulMT-30B-A3B-Interleave-Q4_K_M-text-only.gguf")).toBe(true);
    expect(isInterleaveModel("C:/models/Hy-SimulMT-30B-A3B-Interleave-Q4_K_M.gguf")).toBe(true);
  });

  it("拒绝非 interleave 模型", () => {
    expect(isInterleaveModel("hy-mt2-7b")).toBe(false);
    expect(isInterleaveModel("Hy-SimulMT-30B-A3B-Q4_K_M.gguf")).toBe(false);
    expect(isInterleaveModel("qwen2.5-7b-instruct")).toBe(false);
  });

  it("处理边界情况", () => {
    expect(isInterleaveModel("")).toBe(false);
    expect(isInterleaveModel("interleave-only")).toBe(false);
    expect(isInterleaveModel("simulmt-only")).toBe(false);
  });

  it("大小写不敏感", () => {
    expect(isInterleaveModel("hy-simulmt-30b-interleave")).toBe(true);
    expect(isInterleaveModel("HY-SIMULMT-30B-INTERLEAVE")).toBe(true);
  });
});

describe("stripInterleaveEcho", () => {
  it("原文+译文 → 提取译文", () => {
    const src = "Hello world.";
    const out = "Hello world.你好世界。";
    expect(stripInterleaveEcho(out, src)).toBe("你好世界。");
  });

  it("纯译文（无 echo）→ 返回全文", () => {
    const src = "Hello world.";
    const out = "你好世界。";
    expect(stripInterleaveEcho(out, src)).toBe("你好世界。");
  });

  it("空输出 → 空字符串", () => {
    expect(stripInterleaveEcho("", "Hello")).toBe("");
  });

  it("空原文 → 返回输出", () => {
    expect(stripInterleaveEcho("你好", "")).toBe("你好");
  });

  it("输出等于原文 → 空字符串", () => {
    const src = "Hello world.";
    expect(stripInterleaveEcho(src, src)).toBe("");
  });

  it("中译英 echo 剥离", () => {
    const src = "今天天气很好。";
    const out = "今天天气很好。The weather is good today.";
    expect(stripInterleaveEcho(out, src)).toBe("The weather is good today.");
  });
});

describe("streamEchoStep — 流式 interleave 实时译文", () => {
  const source = "Hello world.";
  function feed(chunks: string[]): string {
    let out = "";
    let pending = "";
    let done = false;
    for (const c of chunks) {
      const step = streamEchoStep(pending, c, source, done);
      pending = step.pending;
      done = step.echoDone;
      out += step.delta;
    }
    return out + streamEchoFlush(pending, source);
  }

  it("短译文（远短于原文）也能实时推送", () => {
    expect(feed(["Hello world.", "好"])).toBe("好");
  });

  it("逐字符 echo + 译文仍被正确剥离", () => {
    expect(feed("Hello world.你好".split(""))).toBe("你好");
  });

  it("模型不 echo 直接输出译文：首块即推送", () => {
    expect(feed(["你好", "世界"])).toBe("你好世界");
  });

  it("只 echo 完原文没有译文：不推送", () => {
    expect(feed([source])).toBe("");
  });

  it("非 interleave（echoDone=true）：正文原样推送", () => {
    expect(streamEchoStep("", "译文", source, true).delta).toBe("译文");
  });
});
