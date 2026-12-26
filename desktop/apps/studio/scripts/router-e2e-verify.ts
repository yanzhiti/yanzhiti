process.env.YANZHITI_DATA_DIR = "C:/Users/LML/AppData/Local/com.xze.yanzhitidesk05/dev";
process.env.YANZHITI_DB_PATH =
  "C:/Users/LML/AppData/Local/com.xze.yanzhitidesk05/dev/yanzhiti-desk.db";
export {};
const { classifyToolChoice, getRouterServerStatus } = await import("../src/bun/agent-router");
const r = await classifyToolChoice({
  task: "I was charged twice for my subscription this month.",
  mode: "agent",
  tools: [
    { name: "read_file", description: "Read a text file from disk." },
    { name: "grep", description: "Search file contents with a regular expression." },
    { name: "bash", description: "Run a shell command in the workspace." },
    { name: "web_search", description: "Search the web for information." },
  ],
});
console.log("result:", JSON.stringify(r, null, 1));
console.log("server:", JSON.stringify(getRouterServerStatus()));
process.exit(0);
