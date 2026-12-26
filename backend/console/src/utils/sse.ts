/**
 * Parse a raw SSE event line into a JSON payload.
 *
 * The backend emits standard SSE frames of the form `data: {json}`
 * (the prefix may or may not contain a space, e.g. `data:` or `data: `).
 * Some frames are comment/heartbeat lines (`: keep-alive`), `event:` lines
 * without a payload, or a terminator frame like `data: [DONE]`.
 *
 * Naively passing these to `JSON.parse` throws errors such as
 * `Unexpected token 'd', "data: {...}" is not valid JSON`. This helper
 * strips the SSE framing so only valid JSON is parsed, and returns
 * `undefined` for any frame that carries no parseable JSON payload
 * (comment lines, event lines, the `[DONE]` terminator, empty lines, or
 * malformed frames) so the caller can safely skip them without breaking
 * the stream.
 */
export function parseSSEEventLine(raw: string): unknown | undefined {
  let line = raw.trim();
  if (!line) return undefined;
  // Comment / heartbeat line, e.g. ": keep-alive".
  if (line.startsWith(":")) return undefined;
  // Event-type line without payload, e.g. "event: ping".
  if (line.startsWith("event:")) return undefined;
  // Strip the `data:` / `data: ` SSE field prefix.
  const isSSEFrame = line.startsWith("data:");
  if (isSSEFrame) {
    line = line.slice("data:".length).trimStart();
  }
  if (!line) return undefined;
  try {
    const parsed = JSON.parse(line);
    if (!isSSEFrame && typeof parsed === "string") {
      try {
        return JSON.parse(parsed);
      } catch {
        return parsed;
      }
    }
    return parsed;
  } catch {
    // Not valid JSON (e.g. the `data: [DONE]` terminator or a malformed
    // frame) — skip it rather than throwing and aborting the whole stream.
    return undefined;
  }
}

/**
 * Incremental SSE stream parser that buffers partial lines across chunks.
 *
 * `feed` accepts a newly received text chunk and returns all JSON payloads
 * parsed from complete SSE lines in that chunk. `flush` parses any remaining
 * buffered line at end-of-stream. Non-JSON frames (heartbeats, `event:` lines,
 * `[DONE]`, etc.) are skipped via `parseSSEEventLine`.
 */
export function createSSEParser(): {
  feed: (chunk: string) => unknown[];
  flush: () => unknown[];
} {
  let buffer = "";
  let dataLines: string[] = [];
  let done = false;

  const emitData = (rawData: string): unknown[] => {
    const trimmed = rawData.trim();
    if (!trimmed || trimmed === "[DONE]") return [];
    const parsed = parseSSEEventLine(trimmed);
    return parsed === undefined ? [] : [parsed];
  };

  const emitDataLines = (lines: string[]): unknown[] => {
    if (lines.length === 0) return [];
    const events: unknown[] = [];
    for (const line of lines) {
      events.push(...emitData(line));
    }
    if (events.length > 0) return events;
    return emitData(lines.join("\n"));
  };

  const dispatchEvent = (): unknown[] => {
    if (dataLines.length === 0) return [];
    const lines = dataLines;
    dataLines = [];
    return emitDataLines(lines);
  };

  const processLine = (rawLine: string): unknown[] => {
    if (done) return [];
    const line = rawLine.replace(/\r$/, "");
    if (line === "") {
      return dispatchEvent();
    }
    if (line.startsWith(":")) {
      return [];
    }
    if (line.startsWith("data:")) {
      let value = line.slice("data:".length);
      if (value.startsWith(" ")) value = value.slice(1);
      if (value.trim() === "[DONE]") {
        const events = dispatchEvent();
        done = true;
        return events;
      }
      dataLines.push(value);
      const trimmed = value.trim();
      if (trimmed === "[DONE]") {
        const events = dispatchEvent();
        done = true;
        return events;
      }
      if (dataLines.length === 1) {
        if (trimmed.startsWith("{") || trimmed.startsWith("[") || trimmed.startsWith('"')) {
          const parsed = parseSSEEventLine(value);
          if (parsed !== undefined) {
            dataLines = [];
            return [parsed];
          }
        }
      } else {
        const combined = dataLines.join("\n");
        const parsed = parseSSEEventLine(combined);
        if (parsed !== undefined) {
          dataLines = [];
          return [parsed];
        }
      }
      return [];
    }
    if (line.startsWith("event:") || line.startsWith("id:") || line.startsWith("retry:")) {
      return [];
    }
    if (line.trim() === "[DONE]") {
      const events = dispatchEvent();
      done = true;
      return events;
    }
    if (dataLines.length === 0) {
      return emitData(line);
    }
    return [];
  };

  const drain = (flushRemaining: boolean): unknown[] => {
    const events: unknown[] = [];
    if (done) {
      buffer = "";
      dataLines = [];
      return events;
    }
    let newlineIndex = buffer.search(/\r\n|\n|\r/);
    while (newlineIndex !== -1) {
      const rawLine = buffer.slice(0, newlineIndex);
      const separatorLength = buffer[newlineIndex] === "\r" && buffer[newlineIndex + 1] === "\n" ? 2 : 1;
      if (separatorLength === 1 && buffer[newlineIndex] === "\r" && newlineIndex === buffer.length - 1 && !flushRemaining) {
        break;
      }
      buffer = buffer.slice(newlineIndex + separatorLength);
      events.push(...processLine(rawLine));
      if (done) {
        buffer = "";
        dataLines = [];
        return events;
      }
      newlineIndex = buffer.search(/\r\n|\n|\r/);
    }

    if (flushRemaining) {
      if (buffer) {
        events.push(...processLine(buffer));
        buffer = "";
      }
      events.push(...dispatchEvent());
    }

    return done ? [] : events;
  };

  return {
    feed(chunk: string): unknown[] {
      if (done) return [];
      if (chunk) {
        buffer += chunk;
      }
      return drain(false);
    },
    flush(): unknown[] {
      if (done) {
        buffer = "";
        dataLines = [];
        return [];
      }
      return drain(true);
    },
  };
}
