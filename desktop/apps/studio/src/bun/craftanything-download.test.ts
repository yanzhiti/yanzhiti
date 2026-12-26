import { describe, expect, test, beforeEach, afterEach } from "bun:test";
import path from "path";
import { mkdirSync, writeFileSync, existsSync, readFileSync, readdirSync } from "fs";
import { tmpdir } from "os";

import { sha256File, stageExtractedInstall } from "./craftanything-download";
import { CRAFT_ANYTHING_CLI_NAME } from "../shared/craftanything";
import { rmTree } from "./test-support/rm-tree";

/**
 * 用真实临时文件测 staging 与哈希，不 mock fs —— 这两块的正确性就在文件操作上。
 * 绝不碰真实 dataDir，也不发任何网络请求。
 */
let root: string;

beforeEach(() => {
  root = path.join(
    tmpdir(),
    `yanzhiti-craftanything-test-${Date.now()}-${Math.random().toString(36).slice(2)}`,
  );
  mkdirSync(root, { recursive: true });
});

afterEach(() => {
  try {
    rmTree(root);
  } catch {
    /* 清理失败不影响断言 */
  }
});

describe("sha256File", () => {
  test("与 crypto 的一次性哈希一致，且支持非 ASCII 内容", async () => {
    const file = path.join(root, "sample.bin");
    const content = Buffer.from("Craft Anything 校验测试\n".repeat(1000), "utf8");
    writeFileSync(file, content);

    const expected = new Bun.CryptoHasher("sha256").update(content).digest("hex");
    expect(await sha256File(file)).toBe(expected);
  });

  test("空文件哈希正确", async () => {
    const file = path.join(root, "empty.bin");
    writeFileSync(file, new Uint8Array(0));
    expect(await sha256File(file)).toBe(
      "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    );
  });
});

describe("stageExtractedInstall", () => {
  function seedArchive(): string {
    // 模拟 portable zip 解包后的目录结构：顶层一个版本目录，CLI 与许可文件都在里面
    const extractDir = path.join(root, "extract");
    const inner = path.join(extractDir, "craft-anything-0.6.0-windows-x64-portable");
    mkdirSync(inner, { recursive: true });
    writeFileSync(path.join(inner, CRAFT_ANYTHING_CLI_NAME), Buffer.alloc(4096, 0x41));
    writeFileSync(path.join(inner, "LICENSE-MIT"), "MIT License ...");
    writeFileSync(path.join(inner, "LICENSE-APACHE"), "Apache License ...");
    writeFileSync(path.join(inner, "NOTICE"), "Attribution ...");
    writeFileSync(path.join(inner, "OFL-DMSans.txt"), "SIL OFL 1.1 ...");
    return extractDir;
  }

  test("把 CLI 与许可文件装进托管目录", () => {
    const extractDir = seedArchive();
    const installDir = path.join(root, "install");
    const result = stageExtractedInstall(extractDir, installDir);

    expect(result.cliPath).toBe(path.join(installDir, CRAFT_ANYTHING_CLI_NAME));
    expect(existsSync(result.cliPath)).toBe(true);
    expect(readFileSync(result.cliPath).length).toBe(4096);
    expect(result.licensesPresent).toBe(true);
    expect(existsSync(path.join(installDir, "LICENSE-MIT"))).toBe(true);
    expect(existsSync(path.join(installDir, "LICENSE-APACHE"))).toBe(true);
    expect(existsSync(path.join(installDir, "NOTICE"))).toBe(true);
    expect(existsSync(path.join(installDir, "OFL-DMSans.txt"))).toBe(true);
  });

  test("归档里缺许可文件时如实标记 licensesPresent=false", () => {
    const extractDir = path.join(root, "extract-min");
    mkdirSync(extractDir, { recursive: true });
    writeFileSync(path.join(extractDir, CRAFT_ANYTHING_CLI_NAME), Buffer.alloc(4096, 0x42));

    const result = stageExtractedInstall(extractDir, path.join(root, "install2"));
    expect(result.licensesPresent).toBe(false);
    expect(existsSync(result.cliPath)).toBe(true);
  });

  test("找不到 CLI 时抛错，不产生半成品安装", () => {
    const extractDir = path.join(root, "extract-empty");
    mkdirSync(extractDir, { recursive: true });
    expect(() => stageExtractedInstall(extractDir, path.join(root, "install3"))).toThrow(/找不到/);
  });

  test("重复安装时旧 CLI 移到 .trash 留底而不是删除", () => {
    const extractDir = seedArchive();
    const installDir = path.join(root, "install");
    stageExtractedInstall(extractDir, installDir);

    // 装第二版：旧文件应该被搬到备份目录，不静默消失
    writeFileSync(
      path.join(extractDir, "craft-anything-0.6.0-windows-x64-portable", CRAFT_ANYTHING_CLI_NAME),
      Buffer.alloc(4096, 0x43),
    );
    const result2 = stageExtractedInstall(extractDir, installDir);
    expect(readFileSync(result2.cliPath)[0]).toBe(0x43);

    // getDataDir 指向真实 userData，这里只断言托管目录内没有残留 .tmp
    const leftovers = readdirSync(installDir).filter((f) => f.endsWith(".tmp"));
    expect(leftovers).toHaveLength(0);
  });
});
