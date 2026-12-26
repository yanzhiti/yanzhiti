import { Suspense } from "react";
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, it, expect, beforeEach, vi, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { lazyWithRetry } from "./lazyWithRetry";
import { moduleRegistry } from "../plugins/moduleRegistry";

const KEY = "Settings/Demo/index";
const MODULE_PATH = "../../pages/Settings/Demo";

function Real() {
  return <div>real-component</div>;
}
function Patched() {
  return <div>patched-component</div>;
}

async function renderLazy() {
  const Lazy = lazyWithRetry(() => Promise.resolve({ default: Real }), MODULE_PATH);
  render(
    <Suspense fallback={<div>loading</div>}>
      <Lazy />
    </Suspense>,
  );
  return screen.findByText(/component/);
}

describe("lazyWithRetry 与模块注册表", () => {
  beforeEach(() => {
    // 注册表未命中时会 console.warn，测试里静音以保持输出干净
    vi.spyOn(console, "warn").mockImplementation(() => {});
    // 注册表是全局单例：每个用例先占位清空，避免上个用例的 patch 泄漏
    moduleRegistry.register(KEY, {});
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("注册表预置 patch 时优先渲染 patch 组件", async () => {
    moduleRegistry.register(KEY, { default: Patched });
    await renderLazy();
    expect(screen.getByText("patched-component")).toBeTruthy();
  });

  it("没有 patch 时把真实模块回填进注册表（插件仍可读取/覆盖）", async () => {
    await renderLazy();
    expect(screen.getByText("real-component")).toBeTruthy();
    expect(typeof moduleRegistry.get(KEY, "default")).toBe("function");
  });

  it("main.tsx 不得再启动时全量 eager 注册页面模块", () => {
    // 回归守卫：eager 的 import.meta.glob 会在编译期展开为静态 import，
    // 把 src/pages 下所有模块打进首屏 chunk，并让路由懒加载失效。
    const main = readFileSync(path.resolve(__dirname, "../main.tsx"), "utf-8");
    expect(main).not.toContain("registerHostModulesEager");
  });
});
