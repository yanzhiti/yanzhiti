// api 聚合对象接线测试。
//
// 动机：`src/api/index.ts` 用对象展开把各模块聚合成默认导出 `api`。
// 一旦某个模块「写了但没挂上」，消费方（如 Embodiment 页的 api.embodiment.*、
// api.getApiUrl）在运行时会拿到 undefined 并抛错，而纯函数单测与类型检查
// （vitest 用 esbuild，不做名字解析）都发现不了。
// 本测试直接断言关键成员确实存在，防止再次出现「模块存在但没接线」。
import { describe, it, expect } from "vitest";
import api, { getApiUrl } from "./index";

describe("api 聚合对象接线", () => {
  it("暴露 getApiUrl / getApiToken（Embodiment 页 api.getApiUrl 依赖）", () => {
    expect(typeof api.getApiUrl).toBe("function");
    expect(typeof api.getApiToken).toBe("function");
    // 与命名导出指向同一实现
    expect(api.getApiUrl("/models")).toBe(getApiUrl("/models"));
  });

  it("挂载 embodiment 且方法齐全（Embodiment 页 api.embodiment.* 依赖）", () => {
    const embodiment = api.embodiment as unknown as Record<string, unknown>;
    expect(embodiment).toBeTruthy();
    const methods = [
      "getStatus",
      "getCognition",
      "startWatch",
      "stopWatch",
      "getMemories",
      "snap",
      "reflect",
      "surprise",
    ];
    for (const m of methods) {
      expect(typeof embodiment[m]).toBe("function");
    }
  });
});
