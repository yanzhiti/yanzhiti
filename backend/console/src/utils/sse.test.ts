import { describe, it, expect } from "vitest";
import { parseSSEEventLine } from "./sse";

describe("parseSSEEventLine", () => {
  it("parses a standard `data: {json}` SSE frame (with space)", () => {
    const raw = 'data: {"output":"hello"}';
    expect(parseSSEEventLine(raw)).toEqual({ output: "hello" });
  });

  it("parses a `data:{json}` SSE frame (no space)", () => {
    const raw = 'data:{"output":"hello"}';
    expect(parseSSEEventLine(raw)).toEqual({ output: "hello" });
  });

  it("parses a frame with trailing CRLF/whitespace", () => {
    const raw = 'data: {"output":"hi"}\r\n';
    expect(parseSSEEventLine(raw)).toEqual({ output: "hi" });
  });

  it("returns undefined for empty lines", () => {
    expect(parseSSEEventLine("")).toBeUndefined();
    expect(parseSSEEventLine("   ")).toBeUndefined();
  });

  it("returns undefined for comment/heartbeat lines", () => {
    expect(parseSSEEventLine(": keep-alive")).toBeUndefined();
    expect(parseSSEEventLine(": ping")).toBeUndefined();
  });

  it("returns undefined for event-type lines without payload", () => {
    expect(parseSSEEventLine("event: ping")).toBeUndefined();
  });

  it("parses a plain JSON object line (no SSE prefix)", () => {
    expect(parseSSEEventLine('{"output":"raw"}')).toEqual({ output: "raw" });
  });

  it("does NOT throw `Unexpected token` on a data-prefixed frame", () => {
    // This is the exact shape that previously crashed with
    // "Unexpected token 'd', \"data: {...}\" is not valid JSON".
    expect(() => parseSSEEventLine('data: {"output":"world"}')).not.toThrow();
  });

  it("returns undefined for the `data: [DONE]` terminator frame", () => {
    expect(parseSSEEventLine("data: [DONE]")).toBeUndefined();
  });

  it("returns undefined (does not throw) on malformed JSON frames", () => {
    expect(parseSSEEventLine("data: {not json}")).toBeUndefined();
    expect(parseSSEEventLine("data: [DONE] extra")).toBeUndefined();
  });
});
