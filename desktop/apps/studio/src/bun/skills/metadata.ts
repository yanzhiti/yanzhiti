// Skills 元数据：SKILL.md frontmatter 解析、目录内容哈希、名称清洗。
import { createHash } from "crypto";
import { readdirSync, readFileSync, statSync, existsSync } from "fs";
import { join } from "path";

export interface SkillMeta {
  name: string | null;
  description: string | null;
  /** frontmatter 里的可选 license 字段（SPDX 标识或许可证名）；未写为 null。 */
  license: string | null;
}

/** 技能目录标记文件（大小写敏感，与 skills-manager 一致）。 */
const SKILL_DIR_MARKERS = ["SKILL.md", "skill.md"];

export function findSkillMarker(dir: string): string | null {
  for (const marker of SKILL_DIR_MARKERS) {
    if (existsSync(join(dir, marker)) && statSync(join(dir, marker)).isFile()) return marker;
  }
  return null;
}

/** 目录是否是一个 skill（含 SKILL.md / skill.md）。 */
export function isSkillDir(dir: string): boolean {
  return findSkillMarker(dir) !== null;
}

/**
 * 解析 SKILL.md 的 YAML frontmatter，提取 name / description / license。
 * 手写解析避免引入 yaml 依赖：name 单行取值；description 支持折叠多行（缩进续行）。
 *
 * license 是 agentskills.io 规范里的可选字段：只透传字符串（SPDX 标识或名称），
 * 不做法律判断 —— 是否可用由清单策展与用户自己把关。
 */
export function parseSkillMd(dir: string): SkillMeta {
  const marker = findSkillMarker(dir);
  if (!marker) return { name: null, description: null, license: null };
  let text: string;
  try {
    text = readFileSync(join(dir, marker), "utf8");
  } catch {
    return { name: null, description: null, license: null };
  }
  const lines = text.split(/\r?\n/);
  if (lines[0]?.trim() !== "---") return { name: null, description: null, license: null };

  let name: string | null = null;
  let description: string | null = null;
  let license: string | null = null;
  let current: "name" | "description" | "license" | null = null;
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i] ?? "";
    if (line.trim() === "---") break;
    const keyMatch = line.match(/^([A-Za-z_-]+):\s*(.*)$/);
    if (keyMatch) {
      const key = (keyMatch[1] ?? "").toLowerCase();
      const value = (keyMatch[2] ?? "").trim();
      if (key === "name") {
        name = stripYamlQuotes(value) || null;
        current = null;
      } else if (key === "description") {
        description = stripYamlQuotes(value) || null;
        current = "description";
      } else if (key === "license") {
        license = stripYamlQuotes(value) || null;
        current = null;
      } else {
        current = null;
      }
    } else if (current === "description" && line.startsWith("  ")) {
      // YAML 折叠续行：拼到 description。
      const seg = line.trim();
      if (seg && description !== null) description = `${description} ${seg}`.trim();
      else if (seg && description === null) description = seg;
    }
  }
  return { name, description, license };
}

/**
 * agentskills.io 规范校验（宽松策略）：返回问题列表而非硬拒绝 ——
 * 生态里有大量"字段格式不合规范但内容可用"的技能，导入一律放行，
 * 问题只做日志留痕与 UI 提示，让不规范技能在清单/更新链路上可见。
 *
 * 规范要点：name 必填、≤64 字符、建议 ^[a-z0-9]+(-[a-z0-9]+)*$；
 * description 必填、≤1024 字符（渐进披露的第一层就靠它做匹配）。
 */
export function skillSpecIssues(meta: Pick<SkillMeta, "name" | "description">): string[] {
  const issues: string[] = [];
  if (!meta.name || !meta.name.trim()) {
    issues.push("name 缺失（agentskills.io 规范必填）");
  } else {
    if (meta.name.length > 64) issues.push(`name 超长（${meta.name.length} > 64 字符）`);
    if (!/^[a-z0-9]+(-[a-z0-9]+)*$/.test(meta.name)) {
      issues.push(`name 不符合规范格式（建议小写字母/数字/连字符）: ${meta.name.slice(0, 40)}`);
    }
  }
  if (!meta.description || !meta.description.trim()) {
    issues.push("description 缺失（渐进披露的匹配依据，必填）");
  } else if (meta.description.length > 1024) {
    issues.push(`description 超长（${meta.description.length} > 1024 字符）`);
  }
  return issues;
}

function stripYamlQuotes(v: string): string {
  if (
    (v.startsWith('"') && v.endsWith('"') && v.length >= 2) ||
    (v.startsWith("'") && v.endsWith("'") && v.length >= 2)
  ) {
    return v.slice(1, -1);
  }
  return v;
}

/** 名称转安全目录名：防路径穿越与 Windows 保留名。 */
export function sanitizeSkillName(raw: string): string {
  let name = raw.trim();
  // 去掉 YAML 引号与控制字符
  name = name.replace(/[\u0000-\u001f<>:"/\\|?*]/g, "-");
  name = name
    .replace(/\s+/g, "-")
    .replace(/^[.-]+/, "_")
    .replace(/[.-]+$/, "");
  if (!name || name === "." || name === "..") name = "unknown-skill";
  const reserved = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])$/i;
  if (reserved.test(name)) name = `_${name}`;
  return name.slice(0, 80);
}

/**
 * 目录内容哈希：相对路径 + 文件字节的 SHA-256 聚合（跳过 .git / .DS_Store）。
 * 用于 copy 同步是否过期的判断与项目五态比较。
 *
 * 缓存：每次调用先 stat 遍历取目录 mtime（开销约为全量读字节的 1/10），
 * 未变化则直接复用上次哈希；变化才重算。列表组装、连续 sync 判断等场景
 * 下避免反复读全部文件字节阻塞事件循环。
 */
const hashCache = new Map<string, { mtime: number; hash: string }>();
/** mtime 比对容差（仅防浮点/计数精度抖动；不设秒级容差，否则秒内修改会被误判为未变化）。 */
const MTIME_TOLERANCE_MS = 5;

export function hashSkillDir(dir: string): string {
  const mtime = dirMtimeMs(dir);
  const cached = hashCache.get(dir);
  if (cached && Math.abs(cached.mtime - mtime) <= MTIME_TOLERANCE_MS) return cached.hash;
  const hash = createHash("sha256");
  const files: string[] = [];
  const walk = (cur: string, prefix: string, depth: number) => {
    if (depth > 8) return;
    let entries;
    try {
      entries = readdirSync(cur, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries.sort((a, b) => (a.name < b.name ? -1 : 1))) {
      if (e.name === ".git" || e.name === ".DS_Store" || e.name === "Thumbs.db") continue;
      const rel = prefix ? `${prefix}/${e.name}` : e.name;
      if (e.isDirectory()) walk(join(cur, e.name), rel, depth + 1);
      else if (e.isFile()) files.push(rel);
    }
  };
  walk(dir, "", 0);
  for (const rel of files) {
    hash.update(rel);
    hash.update("\0");
    try {
      hash.update(readFileSync(join(dir, rel)));
    } catch {
      hash.update("<unreadable>");
    }
    hash.update("\0");
  }
  const digest = hash.digest("hex");
  if (hashCache.size > 256) hashCache.clear();
  hashCache.set(dir, { mtime, hash: digest });
  return digest;
}

/** 目录体积（字节）。 */
export function dirSizeBytes(dir: string): number {
  let total = 0;
  const walk = (cur: string) => {
    let entries;
    try {
      entries = readdirSync(cur, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) {
      if (e.name === ".git") continue;
      try {
        if (e.isDirectory()) walk(join(cur, e.name));
        else if (e.isFile()) total += statSync(join(cur, e.name)).size;
      } catch {}
    }
  };
  walk(dir);
  return total;
}

/** 目录 mtime（最新文件修改时间，1s 精度容差由调用方处理）。 */
export function dirMtimeMs(dir: string): number {
  let latest = 0;
  const walk = (cur: string) => {
    let entries;
    try {
      entries = readdirSync(cur, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) {
      if (e.name === ".git") continue;
      try {
        const st = statSync(join(cur, e.name));
        if (st.isDirectory()) walk(join(cur, e.name));
        latest = Math.max(latest, st.mtimeMs);
      } catch {}
    }
  };
  walk(dir);
  return latest;
}
