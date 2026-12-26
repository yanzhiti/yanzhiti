import { describe, it, expect, mock } from "bun:test";

mock.module("@lib/rpc", () => ({
  rpcClient: new Proxy(
    {},
    {
      get: () => async () => ({ ok: true }),
    },
  ),
}));

const { audioFileName } = await import("./audio-download");

describe("audioFileName", () => {
  it("从 URL 提取扩展名", () => {
    expect(audioFileName("http://localhost:19782/audio/123.mp3", "qwen")).toMatch(/\.mp3$/);
    expect(audioFileName("http://localhost:19782/audio/123.wav", "qwen")).toMatch(/\.wav$/);
  });

  it("URL 无扩展名时默认 mp3", () => {
    expect(audioFileName("http://localhost:19782/audio/123", "qwen")).toMatch(/\.mp3$/);
  });

  it("URL 带查询参数时正确提取扩展名", () => {
    expect(audioFileName("http://localhost:19782/audio/123.mp3?t=1", "qwen")).toMatch(/\.mp3$/);
  });

  it("label 为空时用 audio 作为文件名前缀", () => {
    const name = audioFileName("http://localhost:19782/audio/123.mp3");
    expect(name).toMatch(/^audio-\d{14}\.mp3$/);
  });

  it("label 中的特殊字符被替换为下划线", () => {
    const name = audioFileName("http://localhost:19782/audio/123.mp3", "qwen/tts:model");
    expect(name).toMatch(/^qwen_tts_model-\d{14}\.mp3$/);
  });

  it("label 过长时截断到 60 字符", () => {
    const longLabel = "a".repeat(100);
    const name = audioFileName("http://localhost:19782/audio/123.mp3", longLabel);
    expect(name.startsWith("a".repeat(60))).toBe(true);
  });
});
