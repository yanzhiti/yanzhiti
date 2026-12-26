import { expect, test } from "bun:test";

import { getCapabilityOverview } from "./capability-overview";

/**
 * 能力总览聚合的契约：恰好五项能力、tier 三态合法、口径铁律（说 ≠ none，
 * 因为 Edge 兜底让 TTS 永远可用——与 synthesizeCallSpeech 同口径）。
 * 状态函数只读（引擎探测 / 设置读取），隔离数据目录下可直接跑真实现。
 */
test("getCapabilityOverview：五项能力 + 三态合法", async () => {
  const items = await getCapabilityOverview();
  expect(items.map((i) => i.id)).toEqual(["listen", "speak", "see", "draw", "move"]);
  for (const item of items) {
    expect(["local", "cloud", "none"]).toContain(item.tier);
  }
}, 30_000);

test("说（speak）永远不是 none —— Edge 免密钥兜底（与通话合成回退链同口径）", async () => {
  const items = await getCapabilityOverview();
  const speak = items.find((i) => i.id === "speak");
  expect(speak).toBeDefined();
  expect(speak!.tier).not.toBe("none");
}, 30_000);
