import { describe, expect, test } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";

import { LEGACY_ROOT_DIR, resolveWorkspaceRoot, WORKSPACE_ROOT_DIR } from "./agent";

// 只锁「根目录该用哪一个」这一层：它是本次改名里**唯一会碰到既有数据**的逻辑 ——
// 决定用户升级后还能不能看到自己的 Agent 工作文件（见 agent.ts 的 LEGACY_ROOT_DIR 注释）。
// 用临时目录充当 home，绝不碰真实的 ~。

const NEW_DIR = ".yanzhiti-desk";
// 旧目录名是"用户磁盘上真实存在的目录"，不是待清理的品牌字样 —— 别跟着改名一起改。
const OLD_DIR = ".llamadesk";
const FILE = "note.md";

function withHome(run: (home: string) => void) {
  const home = mkdtempSync(join(tmpdir(), "yanzhiti-desk-ws-root-"));
  try {
    run(home);
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
}

describe(`工作区根目录：${OLD_DIR} → ${NEW_DIR} 的迁移`, () => {
  test("旧目录常量不许和新目录同名（品牌批量改名踩过的坑）", () => {
    // 同名时 `existsSync(current)` 恒为真 → 整个迁移变成死代码，老用户文件"看起来丢了"。
    expect(LEGACY_ROOT_DIR).not.toBe(WORKSPACE_ROOT_DIR);
  });

  test("全新用户：返回新目录，且不凭空创建", () => {
    withHome((home) => {
      expect(resolveWorkspaceRoot(home)).toBe(join(home, NEW_DIR));
      expect(existsSync(join(home, NEW_DIR))).toBe(false);
    });
  });

  test("只有旧目录：整目录搬过去，里面的文件跟过来", () => {
    withHome((home) => {
      mkdirSync(join(home, OLD_DIR, "workspace"), { recursive: true });
      writeFileSync(join(home, OLD_DIR, "workspace", FILE), "hello");

      expect(resolveWorkspaceRoot(home)).toBe(join(home, NEW_DIR));
      // 旧目录必须已经不在（是 rename 而不是 copy，不留两份）
      expect(existsSync(join(home, OLD_DIR))).toBe(false);
      expect(existsSync(join(home, NEW_DIR, "workspace", FILE))).toBe(true);
    });
  });

  test("两个都在：用新目录，旧目录原地不动（不合并、不删除）", () => {
    withHome((home) => {
      mkdirSync(join(home, OLD_DIR), { recursive: true });
      mkdirSync(join(home, NEW_DIR), { recursive: true });

      expect(resolveWorkspaceRoot(home)).toBe(join(home, NEW_DIR));
      // 用户可能自己在新目录里放好了东西：不能反过来被旧目录覆盖
      expect(existsSync(join(home, OLD_DIR))).toBe(true);
    });
  });

  test("只有新目录：直接用，不回头找旧的", () => {
    withHome((home) => {
      mkdirSync(join(home, NEW_DIR), { recursive: true });
      expect(resolveWorkspaceRoot(home)).toBe(join(home, NEW_DIR));
    });
  });
});
