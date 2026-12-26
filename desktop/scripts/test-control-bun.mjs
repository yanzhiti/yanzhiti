import { resolveControlSocket } from "./lib/yanzhiti-paths.mjs";

const SOCK = await resolveControlSocket();
if (!SOCK) {
  console.error(
    "找不到运行中的 YANZHITI DESK 控制 socket。请确认应用已启动；" +
      "或用 YANZHITI_CONTROL_SOCKET / YANZHITI_DATA_DIR 显式指定。",
  );
  process.exit(1);
}
console.log(`>>> control socket: ${SOCK}`);

const cmd = process.argv[2] ?? "ping";
const payload = process.argv[3] ? JSON.parse(process.argv[3]) : {};
const stream = payload.stream === true;

try {
  const res = await fetch("http://control/", {
    unix: SOCK,
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cmd, payload }),
  });
  if (!res.ok) {
    console.error(`HTTP ${res.status}: ${await res.text()}`);
    process.exit(1);
  }
  if (stream) {
    // NDJSON 流式：逐行读取并打印
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const line of lines) {
        if (!line.trim()) continue;
        try {
          const evt = JSON.parse(line);
          const type = evt.type ?? evt.event ?? "?";
          if (type === "chunk" && evt.text) {
            process.stdout.write(evt.text);
          } else if (type === "result") {
            console.log("\n=== RESULT ===");
            console.log(JSON.stringify(evt, null, 2));
          } else if (type === "error") {
            console.error("ERROR:", JSON.stringify(evt));
          } else {
            console.log(`[${type}]`, JSON.stringify(evt).slice(0, 300));
          }
        } catch {
          console.log("[raw]", line.slice(0, 200));
        }
      }
    }
    if (buf.trim()) console.log("[tail]", buf.slice(0, 200));
  } else {
    const text = await res.text();
    try {
      console.log(JSON.stringify(JSON.parse(text), null, 2));
    } catch {
      console.log(text);
    }
  }
} catch (e) {
  console.error("fetch failed:", e.message || e);
  process.exit(1);
}
