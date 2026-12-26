// 模拟应用 mcp.ts StdioConnection 的 spawn + initialize 流程，捕获 stderr 诊断
const isWin = process.platform === "win32";
const sep = isWin ? ";" : ":";
const home = process.env.HOME ?? process.env.USERPROFILE ?? "";
const extra = isWin
  ? [`${process.env.APPDATA ?? ""}\\npm`, `${home}\\.bun\\bin`, `${home}\\.cargo\\bin`]
  : [
      "/usr/local/bin",
      "/opt/homebrew/bin",
      "/opt/homebrew/sbin",
      "/usr/bin",
      "/bin",
      "/usr/sbin",
      "/sbin",
      `${home}/.nvm/versions/node/*/bin`,
      `${home}/.bun/bin`,
      `${home}/.cargo/bin`,
    ];
const PATH = [...extra, process.env.PATH ?? ""].join(sep);

console.log("augmented PATH head:", PATH.slice(0, 200));

// Windows 上 npm 全局命令是 .cmd 垫片，必须经 cmd /c 启动；unix 上直接跑
const spawnArgs = isWin ? ["cmd", "/c", "rea-agents", "--mcp"] : ["rea-agents", "--mcp"];

const proc = Bun.spawn(spawnArgs, {
  stdin: "pipe",
  stdout: "pipe",
  stderr: "pipe",
  env: { ...process.env, PATH },
});

// 捕获 stderr
const errReader = proc.stderr.getReader();
const decoder = new TextDecoder();
(async () => {
  while (true) {
    const { done, value } = await errReader.read();
    if (done) break;
    const text = decoder.decode(value, { stream: true });
    if (text.trim()) console.error("[stderr]", text);
  }
})();

// 发送 initialize
const initMsg = JSON.stringify({
  jsonrpc: "2.0",
  id: 1,
  method: "initialize",
  params: {
    protocolVersion: "2024-11-05",
    capabilities: {},
    clientInfo: { name: "test", version: "1.0" },
  },
});
proc.stdin.write(initMsg + "\n");

// 读 stdout
const outReader = proc.stdout.getReader();
let buf = "";
const timeout = setTimeout(() => {
  console.error("TIMEOUT: no initialize response after 15s");
  proc.kill();
  process.exit(1);
}, 15000);

while (true) {
  const { done, value } = await outReader.read();
  if (done) {
    console.error("stdout closed (process exited)");
    break;
  }
  buf += decoder.decode(value, { stream: true });
  const idx = buf.indexOf("\n");
  if (idx !== -1) {
    const line = buf.slice(0, idx).trim();
    console.log("[stdout]", line.slice(0, 500));
    clearTimeout(timeout);
    // 发送 listTools
    proc.stdin.write(
      JSON.stringify({ jsonrpc: "2.0", id: 2, method: "tools/list", params: {} }) + "\n",
    );
    break;
  }
}

// 读 listTools 响应
buf = "";
while (true) {
  const { done, value } = await outReader.read();
  if (done) break;
  buf += decoder.decode(value, { stream: true });
  const idx = buf.indexOf("\n");
  if (idx !== -1) {
    const line = buf.slice(0, idx).trim();
    try {
      const msg = JSON.parse(line);
      if (msg.result?.tools) {
        console.log(`tools/list: ${msg.result.tools.length} tools`);
        for (const t of msg.result.tools) console.log(`  - ${t.name}`);
      }
    } catch {}
    break;
  }
}
proc.kill();
process.exit(0);
