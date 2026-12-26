import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { isAppMediaImagePath, resolveImagePath } from "./agent-tools";
import { getImagesBaseDir } from "./image-server";
import { rmTree } from "./test-support/rm-tree";

// 「工作区外非媒体目录」用例依赖 C:/Windows/ 下的系统文件（notepad.exe 等），
// 只在 Windows 上成立，非 win32 平台 skip。
const isWin = process.platform === "win32";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-resolve-image-"));
});

afterEach(async () => {
  await rmTree(workspace);
});

/** 把 2026-12 app.log 里真实出现过的三种失败输入补齐成回归用例。 */
describe("resolveImagePath 媒体引用解析", () => {
  test("工作区内的相对路径照常解析", () => {
    mkdirSync(path.join(workspace, "assets"), { recursive: true });
    const file = path.join(workspace, "assets", "a.png");
    writeFileSync(file, "png");
    expect(resolveImagePath(workspace, "assets/a.png")).toBe(path.resolve(file));
  });

  test("媒体 ref（chat/<会话>/<文件>）解析到图片根目录", () => {
    const dir = path.join(getImagesBaseDir(), "chat", "93");
    mkdirSync(dir, { recursive: true });
    const file = path.join(dir, "15b605bd.png");
    writeFileSync(file, "png");
    // ref 形式
    expect(resolveImagePath(workspace, "chat/93/15b605bd.png")).toBe(path.resolve(file));
    // URL 形式（会话历史里模型看到的就是这个）
    expect(resolveImagePath(workspace, "http://127.0.0.1:19782/chat/93/15b605bd.png")).toBe(
      path.resolve(file),
    );
    rmSync(path.join(getImagesBaseDir(), "chat"), { recursive: true, force: true });
  });

  test("图片目录内的绝对路径（工作区外）也放行——凭据检查曾拒绝过它", () => {
    const dir = path.join(getImagesBaseDir(), "chat", "96");
    mkdirSync(dir, { recursive: true });
    const file = path.join(dir, "b4abbca1.png");
    writeFileSync(file, "png");
    expect(resolveImagePath(workspace, file)).toBe(path.resolve(file));
    rmSync(path.join(getImagesBaseDir(), "chat"), { recursive: true, force: true });
  });

  test("媒体 ref 不存在但工作区里有同名文件时，落回工作区解析", () => {
    mkdirSync(path.join(workspace, "chat", "1"), { recursive: true });
    const file = path.join(workspace, "chat", "1", "local.png");
    writeFileSync(file, "png");
    expect(resolveImagePath(workspace, "chat/1/local.png")).toBe(path.resolve(file));
  });

  test("路径穿越与不存在的引用返回 null", () => {
    expect(resolveImagePath(workspace, "chat/../../settings.db")).toBeNull();
    expect(resolveImagePath(workspace, "chat/99/missing.png")).toBeNull();
    expect(resolveImagePath(workspace, "")).toBeNull();
  });

  // 平台 skip：C:/Windows/ 系统目录与 notepad.exe 仅存在于 Windows。
  (isWin ? test : test.skip)("工作区外非媒体目录的不存在绝对路径返回 null", () => {
    expect(resolveImagePath(workspace, "C:/Windows/definitely-missing-xyz.exe")).toBeNull();
    // 存在但工作区外的绝对路径照旧解析（与旧行为一致），由调用方的
    // isAppMediaImagePath + assertReadable 决定是否放行
    const outside = resolveImagePath(workspace, "C:/Windows/notepad.exe");
    expect(outside).not.toBeNull();
    expect(isAppMediaImagePath(outside!)).toBe(false);
  });
});

describe("isAppMediaImagePath", () => {
  test("图片根目录内的路径为 true，工作区与根目录本身为 false", () => {
    const base = path.resolve(getImagesBaseDir());
    expect(isAppMediaImagePath(path.join(base, "chat", "1", "a.png"))).toBe(true);
    expect(isAppMediaImagePath(base)).toBe(false);
    expect(isAppMediaImagePath(path.join(workspace, "a.png"))).toBe(false);
  });
});
