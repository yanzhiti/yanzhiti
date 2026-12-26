import { describe, expect, test } from "bun:test";

import {
  STRONG_PARAM_THRESHOLD_B,
  inferParamTierFromLabel,
  parseParamBillion,
} from "./agent-model-tier";

describe("parseParamBillion（通用参数解析，不依赖模型名清单）", () => {
  test("单值参数：整数 / 小数 / 大小写 / 不同分隔", () => {
    expect(parseParamBillion("qwen2.5-7b-instruct")).toBe(7);
    expect(parseParamBillion("Qwen3-0.6B")).toBe(0.6);
    expect(parseParamBillion("lfm3-2b-vl-abliter8")).toBe(2);
    expect(parseParamBillion("llama-3.3-70B-Instruct")).toBe(70);
  });

  test("MoE 激活参数 a3b 不参与判定，总参数照常解析", () => {
    expect(parseParamBillion("qwen4-35b-a3b")).toBe(35);
    expect(parseParamBillion("Qwen3-235B-A22B")).toBe(235);
  });

  test("MoE 8x7b 按总参数计算", () => {
    expect(parseParamBillion("mixtral-8x7b-instruct")).toBe(56);
  });

  test("没有参数标记返回 null", () => {
    expect(parseParamBillion("glm-5.3-flash")).toBeNull();
    expect(parseParamBillion("some-custom-model")).toBeNull();
  });
});

describe("inferParamTierFromLabel（阈值判定，不含任何具体模型名）", () => {
  test(`大于 ${STRONG_PARAM_THRESHOLD_B}B 判强，否则判弱`, () => {
    expect(inferParamTierFromLabel("qwen2.5-32b")).toBe("strong");
    expect(inferParamTierFromLabel("qwen4-35b-a3b")).toBe("strong");
    expect(inferParamTierFromLabel("llama-3.3-70b")).toBe("strong");
    expect(inferParamTierFromLabel("Qwen3-235B-A22B")).toBe("strong");

    expect(inferParamTierFromLabel("lfm3-2b")).toBe("weak");
    expect(inferParamTierFromLabel("gemma-2-27b")).toBe("weak");
    expect(inferParamTierFromLabel("qwen2.5-7b")).toBe("weak");
    expect(inferParamTierFromLabel("Qwen3-0.6B")).toBe("weak");
  });

  test("解析不到参数量时返回 unknown（由调用方保守处理）", () => {
    expect(inferParamTierFromLabel("glm-5.3-flash")).toBe("unknown");
    expect(inferParamTierFromLabel("totally-custom")).toBe("unknown");
  });
});
