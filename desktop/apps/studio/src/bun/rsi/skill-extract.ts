/**
 * 技能提炼：高分轨迹（评分 >= 4 且步骤 >= 2）沉淀为可复用技能（no_raise）。
 * 持久化走 store.saveJson/loadJson，文件名为 skills.json。
 */
import { resolve } from "node:path";
import { loadJson, saveJson } from "./store";
import { isRecord, uid } from "./util";

interface SkillRecord {
  name: string;
  content: string;
  support: number;
}

export class SkillFactory {
  private readonly file: string;

  constructor(dataDir?: string) {
    // saveJson/loadJson 以 dataDir 为基准；绝对路径会直接命中该目录。
    this.file = typeof dataDir === "string" && dataDir
      ? resolve(dataDir, "skills.json")
      : "skills.json";
  }

  /** 从一次执行轨迹提炼技能；条件不足返回 ok:false + reason。 */
  extract(trace: { intent: string; steps: string[]; rating: number }): {
    ok: boolean;
    skill?: { name: string; content: string };
    reason?: string;
  } {
    if (!trace || typeof trace !== "object") return { ok: false, reason: "无效轨迹" };
    const rating = typeof trace.rating === "number" && Number.isFinite(trace.rating)
      ? trace.rating : 0;
    const steps = Array.isArray(trace.steps)
      ? trace.steps.filter((s: unknown): s is string => typeof s === "string" && !!s.trim())
      : [];
    if (rating < 4) return { ok: false, reason: `评分 ${rating} < 4，不提炼` };
    if (steps.length < 2) return { ok: false, reason: `步骤 ${steps.length} < 2，不提炼` };
    const intent = typeof trace.intent === "string" && trace.intent.trim()
      ? trace.intent.trim() : "通用任务";
    const name = this.nameFor(intent);
    const content = [
      `# ${intent}`,
      "",
      ...steps.map((step, i) => `${i + 1}. ${step.trim()}`),
      "",
      `> 提炼自评分 ${rating} 的成功轨迹；命中次数见 support。`,
    ].join("\n");
    const skills = this.load();
    const index = skills.findIndex((s) => s.name === name);
    const prior = index >= 0 ? skills[index] : undefined;
    if (prior) skills[index] = { name, content, support: prior.support + 1 };
    else skills.push({ name, content, support: 1 });
    if (!saveJson(this.file, skills)) return { ok: false, reason: "技能落盘失败" };
    return { ok: true, skill: { name, content } };
  }

  /** 已沉淀技能列表（按落盘顺序）。 */
  list(): Array<{ name: string; content: string; support: number }> {
    return this.load().map((s) => ({ name: s.name, content: s.content, support: s.support }));
  }

  private load(): SkillRecord[] {
    const raw = loadJson<unknown>(this.file);
    if (!Array.isArray(raw)) return [];
    const rows: unknown[] = raw as unknown[];
    const out: SkillRecord[] = [];
    for (const item of rows) {
      if (!isRecord(item)) continue;
      const name = typeof item["name"] === "string" ? item["name"] : "";
      const content = typeof item["content"] === "string" ? item["content"] : "";
      const stored = item["support"];
      const support = typeof stored === "number" && Number.isFinite(stored)
        ? Math.max(0, Math.floor(stored)) : 1;
      if (!name) continue;
      out.push({ name, content, support });
    }
    return out;
  }

  private nameFor(intent: string): string {
    const slug = intent.toLowerCase()
      .replace(/[^\p{L}\p{N}]+/gu, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 40);
    return `skill-${slug || uid("").slice(0, 8)}`;
  }
}
