/**
 * 一次性清理：把被「用户画像」注入前缀污染的会话标题还原成真实首问。
 *
 * 背景：orchestrateTurn 曾把画像（固定以 `# 用户画像` 开头）拼到首条用户消息
 * 前面落库，autoTitleFromFirstMessage 拿注入后的内容命名 → 所有会话标题都是
 * 「# 用户画像 ## 当前…」。代码侧已修（agent.ts 用 titleSource / strip 剥离），
 * 本脚本只处理存量数据。
 *
 * 用法（在 apps/studio 下）：
 *   bun scripts/fix-profile-titles.ts                    # dry-run，只打印将改什么
 *   bun scripts/fix-profile-titles.ts --apply            # 真正写库
 *   bun scripts/fix-profile-titles.ts --db <路径>        # 指定 db（默认自动探测 stable 通道）
 *
 * 规则：
 * - 只动 title 含「用户画像」的会话；每个会话取首条 user 消息，剥离画像前缀
 *   后按 titleFromMessage 同款规则（压平空白、24 字截断）重命名。
 * - 剥离后拿不到真实首问（消息也不存在/为空）→ 重置为「新任务」，下次发消息
 *   会走自动命名兜底。
 * - 单事务写库，改动前后都打印，可核对。
 */
import { Database } from "bun:sqlite";
import { existsSync } from "fs";
import { join } from "path";

const TITLE_MAX = 24; // 与 chat.ts CONVERSATION_TITLE_MAX 保持一致

const args = process.argv.slice(2);
const apply = args.includes("--apply");
const dbIdx = args.indexOf("--db");
const explicitDb = dbIdx >= 0 ? args[dbIdx + 1] : undefined;

function titleFromMessage(content: string): string {
  const flat = content.replace(/\s+/g, " ").trim();
  if (!flat) return "";
  return flat.length > TITLE_MAX ? `${flat.slice(0, TITLE_MAX)}…` : flat;
}

/** 与 agent-user-profile.ts stripInjectedProfilePrefix 同一正则（脚本独立于 src，避免拉起 db 模块）。 */
function stripProfilePrefix(content: string): string {
  const m = /^\s*# 用户画像\s*\n([\s\S]*?)\n-{3,}\s*\n/.exec(content);
  return m ? content.slice(m[0].length) : content;
}

function resolveDb(): string {
  if (explicitDb) {
    if (!existsSync(explicitDb)) throw new Error(`--db 不存在: ${explicitDb}`);
    return explicitDb;
  }
  const base = join(process.env.LOCALAPPDATA ?? "", "com.xze.yanzhitidesk");
  for (const ch of ["stable", "dev"]) {
    const p = join(base, ch, "yanzhiti-desk.db");
    if (existsSync(p)) return p;
  }
  throw new Error(`找不到 yanzhiti-desk.db（${base} 下 stable/dev 都没有），用 --db 显式指定`);
}

const dbPath = resolveDb();
console.log(`DB: ${dbPath}  模式: ${apply ? "APPLY（写库）" : "dry-run（只看不改）"}`);
const db = new Database(dbPath);
db.exec("BEGIN");

type Row = { id: number; title: string };
const dirty = db
  .query<Row, [string]>("SELECT id, title FROM conversations WHERE title LIKE ? ORDER BY id")
  .all("%用户画像%");

console.log(`命中 ${dirty.length} 个被画像前缀污染的会话标题\n`);

const getFirstUserMessage = db.query<{ content: string | null }, [number]>(
  "SELECT content FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY id LIMIT 1",
);

const fixTitle = db.prepare("UPDATE conversations SET title = ? WHERE id = ?");
let changed = 0;

for (const row of dirty) {
  const raw = (getFirstUserMessage.get(row.id)?.content ?? "").toString();
  const real = titleFromMessage(stripProfilePrefix(raw));
  const next = real || "新任务";
  const mark = next === row.title ? "不动" : "改";
  console.log(`  [${mark}] #${row.id}  ${JSON.stringify(row.title)} -> ${JSON.stringify(next)}`);
  if (next !== row.title) {
    fixTitle.run(next, row.id);
    changed++;
  }
}

if (apply) {
  db.exec("COMMIT");
  console.log(`\n完成：${changed}/${dirty.length} 个标题已更新（事务已提交）。`);
} else {
  db.exec("ROLLBACK");
  console.log(
    `\ndry-run 结束：将更新 ${changed}/${dirty.length} 个标题。确认无误后加 --apply 执行。`,
  );
}
db.close();
