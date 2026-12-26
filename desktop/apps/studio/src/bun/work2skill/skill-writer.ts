/**
 * Work2Skill: 技能写入中央技能库。
 *
 * 中央技能库在 ~/.agents/skills/（与 YANZHITIDESK03 共享）。
 * 写入后两边的 Agent 都能通过 read_skill 读到。
 *
 * 安全：skillId 做严格校验（只允许 a-z0-9-），路径不能越界。
 */
import { existsSync, mkdirSync, writeFileSync, readFileSync, readdirSync } from "fs";
import { homedir } from "os";
import { join, resolve } from "path";
import { logEvent } from "../app-log";
import { getSetting } from "../db/settings";

/** 中央技能库根目录。 */
export function getCentralRepoDir(): string {
  const override = getSetting("SKILLS_CENTRAL_PATH").trim();
  if (override) {
    if (override.startsWith("~")) return join(homedir(), override.slice(2));
    return resolve(override);
  }
  return join(homedir(), ".agents", "skills");
}

/** 校验 skillId：只允许小写字母、数字、连字符。 */
export function validateSkillId(skillId: string): boolean {
  return /^[a-z0-9][a-z0-9-]*[a-z0-9]$|^[a-z0-9]$/.test(skillId);
}

/**
 * 将技能写入中央技能库。
 *
 * 目录结构：
 *   ~/.agents/skills/<skillId>/SKILL.md
 *
 * 如果已存在同名技能，覆盖（用户已批准 = 确认覆盖）。
 */
export function writeSkillToCentralRepo(
  skillId: string,
  skillName: string,
  content: string,
): { ok: boolean; error?: string } {
  // 校验 skillId
  if (!validateSkillId(skillId)) {
    return { ok: false, error: `无效的技能 ID: ${skillId}` };
  }

  const repoDir = getCentralRepoDir();
  const skillDir = join(repoDir, skillId);

  // 路径安全：确保 skillDir 在 repoDir 内
  const resolved = resolve(skillDir);
  const resolvedRepo = resolve(repoDir);
  if (!resolved.startsWith(resolvedRepo)) {
    return { ok: false, error: "路径越界" };
  }

  // 创建目录
  if (!existsSync(skillDir)) {
    mkdirSync(skillDir, { recursive: true });
  }

  // 写入 SKILL.md
  const filePath = join(skillDir, "SKILL.md");
  writeFileSync(filePath, content, "utf8");

  logEvent({
    source: "work2skill",
    event: "skill.written",
    message: `技能已写入中央库: ${skillId} → ${filePath}`,
  });

  return { ok: true };
}

/**
 * 读取中央技能库中的技能列表。
 */
export function listCentralSkills(): { id: string; name: string; path: string }[] {
  const repoDir = getCentralRepoDir();
  if (!existsSync(repoDir)) return [];

  const entries = readdirSync(repoDir, { withFileTypes: true });
  const skills: { id: string; name: string; path: string }[] = [];

  for (const entry of entries) {
    if (!entry.isDirectory()) continue;
    const skillMdPath = join(repoDir, entry.name, "SKILL.md");
    if (!existsSync(skillMdPath)) continue;

    let name = entry.name;
    try {
      const content = readFileSync(skillMdPath, "utf8");
      const titleMatch = content.match(/^#\s+(.+)$/m);
      if (titleMatch && titleMatch[1]) name = titleMatch[1];
    } catch {
      /* use dir name */
    }

    skills.push({ id: entry.name, name, path: skillMdPath });
  }

  return skills.sort((a: any, b: any) => a.name.localeCompare(b.name));
}
