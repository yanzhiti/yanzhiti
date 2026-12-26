#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
YANZHITI 路线图集成器 — 将技术雷达报告自动映射到统一路线图

功能：
  1. 读取技术雷达 JSON 报告
  2. 将高/中相关性论文映射到21缺陷+7方向
  3. 在路线图对应章节插入新论文映射/突破点
  4. 生成建议 diff（suggest 模式）或直接应用（auto 模式）

用法：
  python scripts/roadmap_integrator.py --report tech_radar_reports/tech_radar_20260904_120000.json
  python scripts/roadmap_integrator.py --report REPORT.json --mode auto  # 自动应用
  python scripts/roadmap_integrator.py --report REPORT.json --diff-only  # 仅生成diff

依赖：
  pip install pyyaml
"""

import argparse
import json
import logging
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import yaml

# ── 日志配置 ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("roadmap_integrator")

# ── 项目根目录 ────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# ── 21缺陷描述映射 ────────────────────────────────────────
DEFECT_DESCRIPTIONS = {
    1: "self_heal置信度基于频率而非因果分析",
    2: "skill_extract意图归一化仅6类，无法发现新概念",
    3: "rsi_loop反思/提议/验证过于简单",
    4: "ExperimentLoop与RSI Loop未打通",
    5: "invariants的no_self_protection和no_reward_gaming为占位",
    6: "intent_guard分级基于工具名前缀而非语义",
    7: "compaction_guard仅检测标记丢失，无法检测语义丢失",
    8: "hybrid_router基于token数和模式匹配，无语义理解",
    9: "saturation方向池为静态预设而非自动发现",
    10: "task_generator无法生成全新能力域的题目",
    11: "LayeredStore压缩基于启发式而非因果重要性",
    12: "SchemaLearner正则提取无法验证语义保持",
    13: "MemoryEcology未闭环——生态位定义但无选择压力",
    14: "feedback闭环仅统计无因果归因",
    15: "mdrm因果维度占位未实现",
    16: "introspector洞察为描述性而非规范性",
    17: "governor决策基于规则阈值而非推理",
    18: "falsification仅测试边界而非反证",
    19: "decision_bus拍卖无不确定性量化",
    20: "epistemic_audit无认识论深度检查",
    21: "principle_coupling无原则冲突检测",
}

# ── 路线图章节标记（用于定位插入点）──────────────────────
SECTION_MARKERS = {
    "defects_start": "## 一、21个架构缺陷全景",
    "defects_end": "## 二、冲突记录表",
    "papers_start": "## 四、50+核心论文映射",
    "papers_end": "## 五、改造方案 M-01 ~ M-07",
    "breakthroughs_start": "## 三、100突破点清单",
    "breakthroughs_end": "## 四、50+核心论文映射",
}

# ── 方向名→路线图论文章节映射 ─────────────────────────────
# 配置中的方向名 → 路线图中4.x章节的关键词
DIRECTION_TO_SECTION = {
    "MLC组合泛化": ["因果推理", "RSI"],
    "Gödel自指搜索": ["RSI", "AI Scientist", "开放式学习"],
    "Agentic RAG": ["AI Scientist", "验证系统"],
    "Neuro-Symbolic融合": ["神经符号", "验证系统"],
    "可验证奖励RSI": ["RSI", "验证系统"],
    "组合泛化Benchmark": ["因果推理", "验证系统"],
    "TimesFM-3增强WorldModel": ["因果推理", "RSI"],
}


# ═══════════════════════════════════════════════════════════
# 报告加载
# ═══════════════════════════════════════════════════════════

def extract_existing_paper_ids(content: str) -> set[str]:
    """从路线图文本中提取已存在的arxiv_id，用于路线图级去重
    
    匹配模式：https://arxiv.org/abs/XXXX.XXXXX
    """
    pattern = r"https?://arxiv\.org/abs/([\d]+\.[\d]+(?:v\d+)?)"
    return set(re.findall(pattern, content))


def load_radar_report(report_path: str) -> dict:
    """加载技术雷达 JSON 报告"""
    path = Path(report_path)
    if not path.exists():
        logger.error(f"报告文件不存在: {path}")
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    logger.info(f"报告加载完成: {path}")
    return data


def load_roadmap(roadmap_path: str) -> str:
    """加载统一路线图内容"""
    path = Path(roadmap_path)
    if not path.exists():
        logger.error(f"路线图文件不存在: {path}")
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    logger.info(f"路线图加载完成: {path} ({len(content)} 字符)")
    return content


# ═══════════════════════════════════════════════════════════
# 论文→路线图映射
# ═══════════════════════════════════════════════════════════

def map_paper_to_defects(paper: dict) -> list[dict]:
    """将论文映射到具体缺陷，生成映射条目"""
    mappings = []
    for defect_id in paper.get("matched_defects", []):
        defect_desc = DEFECT_DESCRIPTIONS.get(defect_id, "未知缺陷")
        mapping = {
            "defect_id": defect_id,
            "defect_desc": defect_desc,
            "paper_id": paper["arxiv_id"],
            "paper_title": paper["title"],
            "relevance": paper["relevance_score"],
            "directions": paper.get("matched_directions", []),
        }
        mappings.append(mapping)
    return mappings


def generate_paper_entry(paper: dict, marker: str = "📌") -> str:
    """生成论文映射条目文本，匹配路线图格式：| 论文 | 年份 | 核心贡献 | YANZHITI映射 |
    
    核心贡献字段：优先使用论文insight/标题摘要，附加方向+缺陷映射说明
    """
    # 提取年份
    pub_date = paper.get("published", "")
    year = pub_date[:4] if pub_date else "2026"
    
    # 核心贡献：优先使用insight，其次使用标题摘要
    directions = paper.get("matched_directions", [])
    defects = paper.get("matched_defects", [])
    
    # 贡献描述策略：用论文标题前50字符作为核心贡献（最有信息量）
    title = paper.get("title", "")
    insight = paper.get("insight", "")
    
    if insight:
        contribution = insight[:50]
    elif title:
        contribution = title[:50]
    else:
        # 回退到方向关键词
        if directions:
            contribution = "/".join(directions[:2])
        else:
            contribution = "—"
    
    # YANZHITI映射：方向+缺陷
    dirs_str = "/".join(directions)
    defects_str = "/".join(f"#{d}" for d in defects)
    mapping = f"{dirs_str}"
    if defects_str:
        mapping += f"; {defects_str}"
    return (
        f"| {marker} [{paper['title'][:60]}](https://arxiv.org/abs/{paper['arxiv_id']}) | "
        f"{year} | {contribution} | {mapping} |"
    )


def generate_breakthrough_suggestion(paper: dict, marker: str = "🆕") -> str:
    """基于论文生成突破点建议"""
    dirs_str = "/".join(paper.get("matched_directions", []))
    defects_str = "/".join(f"#{d}" for d in paper.get("matched_defects", []))
    title_short = paper["title"][:60]
    return (
        f"| {marker} 基于[{title_short}](https://arxiv.org/abs/{paper['arxiv_id']})的突破点 | "
        f"{dirs_str} | {defects_str} | 待实验验证 |"
    )


# ═══════════════════════════════════════════════════════════
# 路线图更新
# ═══════════════════════════════════════════════════════════

def find_section_end(content: str, section_header: str, next_section_prefix: str = "## ") -> int:
    """找到章节的结束位置（下一个同级或更高级标题的行号）"""
    lines = content.split("\n")
    in_section = False
    for i, line in enumerate(lines):
        if line.strip() == section_header:
            in_section = True
            continue
        if in_section and line.startswith(next_section_prefix):
            # 返回该行在原内容中的字符位置
            return content.find(line)
    return len(content)


def find_table_end(content: str, table_start_marker: str) -> int:
    """找到 Markdown 表格的结束位置"""
    lines = content.split("\n")
    in_table = False
    last_table_line = 0
    for i, line in enumerate(lines):
        if table_start_marker in line:
            in_table = True
            continue
        if in_table:
            if line.strip().startswith("|"):
                last_table_line = i
            elif line.strip() == "" and last_table_line > 0:
                # 空行且之前有表格行，表格结束
                # 返回该空行在原内容中的位置
                pos = 0
                for j in range(i + 1):
                    if j == 0:
                        pos = 0
                    else:
                        pos += len(lines[j - 1]) + 1  # +1 for \n
                return pos
    return len(content)


def update_defect_section(content: str, papers: list[dict], marker: str = "📌") -> str:
    """在21缺陷章节的论文映射列中添加新论文引用

    策略：找到对应缺陷行的"前沿论文映射"列，追加新论文
    注意：只在"一、21个架构缺陷全景"章节内匹配，避免误匹配其他表格
    """
    # 路线图级去重：提取已存在的arxiv_id
    existing_ids = extract_existing_paper_ids(content)
    
    # 定位缺陷章节范围
    defects_start = content.find(SECTION_MARKERS["defects_start"])
    defects_end = content.find(SECTION_MARKERS["defects_end"])
    if defects_start < 0 or defects_end < 0:
        logger.warning("未找到缺陷章节标记，跳过缺陷更新")
        return content

    defects_section = content[defects_start:defects_end]

    for paper in papers:
        if paper.get("relevance_score", 0) < 0.2:
            continue  # 只处理中高相关性论文（阈值0.2）
        
        # 路线图级去重：跳过已存在于路线图中的论文
        if paper.get("arxiv_id", "") in existing_ids:
            continue

        for defect_id in paper.get("matched_defects", []):
            # 查找缺陷行：在缺陷章节内，格式为 | #N | 缺陷 | 模块 | 严重性 | 论文映射 |
            # 使用更精确的模式：| 数字 | 文字 | 文字.py | 严重性 | 论文 |
            pattern = rf"(\|\s*{defect_id}\s*\|\s*[^|]+\|\s*[^|]+\.py\s*\|\s*[^|]+\|)(.*?)(\s*\|)"
            match = re.search(pattern, defects_section)
            if match:
                existing_papers = match.group(2).strip()
                paper_ref = f"{marker}[{paper['arxiv_id']}]({paper['url']})"
                if paper_ref not in existing_papers:
                    # 追加新论文引用
                    if existing_papers and existing_papers != "前沿论文映射":
                        new_papers = f"{existing_papers}, {paper_ref}"
                    else:
                        new_papers = paper_ref
                    old_line = match.group(0)
                    new_line = match.group(1) + f" {new_papers} " + match.group(3)
                    # 在缺陷章节内替换
                    new_defects_section = defects_section.replace(old_line, new_line, 1)
                    content = content[:defects_start] + new_defects_section + content[defects_end:]
                    # 更新局部变量以反映变更
                    defects_section = new_defects_section
                    defects_end = defects_start + len(new_defects_section)
                    logger.info(f"  缺陷#{defect_id} 追加论文: {paper['arxiv_id']}")

    return content


def update_papers_section(content: str, papers: list[dict], marker: str = "📌") -> str:
    """在50+核心论文映射章节添加新论文条目

    策略：在对应方向的论文表格末尾追加新行
    阈值：relevance_score >= 0.2（中相关性以上）
    """
    # 按方向分组论文（降低阈值到0.2，包含中相关性论文）
    dir_papers: dict[str, list[dict]] = {}
    for paper in papers:
        if paper.get("relevance_score", 0) < 0.2:
            continue
        for d in paper.get("matched_directions", []):
            dir_papers.setdefault(d, []).append(paper)

    # 定位论文映射章节范围
    papers_start = content.find(SECTION_MARKERS["papers_start"])
    papers_end = content.find(SECTION_MARKERS["papers_end"])
    if papers_start < 0 or papers_end < 0:
        logger.warning("未找到论文映射章节标记，跳过论文更新")
        return content
    papers_section = content[papers_start:papers_end]

    # 去重：跟踪已插入的arxiv_id（本轮内去重 + 路线图级去重）
    inserted_ids = set()
    existing_ids = extract_existing_paper_ids(content)
    inserted_count = 0
    skipped_count = 0

    for direction, d_papers in dir_papers.items():
        # 使用方向→章节映射找到路线图中对应的章节关键词
        section_keywords = DIRECTION_TO_SECTION.get(direction, [direction])
        
        for paper in d_papers:
            # 去重检查
            if paper['arxiv_id'] in inserted_ids:
                continue
            
            # 路线图级去重：检查论文是否已存在于路线图中
            if paper['arxiv_id'] in existing_ids:
                skipped_count += 1
                logger.debug(f"  跳过已存在于路线图的论文: {paper['arxiv_id']}")
                continue
            
            entry = generate_paper_entry(paper, marker)
            inserted = False
            
            # 尝试每个映射的章节关键词
            for keyword in section_keywords:
                # 在论文映射章节中搜索方向标题，如 "### 4.3 RSI（14+1=15篇）"
                # 允许标题和表格之间有空行
                section_pattern = rf"(### [^\n]*{re.escape(keyword)}[^\n]*\n(?:[ \t]*\n)*(?:\|[^\n]*\n)*)"
                match = re.search(section_pattern, papers_section)
                if match:
                    table_block = match.group(1)
                    table_lines = [l for l in table_block.split("\n") if l.strip().startswith("|")]
                    if table_lines:
                        last_line = table_lines[-1]
                        new_block = table_block + entry + "\n"
                        # 在papers_section中替换，然后更新content
                        new_papers_section = papers_section.replace(table_block, new_block, 1)
                        content = content[:papers_start] + new_papers_section + content[papers_end:]
                        papers_section = new_papers_section
                        papers_end = papers_start + len(new_papers_section)
                        logger.info(f"  方向[{direction}]→章节[{keyword}] 追加论文: {paper['arxiv_id']}")
                        inserted = True
                        inserted_ids.add(paper['arxiv_id'])
                        inserted_count += 1
                        break
            
            if not inserted:
                # 如果所有映射章节都找不到，在论文映射章节末尾统一追加
                papers_end_marker = SECTION_MARKERS["papers_end"]
                insert_pos = content.find(papers_end_marker)
                if insert_pos > 0:
                    new_entry = f"\n{entry}\n"
                    content = content[:insert_pos] + new_entry + content[insert_pos:]
                    # 更新papers_section和papers_end
                    papers_section = content[papers_start:insert_pos + len(new_entry)]
                    papers_end = papers_start + len(papers_section)
                    logger.info(f"  论文映射章节末尾追加: {paper['arxiv_id']}")
                    inserted_ids.add(paper['arxiv_id'])
                    inserted_count += 1

    logger.info(f"  论文映射共追加 {inserted_count} 篇（去重后），跳过已存在 {skipped_count} 篇")
    return content


def update_breakthroughs_section(content: str, papers: list[dict], marker: str = "🆕") -> str:
    """在100突破点清单章节添加新突破点建议

    策略：为高相关性论文生成突破点建议行
    阈值：relevance_score >= 0.35（高相关性以上）
    """
    # 路线图级去重：跳过已存在于路线图中的论文
    existing_ids = extract_existing_paper_ids(content)
    high_papers = [p for p in papers if p.get("relevance_score", 0) >= 0.35
                   and p.get("arxiv_id", "") not in existing_ids]
    if not high_papers:
        logger.info("  无高相关性论文，跳过突破点更新")
        return content

    # 找到突破点章节末尾（论文映射章节之前）
    bt_end_marker = SECTION_MARKERS["breakthroughs_end"]
    insert_pos = content.find(bt_end_marker)
    if insert_pos <= 0:
        logger.warning("未找到突破点章节结束标记")
        return content

    # 生成突破点建议块
    suggestions = []
    suggestions.append("")
    suggestions.append(f"### 🆕 技术雷达自动发现 ({datetime.now().strftime('%Y-%m-%d')})")
    suggestions.append("")
    suggestions.append("| 标记 | 突破点 | 方向 | 缺陷 | 验证状态 |")
    suggestions.append("|------|--------|------|------|----------|")

    for paper in high_papers[:10]:  # 最多10个
        suggestions.append(generate_breakthrough_suggestion(paper, marker))

    suggestions.append("")

    # 插入到突破点章节末尾
    insert_text = "\n".join(suggestions)
    content = content[:insert_pos] + insert_text + content[insert_pos:]
    logger.info(f"  突破点章节追加 {len(high_papers[:10])} 个建议")

    return content


def update_roadmap_metadata(content: str, report: dict) -> str:
    """更新路线图元信息（版本号、更新日期）"""
    # 更新日期
    today = datetime.now().strftime("%Y-%m-%d")
    content = re.sub(
        r"日期：\d{4}-\d{2}-\d{2}",
        f"日期：{today}",
        content,
    )
    # 更新版本号
    version_match = re.search(r"版本：v(\d+)\.(\d+)", content)
    if version_match:
        major = int(version_match.group(1))
        minor = int(version_match.group(2))
        new_version = f"v{major}.{minor + 1}"
        content = content.replace(f"版本：v{major}.{minor}", f"版本：{new_version}", 1)
        logger.info(f"  版本号更新: v{major}.{minor} → {new_version}")

    return content


# ═══════════════════════════════════════════════════════════
# Diff 生成
# ═══════════════════════════════════════════════════════════

def generate_diff(original: str, modified: str) -> str:
    """生成简单的行级 diff"""
    orig_lines = original.split("\n")
    mod_lines = modified.split("\n")

    diff_lines = []
    diff_lines.append("=" * 60)
    diff_lines.append("YANZHITI 路线图更新建议 Diff")
    diff_lines.append(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    diff_lines.append("=" * 60)
    diff_lines.append("")

    # 简单逐行对比
    max_len = max(len(orig_lines), len(mod_lines))
    changes = 0
    for i in range(max_len):
        orig_line = orig_lines[i] if i < len(orig_lines) else ""
        mod_line = mod_lines[i] if i < len(mod_lines) else ""

        if orig_line != mod_line:
            changes += 1
            if changes <= 50:  # 最多显示50处变更
                diff_lines.append(f"行 {i + 1}:")
                if orig_line:
                    diff_lines.append(f"  - {orig_line[:120]}")
                if mod_line:
                    diff_lines.append(f"  + {mod_line[:120]}")
                diff_lines.append("")

    if changes > 50:
        diff_lines.append(f"... 还有 {changes - 50} 处变更未显示")

    diff_lines.append(f"\n总计变更: {changes} 行")

    return "\n".join(diff_lines)


# ═══════════════════════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════════════════════

def integrate_report(
    report_path: str,
    config_path: str,
    mode: str = "suggest",
    diff_only: bool = False,
) -> Optional[str]:
    """主集成流程"""
    # 加载配置
    config = load_config(config_path)
    roadmap_cfg = config.get("roadmap", {})
    roadmap_path = str(PROJECT_ROOT / roadmap_cfg.get("path", "docs/YANZHITI_UNIFIED_ROADMAP.md"))
    new_marker = roadmap_cfg.get("new_paper_marker", "📌")
    bt_marker = roadmap_cfg.get("new_breakthrough_marker", "🆕")
    max_papers = roadmap_cfg.get("max_papers_per_update", 10)

    # 加载报告
    report = load_radar_report(report_path)
    papers = report.get("papers", [])
    if not papers:
        logger.warning("报告中无论文数据，退出")
        return None

    # 按相关性排序，取前N篇
    papers.sort(key=lambda p: p.get("relevance_score", 0), reverse=True)
    papers = papers[:max_papers]

    logger.info(f"处理 {len(papers)} 篇论文（限制: {max_papers}）")

    # 加载路线图
    original_content = load_roadmap(roadmap_path)
    content = original_content

    # ── 1. 更新元信息 ──
    logger.info("更新路线图元信息...")
    content = update_roadmap_metadata(content, report)

    # ── 2. 更新缺陷章节 ──
    logger.info("更新21缺陷章节...")
    content = update_defect_section(content, papers, marker=new_marker)

    # ── 3. 更新论文映射章节 ──
    logger.info("更新论文映射章节...")
    content = update_papers_section(content, papers, marker=new_marker)

    # ── 4. 更新突破点章节 ──
    logger.info("更新突破点章节...")
    content = update_breakthroughs_section(content, papers, marker=bt_marker)

    # ── 5. 生成 diff ──
    diff = generate_diff(original_content, content)

    # 保存 diff
    diff_dir = PROJECT_ROOT / "tech_radar_reports"
    diff_dir.mkdir(parents=True, exist_ok=True)
    date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    diff_path = diff_dir / f"roadmap_diff_{date_str}.txt"
    with open(diff_path, "w", encoding="utf-8") as f:
        f.write(diff)
    logger.info(f"Diff 已保存: {diff_path}")

    # ── 6. 应用更新 ──
    if diff_only:
        logger.info("仅生成 diff 模式，不更新路线图文件")
    elif mode == "auto":
        with open(roadmap_path, "w", encoding="utf-8") as f:
            f.write(content)
        logger.info(f"路线图已自动更新: {roadmap_path}")
    else:  # suggest
        logger.info("建议模式：请查看 diff 后手动确认更新")
        logger.info(f"  Diff 文件: {diff_path}")
        logger.info(f"  若确认更新，运行: python scripts/roadmap_integrator.py --report {report_path} --mode auto")

    return diff


def load_config(config_path: str) -> dict:
    """加载配置"""
    path = Path(config_path)
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# ═══════════════════════════════════════════════════════════
# CLI 入口
# ═══════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(description="YANZHITI 路线图集成器 — 将技术雷达报告映射到统一路线图")
    parser.add_argument(
        "--report", "-r",
        required=True,
        help="技术雷达 JSON 报告路径",
    )
    parser.add_argument(
        "--config", "-c",
        default=str(Path(__file__).parent / "tech_radar_config.yaml"),
        help="配置文件路径",
    )
    parser.add_argument(
        "--mode", "-m",
        choices=["suggest", "auto"],
        default="suggest",
        help="更新模式: suggest(生成diff，人工确认) / auto(自动应用)",
    )
    parser.add_argument(
        "--diff-only",
        action="store_true",
        help="仅生成 diff，不更新路线图",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="详细日志",
    )
    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    diff = integrate_report(
        report_path=args.report,
        config_path=args.config,
        mode=args.mode,
        diff_only=args.diff_only,
    )

    if diff:
        print(f"\n{'='*60}")
        print("路线图集成完成")
        print(f"{'='*60}")
        print(f"报告: {args.report}")
        print(f"模式: {args.mode}")
        if args.mode == "suggest" or args.diff_only:
            print("请查看 diff 文件确认变更后，使用 --mode auto 应用更新")
        print(f"{'='*60}")


if __name__ == "__main__":
    main()