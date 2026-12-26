import { describe, expect, it } from "bun:test";
import {
  safeOutputBudget,
  stripThinkContent,
  createThinkStreamFilter,
  DEFAULT_OUTPUT_SAFETY_RESERVE,
} from "./model-output";

describe("safeOutputBudget", () => {
  it("输入短时：期望值被 floor 托底，且不被 room 截断", () => {
    const b = safeOutputBudget({ contextWindow: 32768, inputTokens: 100, desired: 200 });
    // desired 200 < floor 256 → 托底到 256；room 远大于它。
    expect(b.maxTokens).toBe(256);
    expect(b.room).toBe(32768 - 100 - DEFAULT_OUTPUT_SAFETY_RESERVE);
    expect(b.enough).toBe(true);
  });

  it("输入短 + 期望大：按期望值给", () => {
    const b = safeOutputBudget({ contextWindow: 32768, inputTokens: 100, desired: 4096 });
    expect(b.maxTokens).toBe(4096);
    expect(b.enough).toBe(true);
  });

  it("【核心回归】输入接近窗口：剩余空间封顶，下限绝不顶穿窗口", () => {
    // 旧实现 min(desired, max(512, 32768 - 32600)) = min(desired, 512) = 512
    // → 32600 + 512 > 32768 → 400。新实现必须 <= room=104。
    const b = safeOutputBudget({
      contextWindow: 32768,
      inputTokens: 32600,
      desired: 4096,
      floor: 512,
    });
    expect(b.room).toBe(32768 - 32600 - DEFAULT_OUTPUT_SAFETY_RESERVE); // 104
    expect(b.maxTokens).toBe(b.room); // 104，不是 512
    expect(b.enough).toBe(false); // 少于 floor，调用方应报错/切块
    // 硬不变量
    expect(32600 + b.maxTokens).toBeLessThanOrEqual(32768);
  });

  it("输入完全占满窗口：maxTokens=0、enough=false", () => {
    const b = safeOutputBudget({ contextWindow: 8192, inputTokens: 8192, desired: 1024 });
    expect(b.maxTokens).toBe(0);
    expect(b.room).toBe(0);
    expect(b.enough).toBe(false);
  });

  it("自定义安全余量与 floor", () => {
    const b = safeOutputBudget({
      contextWindow: 1000,
      inputTokens: 900,
      desired: 100,
      floor: 32,
      safetyReserve: 10,
    });
    expect(b.room).toBe(90);
    expect(b.maxTokens).toBe(90);
    expect(b.enough).toBe(true);
  });

  it("非法/缺省窗口回落到 32768", () => {
    expect(safeOutputBudget({ contextWindow: 0, inputTokens: 0, desired: 100 }).room).toBe(
      32768 - DEFAULT_OUTPUT_SAFETY_RESERVE,
    );
    expect(safeOutputBudget({ contextWindow: NaN, inputTokens: 0, desired: 100 }).room).toBe(
      32768 - DEFAULT_OUTPUT_SAFETY_RESERVE,
    );
  });
});

describe("stripThinkContent", () => {
  it("完整思考块 + 正文", () => {
    expect(stripThinkContent("<think>让我想想…</think>你好世界")).toBe("你好世界");
  });

  it("未闭合思考（思考吃满预算）→ 空串", () => {
    expect(stripThinkContent("<think>思考了很久但没有输出正文")).toBe("");
  });

  it("闭合标签残留（开标签在 prompt 里）", () => {
    expect(stripThinkContent("</think>译文内容")).toBe("译文内容");
  });

  it("全角标签变体", () => {
    expect(stripThinkContent("＜think＞草稿＜/think＞正文")).toBe("正文");
    expect(stripThinkContent("＜/think＞正文")).toBe("正文");
  });

  it("无思考标签的普通输出原样保留", () => {
    expect(stripThinkContent("  干净的译文  ")).toBe("干净的译文");
  });

  it("多段思考块全部剥掉", () => {
    expect(stripThinkContent("<think>A</think>正文一<think>B</think>正文二")).toBe("正文一正文二");
  });

  it("空串", () => {
    expect(stripThinkContent("")).toBe("");
  });
});

describe("createThinkStreamFilter", () => {
  function feed(chunks: string[]): string {
    let out = "";
    const f = createThinkStreamFilter((t) => (out += t));
    for (const c of chunks) f.push(c);
    f.flush();
    return out;
  }

  it("无思考标签：全部透传", () => {
    expect(feed(["你好", "世界", "。"])).toBe("你好世界。");
  });

  it("思考块被完整剥离", () => {
    expect(feed(["<think>想想</think>", "译文"])).toBe("译文");
  });

  it("思考块跨 chunk（逐字符切断）仍被剥离", () => {
    const chunks = "<think>想想看这道翻译</think>最终译文".split("");
    expect(feed(chunks)).toBe("最终译文");
  });

  it("思考区在 chunk 中间开始，前半正文保留", () => {
    expect(feed(["前缀<think>草稿</think>后缀"])).toBe("前缀后缀");
  });

  it("未闭合思考（吃满预算）→ 正文一个字都不泄漏", () => {
    expect(feed(["<think>", "思考了", "很久"])).toBe("");
  });

  it("全角标签变体", () => {
    expect(feed(["＜think＞草稿＜/think＞", "译文"])).toBe("译文");
  });

  it("多段思考块", () => {
    expect(feed(["甲<think>A</think>乙<think>B</think>丙"])).toBe("甲乙丙");
  });

  it("流首只有闭标签（Jinja 模板变体）：推送前吞掉", () => {
    expect(feed(["</think>译文"])).toBe("译文");
  });

  it("流首闭标签逐字符切断仍被吞掉", () => {
    expect(feed("</think>最终译文".split(""))).toBe("最终译文");
  });

  it("全角闭标签 + 前导空白变体", () => {
    expect(feed("  ＜/think＞译文".split(""))).toBe("译文");
  });

  it("正文已开始后出现的闭标签属于正文，不当标签吞", () => {
    expect(feed(["正文</think>尾巴"])).toBe("正文</think>尾巴");
  });
});
