/**
 * 阶段 1：安全装置与模型名解耦 + a3b/3b 误匹配修复。
 * - detectModelTier 的 `a3b` 不再被 weak 的 `3b` 误命中；
 * - doomLoopMode 在 auto/强模型下恒为 on，仅显式 off 才关。
 */
import { describe, expect, test } from "bun:test";
import { inferParamTierFromLabel } from "./agent-model-tier";
import { doomLoopMode } from "./agent-doom-loop";
import { updateSettings, getSetting } from "./db/settings";

describe("阶段1：a3b/3b 误匹配修复（纯函数）", () => {
  test("qwen4-35b-a3b → 不再被 a3b 的 3b 误判为 weak", () => {
    // 剥离 a3b 后剩 35b；35b 不在名单 → unknown（交给 detectModelTier 保守判 weak，\n    // 但关键是「不再因为 a3b 命中 3b」）。真正的判定证据是：不带 a3b 的同名结果一致。
    const withMoE = inferParamTierFromLabel("qwen4-35b-a3b-ud-iq2_xxs");
    const withoutMoE = inferParamTierFromLabel("qwen4-35b-ud-iq2_xxs");
    expect(withMoE).toBe(withoutMoE);
  });

  test("a3b 不再命中 weak 的 3b（对照纯 3b 仍 weak）", () => {
    expect(inferParamTierFromLabel("tiny-3b")).toBe("weak");
    // foo-a3b 剥离后无参数数字 → unknown，绝非 weak-by-3b
    expect(inferParamTierFromLabel("foo-a3b")).toBe("unknown");
  });

  test("含真实 7b/8b 仍判 weak；70b 仍 strong", () => {
    expect(inferParamTierFromLabel("qwen2.5-7b-instruct")).toBe("weak");
    expect(inferParamTierFromLabel("qwen2.5-72b-instruct")).toBe("strong");
  });
});

describe("阶段1：闸门开关与模型名解耦", () => {
  const backup = getSetting("AGENT_DOOM_LOOP_MODE");

  test("auto → 恒 on（不再因模型档位变 off）", () => {
    updateSettings({ AGENT_DOOM_LOOP_MODE: "auto" });
    expect(doomLoopMode()).toBe("on");
  });

  test("强模型档位下 auto 仍 on（闸门不被模型名关闭）", () => {
    updateSettings({ SERVER_MODE: "remote", VLLM_MODEL_NAME: "gpt-4o", CLOUD_PROVIDER: "" });
    updateSettings({ AGENT_DOOM_LOOP_MODE: "auto" });
    expect(doomLoopMode()).toBe("on");
    // 复原
    updateSettings({ SERVER_MODE: "local", VLLM_MODEL_NAME: "", CLOUD_PROVIDER: "" });
  });

  test("显式 off 仍关闭；shadow 保留", () => {
    updateSettings({ AGENT_DOOM_LOOP_MODE: "off" });
    expect(doomLoopMode()).toBe("off");
    updateSettings({ AGENT_DOOM_LOOP_MODE: "shadow" });
    expect(doomLoopMode()).toBe("shadow");
  });

  test("恢复原设置", () => {
    updateSettings({ AGENT_DOOM_LOOP_MODE: backup });
  });
});
