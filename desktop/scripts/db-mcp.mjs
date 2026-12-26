import { Database } from "bun:sqlite";
import { resolveDbPath } from "./lib/yanzhiti-paths.mjs";

const DB = process.argv[3] ?? resolveDbPath();
if (!DB) {
  console.error(
    "找不到 yanzhiti-desk.db。请先用过一次应用，或用 YANZHITI_DB_PATH / " +
      "YANZHITI_DATA_DIR 显式指定（也可作为第三个参数传入）。",
  );
  process.exit(1);
}
console.log(`>>> db: ${DB}`);
const action = process.argv[2] ?? "list";

const db = new Database(DB);

// stdio MCP 服务器在 Windows 上要经 cmd /c 找 .cmd 垫片，unix 上直接跑可执行文件
const isWin = process.platform === "win32";
const reaCommand = isWin ? "cmd" : "rea-agents";
const reaArgs = isWin ? ["/c", "rea-agents", "--mcp"] : ["--mcp"];

if (action === "list") {
  const rows = db
    .query("SELECT id, name, type, command, args, url, enabled FROM mcp_servers")
    .all();
  console.log(JSON.stringify(rows, null, 2));
} else if (action === "insert-rea") {
  db.run(
    `INSERT OR REPLACE INTO mcp_servers (name, type, command, args, enabled) VALUES (?, ?, ?, ?, 1)`,
    ["rea", "stdio", reaCommand, JSON.stringify(reaArgs)],
  );
  const rows = db.query("SELECT id, name, type, command, args, enabled FROM mcp_servers").all();
  console.log("Inserted. Current servers:", JSON.stringify(rows, null, 2));
} else if (action === "delete-rea") {
  db.run("DELETE FROM mcp_servers WHERE name = ?", ["rea"]);
  console.log("Deleted rea.");
} else if (action === "settings") {
  const rows = db
    .query(
      "SELECT key, value FROM settings WHERE key LIKE '%model%' OR key LIKE '%api%' OR key LIKE '%provider%' OR key LIKE '%llm%' OR key LIKE '%context%' OR key LIKE '%token%'",
    )
    .all();
  for (const r of rows) {
    const v = r.value?.length > 300 ? r.value.slice(0, 300) + "..." : r.value;
    console.log(`${r.key} = ${v}`);
  }
} else if (action === "all-settings") {
  const rows = db.query("SELECT key, value FROM settings").all();
  for (const r of rows) {
    const v = r.value?.length > 200 ? r.value.slice(0, 200) + "..." : r.value;
    console.log(`${r.key} = ${v}`);
  }
} else if (action === "tables") {
  const rows = db.query("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").all();
  console.log(rows.map((r) => r.name).join("\n"));
} else if (action === "conversations") {
  try {
    const rows = db
      .query("SELECT id, title, workspace, created_at FROM conversations ORDER BY id")
      .all();
    console.log(JSON.stringify(rows, null, 2));
  } catch (e) {
    console.log("ERR:", e.message);
  }
}

db.close();
