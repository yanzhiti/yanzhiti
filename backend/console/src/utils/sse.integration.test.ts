import { describe, it, expect } from "vitest";
import { parseSSEEventLine } from "./sse";

/**
 * Integration-style test that replays a realistic backend `/console/chat`
 * SSE byte stream through the exact parsing loop used by
 * RuntimeWebUI.tsx (buffer accumulation + `\n\n` framing + parser(raw)).
 *
 * It asserts the assistant output is accumulated correctly and that no
 * `Unexpected token 'd'` (or any) error is thrown — the original bug.
 */
describe("RuntimeWebUI SSE stream parsing (integration)", () => {
  function runStream(chunks: string[]): { output: string; threw: Error | null } {
    const decoder = new TextDecoder();
    let buffer = "";
    let acc = "";
    let output = "";
    let threw: Error | null = null;

    const parser = parseSSEEventLine; // mirrors api.responseParser

    try {
      for (const c of chunks) {
        acc += decoder.decode(new TextEncoder().encode(c), { stream: true });
        buffer += acc;
        let idx: number;
        while ((idx = buffer.indexOf("\n\n")) !== -1) {
          const raw = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          if (!raw.trim()) continue;
          const payload: any = parser(raw);
          if (payload?.output !== undefined || payload?.message) {
            const newText =
              typeof payload.output === "string"
                ? payload.output
                : typeof payload.message?.content === "string"
                  ? payload.message.content
                  : "";
            output += newText;
          }
        }
        acc = "";
      }
    } catch (e) {
      threw = e as Error;
    }
    return { output, threw };
  }

  it("accumulates streamed output from `data: {json}` frames", () => {
    const stream = [
      'data: {"output":"你好"}\n\n',
      'data: {"output":"，世界"}\n\n',
      'data: {"message":{"content":"！"}}\n\n',
      "data: [DONE]\n\n",
    ];
    const { output, threw } = runStream(stream);
    expect(threw).toBeNull();
    expect(output).toBe("你好，世界！");
  });

  it("ignores heartbeat/comment frames without crashing", () => {
    const stream = [
      ": keep-alive\n\n",
      'data: {"output":"hi"}\n\n',
      ": ping\n\n",
      'data: {"output":" there"}\n\n',
    ];
    const { output, threw } = runStream(stream);
    expect(threw).toBeNull();
    expect(output).toBe("hi there");
  });

  it("handles partial frames split across reads", () => {
    // Simulate the backend flushing mid-frame.
    const stream = [
      'data: {"out',
      'put":"chunk1"}\n\n',
      'data: {"output":"chunk2"}\n\n',
    ];
    const { output, threw } = runStream(stream);
    expect(threw).toBeNull();
    expect(output).toBe("chunk1chunk2");
  });

  it("does NOT throw `Unexpected token` for data-prefixed frames", () => {
    const stream = ['data: {"output":"test"}\n\n'];
    const { threw } = runStream(stream);
    expect(threw).toBeNull();
  });
});
