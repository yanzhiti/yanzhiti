import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { existsSync, mkdirSync, readdirSync, writeFileSync } from "fs";
import path from "path";
import { tmpdir } from "os";

import { reasonNetworkSha256File, stageReasonNetworkInstall } from "./reasonnetwork-download";
import { REASON_NETWORK_CLI_NAME, REASON_NETWORK_LICENSE_FILES } from "../shared/reasonnetwork";
import { rmTree } from "./test-support/rm-tree";

/**
 * 用真实临时文件测哈希与 staging：这两块的正确性就在文件操作上。
 * 不发网络请求，也不碰真实 dataDir。
 */
let root: string;

beforeEach(() => {
  root = path.join(
    tmpdir(),
    `yanzhiti-reasonnetwork-test-${Date.now()}-${Math.random().toString(36).slice(2)}`,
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

describe("reasonNetworkSha256File", () => {
  test("与 crypto 一次性哈希一致", async () => {
    const file = path.join(root, "sample.bin");
    const content = Buffer.from("reason-network 校验测试\n".repeat(1000), "utf8");
    writeFileSync(file, content);
    const expected = new Bun.CryptoHasher("sha256").update(content).digest("hex");
    expect(await reasonNetworkSha256File(file)).toBe(expected);
  });

  test("空文件哈希正确", async () => {
    const file = path.join(root, "empty.bin");
    writeFileSync(file, new Uint8Array(0));
    expect(await reasonNetworkSha256File(file)).toBe(
      "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    );
  });
});

describe("stageReasonNetworkInstall", () => {
  function prepare(missingNotice = false) {
    const extractDir = path.join(root, "extracted");
    const licenseDir = path.join(root, "licenses");
    const installDir = path.join(root, "install", "bin");
    mkdirSync(extractDir, { recursive: true });
    mkdirSync(licenseDir, { recursive: true });
    writeFileSync(path.join(extractDir, REASON_NETWORK_CLI_NAME), Buffer.alloc(2048, 1));
    for (const [i, name] of REASON_NETWORK_LICENSE_FILES.entries()) {
      if (missingNotice && i === 2) continue;
      writeFileSync(path.join(licenseDir, name), `${name} content\n`);
    }
    return { extractDir, licenseDir, installDir };
  }

  test("CLI + 三个许可文件齐全 → licensesPresent=true", () => {
    const { extractDir, licenseDir, installDir } = prepare(false);
    const res = stageReasonNetworkInstall(extractDir, installDir, licenseDir);
    expect(res.licensesPresent).toBe(true);
    expect(existsSync(res.cliPath)).toBe(true);
    for (const name of REASON_NETWORK_LICENSE_FILES) {
      expect(existsSync(path.join(installDir, name))).toBe(true);
    }
  });

  test("缺 NOTICE → licensesPresent=false（再分发前必须补齐）", () => {
    const { extractDir, licenseDir, installDir } = prepare(true);
    const res = stageReasonNetworkInstall(extractDir, installDir, licenseDir);
    expect(res.licensesPresent).toBe(false);
    expect(existsSync(path.join(installDir, "LICENSE-MIT"))).toBe(true);
    expect(existsSync(path.join(installDir, "NOTICE"))).toBe(false);
  });

  test("重复安装时旧 CLI 移入 .trash 留底，不删除", () => {
    const { extractDir, licenseDir, installDir } = prepare(false);
    stageReasonNetworkInstall(extractDir, installDir, licenseDir);
    writeFileSync(path.join(installDir, REASON_NETWORK_CLI_NAME), Buffer.alloc(2048, 9));
    const res = stageReasonNetworkInstall(extractDir, installDir, licenseDir);
    expect(res.licensesPresent).toBe(true);
    const trash = path.join(path.dirname(installDir), ".trash");
    expect(existsSync(trash)).toBe(true);
    const saved = readdirSync(path.join(trash, new Date().toISOString().slice(0, 10)));
    expect(saved.some((f) => f.startsWith(REASON_NETWORK_CLI_NAME))).toBe(true);
  });

  test("解包产物找不到 CLI 时抛错，不留下半成品", () => {
    const { extractDir, licenseDir, installDir } = prepare(false);
    const empty = path.join(root, "empty-extract");
    mkdirSync(empty, { recursive: true });
    expect(() => stageReasonNetworkInstall(empty, installDir, licenseDir)).toThrow(/找不到/);
    expect(existsSync(path.join(installDir, REASON_NETWORK_CLI_NAME))).toBe(false);
    expect(extractDir).toBeTruthy();
  });
});
