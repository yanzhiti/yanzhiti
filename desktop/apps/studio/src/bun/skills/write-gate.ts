/**
 * 技能文件写入门 —— Agent 改写 SKILL.md / 技能文本文件前的内容级管线。
 *
 * 为什么存在：`writeSkillFile` 的既有防线全是边界级（路径越界 / 容量上限 /
 * 后缀白名单 / .bak 备份），**内容级没有任何检查** —— LLM 把 35 行的技能
 * 写成 4 行的残骸、删掉整个章节、改掉 frontmatter 的 name，都会畅通无阻地
 * 落盘。判据设计翻译自 YANZHITI07 `source_evolution.py` 的 12 层验证门中
 * 对文本文件适用的子集（门 3.5 内容保全 / 门 3.7 函数体完整性 → 章节非空 /
 * 门 3.9 结构退化 → 结构符号丢失），每道门都有真实事故原型。
 *
 * 门清单（按执行顺序，任一失败即拒绝）：
 * - G1 适用性：新建文件（无原文）跳过内容门 —— 没有可比的 before；
 *   非 SKILL.md 的文本文件只走 G4 体量门
 * - G2 frontmatter 完整（SKILL.md）：原文有 frontmatter 则新文必须有且
 *   配对完整；原 frontmatter 的键一个不许丢；**name 字段冻结** —— 改名
 *   会破坏目录身份、hash 与注册一致性（等同 YANZHITI07 的自修改红线）
 * - G3 章节保全（SKILL.md）：原有的 `#`/`##` 章节（结构符号）一个不许丢
 *   —— 改名即删除，改进应该增补而非拆房；原有含实质内容的章节不许被
 *   掏成空壳（对应 a63acea「parse() 被掏空仍编译通过」事故）
 * - G4 体量保全（全部文本）：非空行数缩水不得超过 40% —— 对应 YANZHITI07
 *   poll_rsi.py 35 行被截断重写成 4 行、ast.parse 合法却「进化成功」的事故
 *
 * 本模块是**纯函数、零 IO**：判定与写入解耦，测试可以直接喂数据；
 * 接入点在 `writeSkillFile`（读原文 → 过门 → REJECT 拒写 + 留审计）。
 * P1a 有意不做自动回滚 —— .bak 备份与技能中心 git 已是现成的回滚通道，
 * REJECT 时根本不落盘，无需回滚。
 */

/** 体量保全阈值：新文件非空行数 < 原文件 × SHRINK_FLOOR 即拒绝。 */
const SHRINK_FLOOR = 0.6;

/** 单个门判定结果。 */
export interface GateCheck {
  gate: string;
  ok: boolean;
  reason?: string;
}

export interface SkillWriteGateResult {
  ok: boolean;
  /** 拒绝原因清单（按命中的门顺序）；通过时为空。 */
  reasons: string[];
  checks: GateCheck[];
  stats: {
    beforeLines: number | null;
    afterLines: number;
    beforeSections: number | null;
    afterSections: number;
  };
}

// ── 轻量解析（与 metadata.ts 的手写 frontmatter 解析同一约定，不引入 yaml 依赖）──

/** 提取 frontmatter 的原始键集合与 name 值；无 frontmatter 返回 null。 */
function parseFrontmatter(
  content: string,
): { keys: string[]; name: string | null; closed: boolean } | null {
  const lines = content.split(/\r?\n/);
  if (lines[0]?.trim() !== "---") return null;
  const keys: string[] = [];
  let name: string | null = null;
  let closed = false;
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i] ?? "";
    if (line.trim() === "---") {
      closed = true;
      break;
    }
    const m = line.match(/^([A-Za-z_-]+):/);
    if (m) {
      const key = (m[1] ?? "").toLowerCase();
      keys.push(key);
      if (key === "name") {
        const value = line.slice(line.indexOf(":") + 1).trim();
        name = value.replace(/^["']|["']$/g, "") || null;
      }
    }
  }
  return closed ? { keys, name, closed: true } : { keys, name, closed: false };
}

/** 文档的结构符号：一级与二级标题行（去掉 # 与空白的原文）。 */
function sections(content: string): Map<string, string[]> {
  const map = new Map<string, string[]>();
  let current: string | null = null;
  for (const line of content.split(/\r?\n/)) {
    const heading = line.match(/^(#{1,2})\s+(.+?)\s*#*\s*$/);
    if (heading) {
      current = (heading[2] ?? "").trim().toLowerCase();
      if (!map.has(current)) map.set(current, []);
      continue;
    }
    if (current !== null && line.trim().length > 0) {
      map.get(current)!.push(line.trim());
    }
  }
  return map;
}

/** 非空行计数。 */
function nonEmptyLines(content: string): number {
  return content.split(/\r?\n/).filter((l) => l.trim().length > 0).length;
}

/**
 * 占位行模式：掏空事故不会留真空，而是把实质指引换成这类占位符。
 * （待补充）/ TODO / … / 纯标点分隔线等 —— 配合长度门槛一起判。
 */
const PLACEHOLDER_LINE =
  /^(（[^）]{0,12}）|\([^)]{0,12}\)|todo|待补充|待定|待完善|待重写|占位|\.{3,}|…|[-=_—\s]*)$/i;

/** 实质内容行：足够长且不是占位符 —— 「章节还在但只剩一句话」也算保住了。 */
function substantive(body: string[]): string[] {
  return body.filter((l) => l.length >= 6 && !PLACEHOLDER_LINE.test(l));
}

const isSkillMd = (targetRel: string) => targetRel.toLowerCase() === "skill.md";

// ── 门管线 ──────────────────────────────────────────────────────────

/**
 * 技能文件写入门。
 *
 * `beforeContent === null` 表示新建文件（目录里还没有这个文件），内容门
 * 全部跳过 —— 改进式写回（Agent 对既有技能的改写）才是本管线要拦的场景。
 */
export function gateSkillWrite(args: {
  targetRel: string;
  beforeContent: string | null;
  afterContent: string;
}): SkillWriteGateResult {
  const { targetRel, beforeContent, afterContent } = args;
  const checks: GateCheck[] = [];
  const push = (gate: string, ok: boolean, reason?: string) => checks.push({ gate, ok, reason });

  const skillMd = isSkillMd(targetRel);
  const beforeSections = beforeContent !== null ? sections(beforeContent) : null;
  const afterSections = sections(afterContent);
  const beforeLines = beforeContent !== null ? nonEmptyLines(beforeContent) : null;
  const afterLines = nonEmptyLines(afterContent);

  // G1 适用性：新建文件没有 before，内容门无从谈起
  if (beforeContent === null) {
    push("G1-applicability", true);
    return {
      ok: true,
      reasons: [],
      checks,
      stats: {
        beforeLines: null,
        afterLines,
        beforeSections: null,
        afterSections: afterSections.size,
      },
    };
  }

  // ── G2 frontmatter 完整（SKILL.md 专用）──
  if (skillMd) {
    const beforeFm = parseFrontmatter(beforeContent);
    const afterFm = parseFrontmatter(afterContent);

    if (beforeFm !== null) {
      if (!afterFm || !afterFm.closed) {
        push("G2-frontmatter", false, "原文有 frontmatter，新内容缺失或未正确闭合（--- 配对）");
      } else {
        const lostKeys = beforeFm.keys.filter((k) => !afterFm.keys.includes(k));
        if (lostKeys.length > 0) {
          push("G2-frontmatter", false, `frontmatter 键丢失：${lostKeys.join(", ")}`);
        } else {
          push("G2-frontmatter", true);
        }
        // name 冻结：改名破坏目录身份 / hash / 注册一致性
        if (afterFm && beforeFm.name !== null && afterFm.name !== beforeFm.name) {
          push(
            "G2-frontmatter-name-frozen",
            false,
            `frontmatter 的 name 不许改（"${beforeFm.name}" → "${afterFm.name}"）：技能改名会让目录身份与注册记录脱钩`,
          );
        }
      }
    } else {
      push("G2-frontmatter", true);
    }
  }

  // ── G3 章节保全（SKILL.md 专用）──
  if (skillMd && beforeSections !== null) {
    const lostSections: string[] = [];
    const hollowed: string[] = [];
    for (const [name, beforeBody] of beforeSections) {
      const afterBody = afterSections.get(name);
      if (afterBody === undefined) {
        lostSections.push(name);
        continue;
      }
      // 章节非空化：原文有实质内容（占位符除外）的章节不许被掏成占位壳
      if (substantive(beforeBody).length > 0 && substantive(afterBody).length === 0) {
        hollowed.push(name);
      }
    }
    if (lostSections.length > 0) {
      push(
        "G3-sections-preserved",
        false,
        `章节凭空消失（${lostSections.length}）：${lostSections.slice(0, 5).join("、")}${lostSections.length > 5 ? " 等" : ""}`,
      );
    } else {
      push("G3-sections-preserved", true);
    }
    if (hollowed.length > 0) {
      push(
        "G3-sections-non-hollow",
        false,
        `章节被掏成空壳（${hollowed.length}）：${hollowed.slice(0, 5).join("、")}${hollowed.length > 5 ? " 等" : ""}`,
      );
    } else {
      push("G3-sections-non-hollow", true);
    }
  }

  // ── G4 体量保全（全部文本文件）──
  if (beforeLines !== null && beforeLines > 0) {
    const ratio = afterLines / beforeLines;
    if (ratio < SHRINK_FLOOR) {
      push(
        "G4-volume-preserved",
        false,
        `非空行数 ${beforeLines} → ${afterLines}（缩水 ${Math.round((1 - ratio) * 100)}%，超过 ${Math.round((1 - SHRINK_FLOOR) * 100)}% 上限）——疑似输出截断或整文件残骸化`,
      );
    } else {
      push("G4-volume-preserved", true);
    }
  } else {
    push("G4-volume-preserved", true);
  }

  const reasons = checks.filter((c) => !c.ok).map((c) => `[${c.gate}] ${c.reason}`);
  return {
    ok: reasons.length === 0,
    reasons,
    checks,
    stats: {
      beforeLines,
      afterLines,
      beforeSections: beforeSections?.size ?? null,
      afterSections: afterSections.size,
    },
  };
}
