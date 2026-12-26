// skills.sh 市场：榜单（HTML 解析）+ 搜索（JSON API）+ 结果缓存。
import type { SkillsShSkill, SkillsLeaderboard } from "../../shared/skills";
import { getCache, getStaleCache, setCache } from "./store";

const BASE = "https://skills.sh";
const UA = "yanzhiti-desk-skills";
const TIMEOUT_MS = 15_000;
const LEADERBOARD_TTL = 5 * 60 * 1000;

async function fetchWithTimeout(url: string): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    return await fetch(url, {
      headers: { "User-Agent": UA, Accept: "text/html,application/json" },
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

/** 还原 Next.js App Router 的 RSC flight payload；大数组可能分多次 push，拼接后再解析。 */
function extractFlightText(html: string): string {
  const chunks: string[] = [];
  // payload 是 JSON 字符串字面量：self.__next_f.push([1,"..."])。
  const re = /self\.__next_f\.push\(\s*\[\s*1\s*,\s*("(?:\\.|[^"\\])*")\s*\]\s*\)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(html))) {
    try {
      const decoded = JSON.parse(m[1] ?? "");
      if (typeof decoded === "string") chunks.push(decoded);
    } catch {
      // 个别 chunk 解析失败不影响其余内容。
    }
  }
  return chunks.join("");
}

/** 从 start 处的 '[' 开始提取完整 JSON 数组，兼容嵌套对象与字符串内的转义引号。 */
function extractJsonArrayAt(text: string, start: number): string | null {
  if (text[start] !== "[") return null;
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (let i = start; i < text.length; i++) {
    const ch = text[i]!;
    if (inString) {
      if (escaped) escaped = false;
      else if (ch === "\\") escaped = true;
      else if (ch === '"') inString = false;
      continue;
    }
    if (ch === '"') inString = true;
    else if (ch === "[") depth++;
    else if (ch === "]") {
      depth--;
      if (depth === 0) return text.slice(start, i + 1);
    }
  }
  return null;
}

/**
 * 解析 skills.sh 榜单页：
 * 1. 旧 Pages Router 的 __NEXT_DATA__；
 * 2. 现行 App Router 的 RSC flight payload（initialSkills 数组）；
 * 3. 页面内嵌 JSON 的正则兜底（字段顺序任意、installs 可缺失）。
 */
export function parseLeaderboardHtml(html: string): SkillsShSkill[] {
  const out: SkillsShSkill[] = [];
  const seen = new Set<string>();
  const push = (s: SkillsShSkill) => {
    if (!s?.id || seen.has(s.id)) return;
    if (!s.source || !s.skillId) return;
    seen.add(s.id);
    out.push({
      id: s.id,
      skillId: s.skillId,
      name: s.name || s.skillId,
      source: s.source,
      installs: Number(s.installs) || 0,
    });
  };
  const addItems = (items: unknown): boolean => {
    if (!Array.isArray(items)) return false;
    const before = out.length;
    for (const it of items) {
      const s = normalizeSkillsshItem(it);
      if (s) push(s);
    }
    return out.length > before;
  };

  const nextData = html.match(
    /<script id="__NEXT_DATA__" type="application\/json">(.*?)<\/script>/s,
  );
  if (nextData) {
    try {
      const json = JSON.parse(nextData[1] ?? "");
      if (
        addItems(
          json?.props?.pageProps?.initialSkills?.skills?.items ??
            json?.props?.pageProps?.skills?.items ??
            json?.props?.pageProps?.initialSkills?.items,
        )
      ) {
        return out;
      }
    } catch {}
  }

  const flight = extractFlightText(html);
  if (flight) {
    const marker = /"initialSkills"\s*:\s*\[/g;
    let markerMatch: RegExpExecArray | null;
    while ((markerMatch = marker.exec(flight))) {
      const arr = extractJsonArrayAt(flight, markerMatch.index + markerMatch[0].length - 1);
      if (!arr) continue;
      try {
        if (addItems(JSON.parse(arr))) return out;
      } catch {}
    }
  }

  const haystack = `${html}\n${flight}`;
  const re = /\{[^{}]*?"(?:skillId|skill_id)"\s*:\s*"((?:[^"\\]|\\.)*)"[^{}]*\}/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(haystack))) {
    const skillId = m[1] ?? "";
    const source = /"source"\s*:\s*"((?:[^"\\]|\\.)*)"/.exec(m[0])?.[1] ?? "";
    if (!source || !skillId) continue;
    push({
      id: `${source}/${skillId}`,
      skillId,
      name: /"name"\s*:\s*"((?:[^"\\]|\\.)*)"/.exec(m[0])?.[1] ?? skillId,
      source,
      installs: Number(/"installs"\s*:\s*(\d+)/.exec(m[0])?.[1] ?? 0) || 0,
    });
  }
  return out;
}

function normalizeSkillsshItem(it: any): SkillsShSkill | null {
  if (!it || typeof it !== "object") return null;
  const source = it.source ?? it.repo ?? it.owner_repo;
  const skillId = it.skillId ?? it.skill_id ?? it.slug ?? it.name;
  if (typeof source !== "string" || typeof skillId !== "string") return null;
  return {
    id: it.id && typeof it.id === "string" ? it.id : `${source}/${skillId}`,
    skillId,
    name: typeof it.name === "string" ? it.name : skillId,
    source,
    installs: Number(it.installs ?? it.install_count ?? 0) || 0,
  };
}

/** 拉取榜单（alltime / trending / hot），5 分钟缓存；远端失败时退回上次成功的数据。 */
export async function fetchLeaderboard(board: SkillsLeaderboard): Promise<SkillsShSkill[]> {
  const key = `leaderboard_${board}`;
  const cached = getCache<SkillsShSkill[]>(key, LEADERBOARD_TTL);
  if (cached) return cached;
  const url = board === "alltime" ? `${BASE}/` : `${BASE}/${board}`;
  try {
    const res = await fetchWithTimeout(url);
    if (!res.ok) throw new Error(`skills.sh ${board} HTTP ${res.status}`);
    const html = await res.text();
    const items = parseLeaderboardHtml(html);
    if (items.length === 0) throw new Error("skills.sh parse empty");
    setCache(key, items);
    return items;
  } catch (error) {
    const stale = getStaleCache<SkillsShSkill[]>(key);
    if (stale?.length) return stale;
    throw error;
  }
}

/** 搜索（JSON API，limit 默认 60、上限 300）。 */
export async function searchSkillssh(query: string, limit = 60): Promise<SkillsShSkill[]> {
  const q = query.trim();
  if (!q) return [];
  const effective = Math.min(Math.max(1, limit), 300);
  const res = await fetchWithTimeout(
    `${BASE}/api/search?q=${encodeURIComponent(q)}&limit=${effective}`,
  );
  if (!res.ok) throw new Error(`skills.sh search HTTP ${res.status}`);
  const json = await res.json();
  const items: unknown[] = Array.isArray(json) ? json : (json?.skills ?? []);
  const out: SkillsShSkill[] = [];
  for (const it of items) {
    const s = normalizeSkillsshItem(it);
    if (s) out.push(s);
  }
  return out;
}
