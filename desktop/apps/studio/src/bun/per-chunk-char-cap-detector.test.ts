import { describe, expect, it } from "bun:test";
import { detectPerChunkCharCap } from "./per-chunk-char-cap-detector";

describe("detectPerChunkCharCap", () => {
  it("默认场景返回 800", () => expect(detectPerChunkCharCap(10)).toBe(800));
  it("引用多返回 600", () => expect(detectPerChunkCharCap(25)).toBe(600));
  it("引用非常多返回 400", () => expect(detectPerChunkCharCap(35)).toBe(400));
  it("引用少返回 1500", () => expect(detectPerChunkCharCap(3)).toBe(1500));
  it("零引用安全处理", () => expect(detectPerChunkCharCap(0)).toBe(1500));
});
