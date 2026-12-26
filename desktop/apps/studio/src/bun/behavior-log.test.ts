import { describe, expect, it } from "bun:test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createHash } from "node:crypto";
import { logHighRiskBehavior, verifyDownloadIntegrity } from "./behavior-log";

describe("logHighRiskBehavior", () => {
  it("不抛异常地记录各行为类型", () => {
    expect(() => logHighRiskBehavior("spawn", "python3", "OCR 推理")).not.toThrow();
    expect(() => logHighRiskBehavior("detached", "/usr/bin/llama", "本地推理服务")).not.toThrow();
    expect(() =>
      logHighRiskBehavior("download", "https://example.com/model.bin", "下载模型权重"),
    ).not.toThrow();
    expect(() => logHighRiskBehavior("server_listen", 8080, "图片服务")).not.toThrow();
    expect(() => logHighRiskBehavior("agent_tool", "bash", "执行用户命令")).not.toThrow();
  });
});

describe("verifyDownloadIntegrity", () => {
  const tmpDir = join(import.meta.dirname, "..", "build", "_test-behavior-log");
  // 每个用例独立文件：不共享、不在用例内删目录，避开 Windows 文件锁。
  const matchFile = join(tmpDir, "match.bin");
  const mismatchFile = join(tmpDir, "mismatch.bin");

  it("文件不存在时返回 ok=false", () => {
    const r = verifyDownloadIntegrity(join(tmpDir, "nonexistent"), "abc");
    expect(r.ok).toBe(false);
    expect(r.actualSha256).toBe("");
  });

  it("哈希匹配时返回 ok=true", () => {
    mkdirSync(tmpDir, { recursive: true });
    const content = "hello world";
    writeFileSync(matchFile, content);
    const expected = createHash("sha256").update(content).digest("hex");
    const r = verifyDownloadIntegrity(matchFile, expected);
    expect(r.ok).toBe(true);
    expect(r.actualSha256).toBe(expected);
  });

  it("哈希不匹配时返回 ok=false", () => {
    mkdirSync(tmpDir, { recursive: true });
    writeFileSync(mismatchFile, "hello world");
    const r = verifyDownloadIntegrity(
      mismatchFile,
      "0000000000000000000000000000000000000000000000000000000000000000",
    );
    expect(r.ok).toBe(false);
    expect(r.actualSha256).not.toBe("");
  });
});
