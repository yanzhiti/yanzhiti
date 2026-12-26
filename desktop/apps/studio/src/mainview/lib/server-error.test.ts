import { describe, expect, test } from "bun:test";

import { serverErrorHint } from "./server-error";
import { translate } from "../../shared/i18n";

const t = (key: string, params?: Record<string, string>) => translate("zh", key, params);

describe("serverErrorHint", () => {
  test("防卡死预检的错误串映射到通俗提示（主进程错误以 memory guard: 开头）", () => {
    const hint = serverErrorHint(
      t,
      "memory guard: model needs about 64.0 GiB of memory but only 16.0 GiB is available (limit is 85% of free memory)",
    );
    expect(hint).toBe(translate("zh", "server.error.hint.memoryGuard"));
    expect(hint).toContain("空余内存");
  });

  test("既有分类不受影响", () => {
    expect(serverErrorHint(t, "unknown model architecture: foo")).toContain("架构");
    expect(serverErrorHint(t, "Server failed to become ready within timed out window")).toContain(
      "超时",
    );
    expect(serverErrorHint(t, "No model configured")).toContain("模型");
  });

  test("未分类错误返回 null（前端只显示原始错误）", () => {
    expect(serverErrorHint(t, "something else went wrong")).toBeNull();
    expect(serverErrorHint(t, null)).toBeNull();
    expect(serverErrorHint(t, undefined)).toBeNull();
  });
});
