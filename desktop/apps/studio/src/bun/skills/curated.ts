/**
 * 编辑精选技能清单：应用内置的策展目录，一键从上游 Git 仓库安装。
 *
 * 为什么是"清单 + 一键装"而不是把技能内容打进安装包：
 * 1. **许可证干净** —— 我们分发的只是一个指向公开仓库的引用（名称/路径/
 *    许可证标识），技能内容始终从上游拉取，不构成对第三方内容的再分发；
 * 2. **永远最新** —— 内置副本会随版本冻结，而清单装的永远是上游 HEAD；
 * 3. **更新链路免费** —— 装进来就是 sourceType="git" 的技能，
 *    checkSkillUpdate / updateSkill（ls-remote + 原子换目录）直接可用。
 *
 * 收录标准：仓库真实存在且活跃、许可证宽松（MIT / Apache-2.0）、
 * 对本地大模型 Agent 编码场景有实际价值、技能本身贴合 agentskills.io 规范。
 * 每条收录前用 GitHub API 核实过仓库与许可证（见 git 历史）。
 *
 * 安装复用 installer 的 installFromGitSubpath（sparse-checkout 只拉子目录），
 * 进度推送 / 取消与 skills.sh 安装同一套机制。
 */
import type { CuratedSkill } from "../../shared/skills";
import { curatedRepoUrl } from "../../shared/skills";
import { installFromGitSubpath } from "./installer";
import { listSkillRows } from "./store";

/** 上游仓库（owner/repo）：清单里所有条目的归属，只列已核实许可证的。 */
const REPO_SUPERPOWERS = "obra/superpowers";

type CuratedEntry = Omit<CuratedSkill, "installed">;

/**
 * 精选清单。subpath 是仓库内技能目录（安装时 sparse-checkout 的范围），
 * name 是装进中央库的默认技能名（用户可在 Git 导入里改名，这里保持上游原名）。
 */
const CURATED_ENTRIES: CuratedEntry[] = [
  {
    id: `${REPO_SUPERPOWERS}/skills/test-driven-development`,
    name: "test-driven-development",
    repo: REPO_SUPERPOWERS,
    subpath: "skills/test-driven-development",
    license: "MIT",
    description: "严格 TDD 循环：先写失败测试，最小实现，重构——与 verify 工具配合使用效果更佳。",
  },
  {
    id: `${REPO_SUPERPOWERS}/skills/systematic-debugging`,
    name: "systematic-debugging",
    repo: REPO_SUPERPOWERS,
    subpath: "skills/systematic-debugging",
    license: "MIT",
    description: "系统化调试方法：先收集证据、形成假设、逐个验证，反对盲改乱试。",
  },
  {
    id: `${REPO_SUPERPOWERS}/skills/verification-before-completion`,
    name: "verification-before-completion",
    repo: REPO_SUPERPOWERS,
    subpath: "skills/verification-before-completion",
    license: "MIT",
    description: "交付前强制自检：声称「完成」之前必须先跑通验证，杜绝「应该可以了」。",
  },
  {
    id: `${REPO_SUPERPOWERS}/skills/brainstorming`,
    name: "brainstorming",
    repo: REPO_SUPERPOWERS,
    subpath: "skills/brainstorming",
    license: "MIT",
    description: "先发散后收敛的头脑风暴流程：探索多个方案再动手，适合需求模糊的任务。",
  },
  {
    id: `${REPO_SUPERPOWERS}/skills/writing-plans`,
    name: "writing-plans",
    repo: REPO_SUPERPOWERS,
    subpath: "skills/writing-plans",
    license: "MIT",
    description: "把任务拆成可执行的分步计划（含验收标准），配合 Plan 模式使用。",
  },
  // ---- 中国专利（用户 2026-11-04 选型，GitHub 免费 SKILL）----
  {
    id: "handsomestWei/patent-disclosure-skill",
    name: "patent-disclosure-skill",
    repo: "handsomestWei/patent-disclosure-skill",
    subpath: ".",
    license: "MIT",
    description:
      "中国专利技能（12838★）：专利点挖掘、交底书编写（发明/实用/外观）、申请文件四件套、专利检索、文献解读、专利地图、审查答复，功能最全。",
  },
  {
    id: "PisenAILab/china-patent-figure-skill",
    name: "china-patent-figure-skill",
    repo: "PisenAILab/china-patent-figure-skill",
    subpath: ".",
    license: "MIT",
    description:
      "中国专利附图：从 3D 装配体（STEP）一步生成符合国知局形式要求的说明书附图，自动标号引线、13 项质检、PDF/Word/DXF 导出。",
  },
  {
    id: "dgjir/patent-search",
    name: "patent-search",
    repo: "dgjir/patent-search",
    subpath: ".",
    license: "MIT",
    description:
      "CNIPA 中国专利检索自动化：登录滑块验证码破解、多字段检索（发明人/申请人/申请号/公开号）、结果提取。",
  },

  // ---- 学术论文 PAPER（用户 2026-11-04 选型，GitHub 免费 SKILL）----
  // 独立论文搜索技能
  {
    id: "openags/paper-search-mcp/claude-code",
    name: "paper-search",
    repo: "openags/paper-search-mcp",
    subpath: "claude-code",
    license: "MIT",
    description:
      "多源学术论文搜索+下载（2984★）：arXiv / PubMed / Semantic Scholar / CrossRef / Google Scholar，MCP+CLI+Skill 一体。",
  },
  {
    id: "wp-a/nature-academic-search",
    name: "nature-academic-search",
    repo: "wp-a/nature-academic-search",
    subpath: ".",
    license: "MIT",
    description:
      "中文科研论文搜索（367★）：跨 CrossRef / arXiv / Semantic Scholar / PubMed，面向 Codex/Claude Code/DeepSeek 的 Skill+MCP。",
  },

  // K-Dense-AI/scientific-agent-skills（55982★, MIT）— 科学 Agent 技能库
  {
    id: "K-Dense-AI/scientific-agent-skills/skills/literature-review",
    name: "literature-review",
    repo: "K-Dense-AI/scientific-agent-skills",
    subpath: "skills/literature-review",
    license: "MIT",
    description: "文献综述（55982★）：系统性文献检索、筛选、信息提取、综述撰写。",
  },
  {
    id: "K-Dense-AI/scientific-agent-skills/skills/paper-lookup",
    name: "paper-lookup",
    repo: "K-Dense-AI/scientific-agent-skills",
    subpath: "skills/paper-lookup",
    license: "MIT",
    description: "论文检索（55982★）：按 DOI / 标题 / 作者快速查找论文元数据与全文。",
  },
  {
    id: "K-Dense-AI/scientific-agent-skills/skills/citation-management",
    name: "citation-management",
    repo: "K-Dense-AI/scientific-agent-skills",
    subpath: "skills/citation-management",
    license: "MIT",
    description: "引用管理（55982★）：插入/格式化/去重引用，支持 BibTeX / RIS / CSL-JSON。",
  },
  {
    id: "K-Dense-AI/scientific-agent-skills/skills/peer-review",
    name: "peer-review",
    repo: "K-Dense-AI/scientific-agent-skills",
    subpath: "skills/peer-review",
    license: "MIT",
    description: "同行评审（55982★）：模拟审稿人视角，提出方法/实验/写作层面的评审意见。",
  },
  {
    id: "K-Dense-AI/scientific-agent-skills/skills/research-lookup",
    name: "research-lookup",
    repo: "K-Dense-AI/scientific-agent-skills",
    subpath: "skills/research-lookup",
    license: "MIT",
    description: "研究检索（55982★）：跨数据库检索研究课题现状、团队、资助信息。",
  },
  {
    id: "K-Dense-AI/scientific-agent-skills/skills/scholar-evaluation",
    name: "scholar-evaluation",
    repo: "K-Dense-AI/scientific-agent-skills",
    subpath: "skills/scholar-evaluation",
    license: "MIT",
    description: "学者评估（55982★）：h-index / 引用数 / 产出趋势 / 学术影响力分析。",
  },
  {
    id: "K-Dense-AI/scientific-agent-skills/skills/scientific-writing",
    name: "scientific-writing",
    repo: "K-Dense-AI/scientific-agent-skills",
    subpath: "skills/scientific-writing",
    license: "MIT",
    description: "科学写作（55982★）：IMRaD 结构 / 摘要 / 引言 / 方法 / 结果 / 讨论规范撰写。",
  },
  // Yuan1z0825/nature-skills（52039★, Apache-2.0）— Nature 论文全流程技能集
  {
    id: "Yuan1z0825/nature-skills/skills/nature-academic-search",
    name: "nature-academic-search",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-academic-search",
    license: "Apache-2.0",
    description: "Nature 学术搜索（52039★）：跨多源检索学术论文，获取元数据与全文。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-reader",
    name: "nature-reader",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-reader",
    license: "Apache-2.0",
    description: "Nature 论文阅读（52039★）：解析 PDF 结构，提取摘要/方法/结果/结论，辅助精读。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-downloader",
    name: "nature-downloader",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-downloader",
    license: "Apache-2.0",
    description: "Nature 论文下载（52039★）：按 DOI/标题批量下载论文 PDF。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-citation",
    name: "nature-citation",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-citation",
    license: "Apache-2.0",
    description: "Nature 引用管理（52039★）：插入/格式化/校验引用，符合 Nature 期刊规范。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-writing",
    name: "nature-writing",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-writing",
    license: "Apache-2.0",
    description: "Nature 论文写作（52039★）：符合 Nature 学术表达规范的论文撰写辅助。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-reviewer",
    name: "nature-reviewer",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-reviewer",
    license: "Apache-2.0",
    description: "Nature 论文评审（52039★）：模拟审稿人，给出 Nature 级别的评审意见。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-literature-pipeline",
    name: "nature-literature-pipeline",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-literature-pipeline",
    license: "Apache-2.0",
    description: "Nature 文献流水线（52039★）：检索→筛选→提取→综述端到端自动化。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-paper-to-patent",
    name: "nature-paper-to-patent",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-paper-to-patent",
    license: "Apache-2.0",
    description: "论文转专利（52039★）：从学术论文提取技术点，生成专利交底书/权利要求。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-paper2word",
    name: "nature-paper2word",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-paper2word",
    license: "Apache-2.0",
    description: "论文转 Word（52039★）：将论文 PDF/Markdown 转为格式规范的 Word 文档。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-paper2ppt",
    name: "nature-paper2ppt",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-paper2ppt",
    license: "Apache-2.0",
    description: "论文转 PPT（52039★）：将论文转为学术汇报 PPT，自动提取图表/要点。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-paper-xray",
    name: "nature-paper-xray",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-paper-xray",
    license: "Apache-2.0",
    description: "论文 X 光（52039★）：深度解析论文结构、创新点、实验设计、局限性。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-polishing",
    name: "nature-polishing",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-polishing",
    license: "Apache-2.0",
    description: "论文润色（52039★）：学术英语润色，语法/用词/句式优化，保持原意。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-ref-verifier",
    name: "nature-ref-verifier",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-ref-verifier",
    license: "Apache-2.0",
    description: "参考文献校验（52039★）：校验引用真实性、DOI 有效性、引用-被引一致性。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-paper-trans",
    name: "nature-paper-trans",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-paper-trans",
    license: "Apache-2.0",
    description: "论文翻译（52039★）：学术论文中英互译，保留术语/公式/引用格式。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-paper-card",
    name: "nature-paper-card",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-paper-card",
    license: "Apache-2.0",
    description: "论文卡片（52039★）：将论文提炼为结构化摘要卡片，快速概览核心贡献。",
  },
  {
    id: "Yuan1z0825/nature-skills/skills/nature-response",
    name: "nature-response",
    repo: "Yuan1z0825/nature-skills",
    subpath: "skills/nature-response",
    license: "Apache-2.0",
    description: "审稿回复（52039★）：针对审稿意见生成结构化回复信，逐条回应+修改说明。",
  },

  // ---- 演示文稿 PPT（用户 2026-11-07 选型，GitHub 免费 SKILL）----
  {
    id: "icip-cas/PPTAgent/skills/pptagent",
    name: "pptagent",
    repo: "icip-cas/PPTAgent",
    subpath: "skills/pptagent",
    license: "MIT",
    description:
      "PPTAgent 完整版（5.2k★，EMNLP 2025）：HTML 幻灯片 → 渲染审查 → 可编辑 PPTX 导出，视觉模型自动审查，支持 16:9/4:3/A1。需 Linux/WSL/macOS + Python 3.11+ / uv / LibreOffice / playwright（Windows 用户需 WSL）。内置 ppt-craft 技能是其零依赖轻量版。",
  },
];

/** 清单条目期望的来源 ref（与 importSkillDir 写入 sourceRef 的格式一致）。 */
function expectedSourceRef(repo: string): string {
  return curatedRepoUrl(repo);
}

/**
 * 精选清单 + 安装状态。installed 按 (sourceRef, sourceSubpath) 匹配
 * 中央库记录 —— 用户改名安装、或经由 skills.sh / Git 导入装过同一技能都算已装。
 */
export function listCuratedSkills(): CuratedSkill[] {
  const rows = listSkillRows();
  return CURATED_ENTRIES.map((entry) => ({
    ...entry,
    installed: rows.some(
      (row) =>
        row.sourceType === "git" &&
        row.sourceRef === expectedSourceRef(entry.repo) &&
        row.sourceSubpath === entry.subpath,
    ),
  }));
}

/** 按清单 id 安装一个精选技能。 */
export function installCuratedSkill(
  id: string,
): Promise<{ ok: boolean; id?: string; error?: string }> {
  const entry = CURATED_ENTRIES.find((e) => e.id === id);
  if (!entry) return Promise.resolve({ ok: false, error: `unknown curated skill: ${id}` });
  return installFromGitSubpath({
    url: expectedSourceRef(entry.repo),
    subpath: entry.subpath,
    name: entry.name,
  });
}
