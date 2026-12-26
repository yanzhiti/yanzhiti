/**
 * Qwen4 本地启动逻辑的回归测试。
 *
 * 钉住两件事：
 * 1. 识别与 Engram 就近查找 —— 只认文件名含 qwen4 的模型，不误伤通用模型；
 *    从量化子目录向上 4 层找到 engram/ 表，缺档位时回退到任意一张表。
 * 2. 参数拼装 —— --ple / --lazy-mode / -ot / --moe-cache-mib / --reasoning /
 *    --min-p / draft-mtp / --no-mmproj 的注入与取值边界（0/负数不注入）。
 *
 * 这些都是纯函数，不碰真实模型文件；用临时目录模拟磁盘布局。
 */
import { afterEach, describe, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { rmTree } from "./test-support/rm-tree";
import {
  buildQwen4Args,
  isQwen4Model,
  resolveQwen4Binary,
  resolveQwen4Engram,
} from "./qwen4";

const tempDirs: string[] = [];
function tempDir(): string {
  const d = mkdtempSync(path.join(tmpdir(), "qwen4-test-"));
  tempDirs.push(d);
  return d;
}
afterEach(async () => {
  await Promise.all(tempDirs.splice(0).map((d) => rmTree(d)));
});

describe("isQwen4Model", () => {
  test("按文件名识别，大小写不敏感", () => {
    expect(isQwen4Model("Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf")).toBe(true);
    expect(isQwen4Model("qwen4-35b-a3b.gguf")).toBe(true);
    expect(isQwen4Model("D:/models/qwen4-35b-a3b/Qwen4-35B-A3B-UD-IQ2_XXS.gguf")).toBe(true);
  });

  test("通用模型不误判", () => {
    expect(isQwen4Model("Qwen3.8-27B-Q4_K_M.gguf")).toBe(false);
    expect(isQwen4Model("llama-3.3-70b.gguf")).toBe(false);
  });

  test("只看 basename：目录路径里出现 qwen4 字样不算", () => {
    expect(isQwen4Model("D:/qwen4-backup/llama.gguf")).toBe(false);
  });
});

describe("resolveQwen4Engram", () => {
  test("从量化子目录向上找到 engram 表，按指定档位优先", () => {
    const root = tempDir();
    const engramDir = path.join(root, "engram");
    mkdirSync(engramDir);
    const wanted = path.join(engramDir, "Qwen4-35B-A3B-engram-Q5_1.gguf_file");
    writeFileSync(wanted, "");
    writeFileSync(path.join(engramDir, "Qwen4-35B-A3B-engram-IQ4_NL.gguf_file"), "");

    const model = path.join(root, "UD-IQ2_XXS", "Qwen4-35B-A3B-UD-IQ2_XXS-00001-of-00002.gguf");
    expect(resolveQwen4Engram(model, "Q5_1")).toBe(wanted);
  });

  test("指定档位不存在时回退到任意一张表，不让启动直接失败", () => {
    const root = tempDir();
    const engramDir = path.join(root, "engram");
    mkdirSync(engramDir);
    const only = path.join(engramDir, "Qwen4-35B-A3B-engram-IQ4_NL.gguf_file");
    writeFileSync(only, "");

    const model = path.join(root, "UD-IQ2_XXS", "main.gguf");
    expect(resolveQwen4Engram(model, "Q8_0")).toBe(only);
  });

  test("磁盘上没有 engram 目录时返回 null", () => {
    const root = tempDir();
    const model = path.join(root, "UD-IQ2_XXS", "main.gguf");
    expect(resolveQwen4Engram(model, "IQ4_NL")).toBeNull();
  });
});

describe("resolveQwen4Binary", () => {
  test("找到同级 llama.cpp/llama-server.exe", () => {
    const root = tempDir();
    const binDir = path.join(root, "llama.cpp");
    mkdirSync(binDir);
    const exe = path.join(binDir, "llama-server.exe");
    writeFileSync(exe, "");
    const model = path.join(root, "qwen4-35b-a3b", "UD-IQ2_XXS", "main.gguf");
    expect(resolveQwen4Binary(model)).toBe(exe);
  });

  test("没有 nightly 时返回 null，让上层回落应用内置引擎", () => {
    const root = tempDir();
    const model = path.join(root, "qwen4-35b-a3b", "main.gguf");
    expect(resolveQwen4Binary(model)).toBeNull();
  });
});

describe("buildQwen4Args", () => {
  const base = {
    engramPath: "C:/m/engram/table.gguf_file",
    moeCacheMib: 2048,
    mtpDepth: 1,
    reasoning: "auto",
    noVision: false,
    lazyMode: true,
    minP: "0.0",
  };

  test("全套参数按序拼装", () => {
    expect(buildQwen4Args(base)).toEqual([
      "--ple",
      base.engramPath,
      "--load-mode",
      "mmap",
      "--lazy-mode",
      "on",
      "-ot",
      "per_layer_token_embd=CPU",
      "--moe-cache-mib",
      "2048",
      "--reasoning",
      "auto",
      "--min-p",
      "0.0",
      "--spec-type",
      "draft-mtp",
      "--spec-draft-n-max",
      "1",
    ]);
  });

  test("没有 Engram 表时不注入 --ple/--load-mode/--lazy-mode/-ot", () => {
    const args = buildQwen4Args({ ...base, engramPath: null });
    expect(args).not.toContain("--ple");
    expect(args).not.toContain("--lazy-mode");
    expect(args).not.toContain("-ot");
    expect(args).not.toContain("--load-mode");
  });

  test("moe 缓存 / MTP 深度为 0 或负数时不注入", () => {
    expect(buildQwen4Args({ ...base, moeCacheMib: 0, mtpDepth: 0 })).not.toContain(
      "--moe-cache-mib",
    );
    expect(buildQwen4Args({ ...base, moeCacheMib: -1, mtpDepth: -2 })).not.toContain(
      "--spec-type",
    );
  });

  test("思考模式非法值回落 auto", () => {
    const args = buildQwen4Args({ ...base, reasoning: "nonsense" });
    expect(args[args.indexOf("--reasoning") + 1]).toBe("auto");
  });

  test("noVision 注入 --no-mmproj；minP 为空不注入", () => {
    const args = buildQwen4Args({ ...base, noVision: true, minP: "" });
    expect(args).toContain("--no-mmproj");
    expect(args).not.toContain("--min-p");
  });
});
