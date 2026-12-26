/**
 * CI 检查：agent.ts 行数棘轮制（只许下调不许回升）。
 *
 * 指令 E13：棘轮制——当前 4874 行，只许下调不许回升。
 * 与之前版本的唯一区别：基线值存在文件里（而非硬编码），
 * 每次 CI 跑完后如果行数下降了，自动更新基线（棘轮向前）。
 * 行数上升则失败。
 *
 * 跑法：bun run scripts/check-agent-ts-lines.ts
 * 退出码：0 = 通过，1 = 超过基线。
 */
import { readFileSync, existsSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const AGENT_TS = join(import.meta.dir, "..", "src", "bun", "agent.ts");
const RATCHET_FILE = join(import.meta.dir, "..", "src", "bun", "agent-ts-ratchet.json");

interface RatchetRecord {
  lineCount: number;
  updatedAt: string;
}

if (!existsSync(AGENT_TS)) {
  console.error(`✗ agent.ts not found at ${AGENT_TS}`);
  process.exit(1);
}

const content = readFileSync(AGENT_TS, "utf8");
const lines = content.split("\n").length;

// 读取棘轮基线
let ratchet: RatchetRecord;
if (existsSync(RATCHET_FILE)) {
  ratchet = JSON.parse(readFileSync(RATCHET_FILE, "utf8"));
} else {
  // 首次运行：用当前行数作为初始基线
  ratchet = { lineCount: lines, updatedAt: new Date().toISOString() };
  writeFileSync(RATCHET_FILE, JSON.stringify(ratchet, null, 2));
  console.log(`✓ agent.ts: ${lines} lines (initial ratchet set)`);
  process.exit(0);
}

if (lines > ratchet.lineCount) {
  console.error(
    `✗ agent.ts has ${lines} lines, exceeds ratchet baseline of ${ratchet.lineCount} (by ${lines - ratchet.lineCount}).`,
  );
  console.error("  All new logic must go in independent modules + hooks, not inline in agent.ts.");
  console.error("  If this increase is intentional, review and update the ratchet file manually.");
  process.exit(1);
}

// 棘轮向前：行数下降了，更新基线
if (lines < ratchet.lineCount) {
  ratchet = { lineCount: lines, updatedAt: new Date().toISOString() };
  writeFileSync(RATCHET_FILE, JSON.stringify(ratchet, null, 2));
  console.log(
    `✓ agent.ts: ${lines} lines (ratchet updated from ${ratchet.lineCount} → ${lines}, improved!)`,
  );
} else {
  console.log(`✓ agent.ts: ${lines} lines (ratchet ${ratchet.lineCount}, OK)`);
}
