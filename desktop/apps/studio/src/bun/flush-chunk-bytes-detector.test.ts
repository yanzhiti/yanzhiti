import { describe, expect, it } from "bun:test";
import { getFlushChunkBytes } from "./flush-chunk-bytes-detector";

describe("flush-chunk-bytes-detector", () => {
  it("极小分片(<1MB)→256KB", () => {
    expect(getFlushChunkBytes(100)).toBe(256 * 1024);
    expect(getFlushChunkBytes(512 * 1024)).toBe(256 * 1024);
  });

  it("小分片(1-10MB)→1MB", () => {
    expect(getFlushChunkBytes(1024 * 1024)).toBe(1 * 1024 * 1024);
    expect(getFlushChunkBytes(5 * 1024 * 1024)).toBe(1 * 1024 * 1024);
  });

  it("中分片(10-100MB)→4MB", () => {
    expect(getFlushChunkBytes(10 * 1024 * 1024 + 1)).toBe(4 * 1024 * 1024);
    expect(getFlushChunkBytes(50 * 1024 * 1024)).toBe(4 * 1024 * 1024);
  });

  it("大分片(>100MB)→8MB", () => {
    expect(getFlushChunkBytes(100 * 1024 * 1024 + 1)).toBe(8 * 1024 * 1024);
    expect(getFlushChunkBytes(1024 * 1024 * 1024)).toBe(8 * 1024 * 1024);
  });
});
