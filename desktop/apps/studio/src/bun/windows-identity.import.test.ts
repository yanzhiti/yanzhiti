import { describe, expect, test } from "bun:test";

/**
 * 回归测试：windows-identity.ts 曾在模块顶层无条件 dlopen("shell32.dll")，
 * macOS / Linux 上主进程一 import 它就 ERR_DLOPEN_FAILED 崩溃
 * （dev 启动日志：Uncaught exception in worker ... Failed to open library "shell32.dll"）。
 *
 * 规范：本模块必须可以在任何平台上安全 import；Windows 专属的 DLL 加载必须
 * 推迟到 win32 守卫的函数内部（懒加载）。非 Windows 上各函数按既有契约返回。
 */
describe("windows-identity 跨平台 import 安全", () => {
  test("非 Windows 平台上 import 模块不抛异常", async () => {
    if (process.platform === "win32") return; // 该用例只在非 Windows 上有意义
    const mod = await import("./windows-identity");
    expect(typeof mod.registerAppUserModelId).toBe("function");
    expect(typeof mod.setProcessAppUserModelId).toBe("function");
    expect(typeof mod.ensureTaskbarShortcutIdentity).toBe("function");
    expect(typeof mod.startTaskbarIdentityWatch).toBe("function");
    expect(typeof mod.applyWindowIcon).toBe("function");
    // app-icon 的 re-export 必须保持（index.ts 依赖它，不能因修复而消失）。
    expect(typeof mod.resolveIconPath).toBe("function");
  });

  test("非 Windows 平台上各函数按契约安全返回", async () => {
    if (process.platform === "win32") return;
    const mod = await import("./windows-identity");
    // 契约：非 win32 上 setProcessAppUserModelId 返回 false，其余静默 no-op。
    expect(mod.setProcessAppUserModelId()).toBe(false);
    expect(mod.registerAppUserModelId()).toBe(true);
    expect(() => mod.ensureTaskbarShortcutIdentity()).not.toThrow();
    expect(() => mod.applyWindowIcon(null, "/tmp/nonexistent.ico")).not.toThrow();
  });
});
