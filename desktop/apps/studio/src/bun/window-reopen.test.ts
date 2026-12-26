/**
 * Dock 图标 reopen 显示主窗口的回归。
 *
 * 背景：主窗口「关闭」被拦截成隐藏（灵动岛常驻），macOS 点击 Dock 图标触发
 * Electrobun 的 `reopen` 应用事件，但主进程此前没有任何监听 —— 隐藏/最小化的
 * 主窗口永远不会被重新显示（用户报障「点了 Dock 图标打不开主界面」）。
 * 规范见 .trae/specs/dock-icon-reopen-show-main-window/spec.md。
 */
import { describe, expect, test } from "bun:test";
import { EventEmitter } from "events";

import { registerDockReopenListener, setWindowRef, showMainWindow } from "./window";

type FakeWindow = {
  unminimize?: () => void;
  show: () => void;
};

function makeFakeWindow(overrides: Partial<FakeWindow> = {}): FakeWindow & {
  calls: string[];
} {
  const calls: string[] = [];
  return {
    calls,
    show: () => calls.push("show"),
    unminimize: () => calls.push("unminimize"),
    ...overrides,
  };
}

describe("showMainWindow", () => {
  test("隐藏窗口重新露出：unminimize + show，返回 ok", () => {
    const win = makeFakeWindow();
    setWindowRef(win as never);

    const result = showMainWindow();

    expect(result.ok).toBe(true);
    expect(win.calls).toEqual(["unminimize", "show"]);
  });

  test("没有 unminimize 能力的窗口：仅 show，不报错", () => {
    const win = makeFakeWindow({ unminimize: undefined });
    setWindowRef(win as never);

    const result = showMainWindow();

    expect(result.ok).toBe(true);
    expect(win.calls).toEqual(["show"]);
  });

  test("可重复调用：每次都执行显示动作（不被单次标记挡住）", () => {
    const win = makeFakeWindow();
    setWindowRef(win as never);

    showMainWindow();
    showMainWindow();
    showMainWindow();

    expect(win.calls.filter((c) => c === "show").length).toBe(3);
  });

  test("show 抛错：不向外抛，返回 ok=false", () => {
    const win = makeFakeWindow({
      show: () => {
        throw new Error("window destroyed");
      },
    });
    setWindowRef(win as never);

    expect(() => showMainWindow()).not.toThrow();
    const result = showMainWindow();
    expect(result.ok).toBe(false);
    expect(result.error).toContain("window destroyed");
  });
});

describe("registerDockReopenListener", () => {
  test("收到 reopen 事件：显示主窗口", () => {
    const win = makeFakeWindow();
    setWindowRef(win as never);
    const emitter = new EventEmitter();

    registerDockReopenListener((event, handler) => emitter.on(event, handler));
    emitter.emit("reopen");

    expect(win.calls).toEqual(["unminimize", "show"]);
  });

  test("收到其它事件（如 before-quit）：不显示主窗口", () => {
    const win = makeFakeWindow();
    setWindowRef(win as never);
    const emitter = new EventEmitter();

    registerDockReopenListener((event, handler) => emitter.on(event, handler));
    emitter.emit("before-quit");

    expect(win.calls).toEqual([]);
  });

  test("连续多次 reopen：每次都重新显示", () => {
    const win = makeFakeWindow();
    setWindowRef(win as never);
    const emitter = new EventEmitter();

    registerDockReopenListener((event, handler) => emitter.on(event, handler));
    emitter.emit("reopen");
    emitter.emit("reopen");

    expect(win.calls.filter((c) => c === "show").length).toBe(2);
  });
});
