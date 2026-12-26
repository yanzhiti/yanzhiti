import { describe, test, expect, beforeEach, afterEach } from "bun:test";
import { mkdtempSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { checkPathSafety } from "./path-safety-check";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;
let dataDir: string;

beforeEach(() => {
  workspace = mkdtempSync(join(tmpdir(), "psc-ws-"));
  dataDir = mkdtempSync(join(tmpdir(), "psc-dd-"));
});

afterEach(async () => {
  try {
    await rmTree(workspace);
  } catch {}
  try {
    await rmTree(dataDir);
  } catch {}
});

describe("T3 路径安全校验器", () => {
  describe("T3.2 空变量路径降级", () => {
    test("$VAR/path 含变量拒绝", () => {
      const r = checkPathSafety({
        command: "rm -rf $VAR/path",
        targetPaths: ["$VAR/path"],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(false);
      expect(r.degradedPath).toBe("$VAR/path");
    });

    test("${VAR} 形式含变量拒绝", () => {
      const r = checkPathSafety({
        command: "rm -rf ${VAR}/path",
        targetPaths: ["${VAR}/path"],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(false);
      expect(r.degradedPath).toBe("${VAR}/path");
    });

    test("%VAR% Windows 变量拒绝", () => {
      const r = checkPathSafety({
        command: "rm -rf %VAR%\\path",
        targetPaths: ["%VAR%\\path"],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(false);
    });

    test("$VAR 单独变量退化为空拒绝", () => {
      const r = checkPathSafety({
        command: "rm -rf $VAR",
        targetPaths: ["$VAR"],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(false);
      expect(r.reason).toContain("根路径");
    });
  });

  describe("T3.3 根路径/数据目录/工作区根保护", () => {
    test("根路径 / 拒绝", () => {
      const r = checkPathSafety({ command: "rm -rf /", targetPaths: ["/"], workspace, dataDir });
      expect(r.ok).toBe(false);
      expect(r.reason).toContain("根");
    });

    test("数据目录拒绝", () => {
      const r = checkPathSafety({
        command: "rm -rf data",
        targetPaths: [dataDir],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(false);
      expect(r.reason).toContain("数据目录");
    });

    test("数据目录子路径拒绝", () => {
      const child = join(dataDir, "sub");
      const r = checkPathSafety({
        command: "rm -rf data/sub",
        targetPaths: [child],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(false);
      expect(r.reason).toContain("数据目录");
    });

    test("工作区根本身拒绝", () => {
      const r = checkPathSafety({ command: "rm -rf .", targetPaths: ["."], workspace, dataDir });
      expect(r.ok).toBe(false);
      expect(r.reason).toContain("工作区根");
    });
  });

  describe("T3.4 通配符范围预估", () => {
    test("命中超过拒绝阈值拒绝", () => {
      const r = checkPathSafety({
        command: "rm -rf *.tmp",
        targetPaths: ["*.tmp"],
        workspace,
        dataDir,
        estimateHits: () => ({ count: 20000, topDirs: ["a", "b"] }),
      });
      expect(r.ok).toBe(false);
      expect(r.hitSummary?.count).toBe(20000);
    });

    test("命中超过告警阈值需确认", () => {
      const r = checkPathSafety({
        command: "rm -rf *.tmp",
        targetPaths: ["*.tmp"],
        workspace,
        dataDir,
        estimateHits: () => ({ count: 500, topDirs: ["a"] }),
      });
      expect(r.ok).toBe(true);
      expect(r.needsConfirm).toBe(true);
      expect(r.hitSummary?.count).toBe(500);
    });

    test("命中低于告警阈值通过", () => {
      const r = checkPathSafety({
        command: "rm -rf *.tmp",
        targetPaths: ["*.tmp"],
        workspace,
        dataDir,
        estimateHits: () => ({ count: 50, topDirs: [] }),
      });
      expect(r.ok).toBe(true);
      expect(r.needsConfirm).toBeUndefined();
    });
  });

  describe("T3.5 mv 目标已存在检测", () => {
    test("mv 到已存在目录提示移入子目录", () => {
      mkdirSync(join(workspace, "existing-dir"));
      const r = checkPathSafety({
        command: "mv source existing-dir",
        targetPaths: ["source", "existing-dir"],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(true);
      expect(r.needsConfirm).toBe(true);
      expect(r.reason).toContain("移入");
    });

    test("mv 到已存在文件提示覆盖", () => {
      writeFileSync(join(workspace, "existing-file"), "x");
      const r = checkPathSafety({
        command: "mv source existing-file",
        targetPaths: ["source", "existing-file"],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(true);
      expect(r.needsConfirm).toBe(true);
      expect(r.reason).toContain("覆盖");
    });

    test("mv 到不存在目标通过", () => {
      const r = checkPathSafety({
        command: "mv source new-target",
        targetPaths: ["source", "new-target"],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(true);
      expect(r.needsConfirm).toBeUndefined();
    });

    test("mv -f 带选项正确解析目标", () => {
      mkdirSync(join(workspace, "dest"));
      const r = checkPathSafety({
        command: "mv -f source dest",
        targetPaths: ["source", "dest"],
        workspace,
        dataDir,
      });
      expect(r.needsConfirm).toBe(true);
      expect(r.reason).toContain("移入");
    });
  });

  describe("T3.6 clone 到非空目录检测", () => {
    test("clone 到非空目录拒绝", () => {
      const target = join(workspace, "existing-repo");
      mkdirSync(target);
      writeFileSync(join(target, "some-file"), "x");
      const r = checkPathSafety({
        command: "git clone https://example.com/repo.git existing-repo",
        targetPaths: [],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(false);
      expect(r.reason).toContain("非空");
    });

    test("clone 到空目录通过", () => {
      const target = join(workspace, "new-repo");
      mkdirSync(target);
      const r = checkPathSafety({
        command: "git clone https://example.com/repo.git new-repo",
        targetPaths: [],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(true);
    });

    test("clone 到不存在目录通过", () => {
      const r = checkPathSafety({
        command: "git clone https://example.com/repo.git fresh-dir",
        targetPaths: [],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(true);
    });

    test("clone 仅 URL 时推断 basename 为目标", () => {
      const target = join(workspace, "repo");
      mkdirSync(target);
      writeFileSync(join(target, "existing"), "x");
      const r = checkPathSafety({
        command: "git clone https://example.com/repo.git",
        targetPaths: [],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(false);
      expect(r.reason).toContain("非空");
    });
  });

  describe("T3.7 正常路径不误拦", () => {
    test("正常相对路径通过", () => {
      const r = checkPathSafety({
        command: "rm -rf ./build",
        targetPaths: ["./build"],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(true);
    });

    test("工作区子目录通过", () => {
      const r = checkPathSafety({
        command: "rm -rf tmp/build",
        targetPaths: ["tmp/build"],
        workspace,
        dataDir,
      });
      expect(r.ok).toBe(true);
    });

    test("无命令无路径通过", () => {
      const r = checkPathSafety({ targetPaths: [], workspace, dataDir });
      expect(r.ok).toBe(true);
    });
  });
});
