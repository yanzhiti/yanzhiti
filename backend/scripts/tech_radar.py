#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
YANZHITI 技术雷达 — 自动化前沿论文发现与洞察提取

功能：
  1. 从 arXiv API 搜索最新论文（按7方向+21缺陷关键词）
  2. 三维相关性评分（关键词匹配 × 缺陷映射 × 方向映射）
  3. 生成 Markdown + JSON 报告
  4. 可选：调用 LLM 提取深度洞察（需配置 API）
  5. 可选：自动更新统一路线图（通过 roadmap_integrator）

用法：
  python scripts/tech_radar.py [--config CONFIG] [--dry-run] [--llm]

依赖：
  pip install arxiv pyyaml requests
"""

import argparse
import json
import logging
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import yaml

# ── 日志配置 ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("tech_radar")

# ── 项目根目录 ────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ═══════════════════════════════════════════════════════════
# 数据类
# ═══════════════════════════════════════════════════════════

@dataclass
class Paper:
    """arXiv 论文数据"""
    arxiv_id: str
    title: str
    authors: list[str] = field(default_factory=list)
    abstract: str = ""
    categories: list[str] = field(default_factory=list)
    published: Optional[str] = None
    updated: Optional[str] = None
    url: str = ""
    pdf_url: str = ""
    # 评分
    relevance_score: float = 0.0
    keyword_score: float = 0.0
    defect_score: float = 0.0
    direction_score: float = 0.0
    matched_keywords: list[str] = field(default_factory=list)
    matched_defects: list[int] = field(default_factory=list)
    matched_directions: list[str] = field(default_factory=list)
    # 洞察（LLM 提取后填充）
    insight: str = ""
    breakthrough_suggestion: str = ""
    defect_mapping_detail: str = ""


@dataclass
class RadarReport:
    """技术雷达报告"""
    scan_date: str
    papers_found: int = 0
    papers_high: int = 0
    papers_medium: int = 0
    papers_low: int = 0
    papers: list[Paper] = field(default_factory=list)
    direction_summary: dict[str, int] = field(default_factory=dict)
    defect_summary: dict[int, int] = field(default_factory=dict)


# ═══════════════════════════════════════════════════════════
# 配置加载
# ═══════════════════════════════════════════════════════════

def load_config(config_path: str) -> dict:
    """加载 YAML 配置文件"""
    path = Path(config_path)
    if not path.exists():
        logger.error(f"配置文件不存在: {path}")
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
    logger.info(f"配置加载完成: {path}")
    return config


# ═══════════════════════════════════════════════════════════
# arXiv 搜索
# ═══════════════════════════════════════════════════════════

def build_arxiv_query(direction: dict, categories: list[str], days_back: int = 7) -> str:
    """构建 arXiv API 查询字符串

    优化策略：
    - 核心关键词用 ti: 搜索（标题匹配更精准）
    - 辅助关键词用 abs: 搜索（摘要覆盖更广）
    - 用 AND 分组：核心词组 AND 辅助词组，提高精准度
    - 添加提交日期过滤（最近N天）
    """
    keywords = direction["keywords"]

    # 区分核心关键词（前3个）和辅助关键词（后面的）
    core_kws = keywords[:3]
    aux_kws = keywords[3:] if len(keywords) > 3 else []

    # 核心关键词：标题匹配（更精准）
    core_parts = [f'ti:"{kw}"' for kw in core_kws]
    core_query = " OR ".join(core_parts)

    # 辅助关键词：摘要匹配（更宽泛）
    if aux_kws:
        aux_parts = [f'abs:"{kw}"' for kw in aux_kws]
        aux_query = " OR ".join(aux_parts)
        kw_query = f"({core_query}) OR ({aux_query})"
    else:
        kw_query = core_query

    # 构建分类过滤
    if categories:
        cat_parts = [f"cat:{cat}" for cat in categories]
        cat_query = " OR ".join(cat_parts)
        query = f"({kw_query}) AND ({cat_query})"
    else:
        query = kw_query

    # 添加提交日期过滤（最近N天）
    if days_back > 0:
        from datetime import timezone
        end_date = datetime.now(timezone.utc)
        start_date = end_date - timedelta(days=days_back)
        date_filter = f"submittedDate:[{start_date.strftime('%Y%m%d')}0000 TO {end_date.strftime('%Y%m%d')}2359]"
        query = f"({query}) AND {date_filter}"

    return query


def search_arxiv_raw(query: str, max_results: int = 15, sort_by: str = "submittedDate") -> str:
    """直接使用 arXiv API HTTP 请求搜索（避免 arxiv 库依赖问题）"""
    import urllib.request
    import urllib.parse
    import ssl

    base_url = "http://export.arxiv.org/api/query?"
    params = {
        "search_query": query,
        "start": 0,
        "max_results": max_results,
        "sortBy": sort_by,
        "sortOrder": "descending",
    }
    url = base_url + urllib.parse.urlencode(params)
    logger.info(f"arXiv API 请求: {url[:120]}...")

    req = urllib.request.Request(url, headers={"User-Agent": "YANZHITI-TechRadar/1.0"})
    # 跳过SSL验证（Windows环境常见证书链不完整问题）
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
        return resp.read().decode("utf-8")


def parse_arxiv_response(xml_text: str) -> list[Paper]:
    """解析 arXiv API Atom XML 响应"""
    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "arxiv": "http://arxiv.org/schemas/atom",
    }
    root = ET.fromstring(xml_text)
    papers = []

    for entry in root.findall("atom:entry", ns):
        arxiv_id = entry.find("atom:id", ns).text
        if arxiv_id:
            arxiv_id = arxiv_id.split("/abs/")[-1]

        title_el = entry.find("atom:title", ns)
        title = title_el.text.strip().replace("\n", " ") if title_el is not None and title_el.text else ""

        summary_el = entry.find("atom:summary", ns)
        abstract = summary_el.text.strip().replace("\n", " ") if summary_el is not None and summary_el.text else ""

        authors = []
        for author_el in entry.findall("atom:author", ns):
            name_el = author_el.find("atom:name", ns)
            if name_el is not None and name_el.text:
                authors.append(name_el.text.strip())

        categories = []
        for cat_el in entry.findall("atom:category", ns):
            term = cat_el.get("term", "")
            if term:
                categories.append(term)

        published_el = entry.find("atom:published", ns)
        published = published_el.text if published_el is not None and published_el.text else None

        updated_el = entry.find("atom:updated", ns)
        updated = updated_el.text if updated_el is not None and updated_el.text else None

        # PDF 链接
        pdf_url = ""
        for link_el in entry.findall("atom:link", ns):
            if link_el.get("title") == "pdf":
                pdf_url = link_el.get("href", "")
                break

        paper = Paper(
            arxiv_id=arxiv_id or "",
            title=title,
            authors=authors,
            abstract=abstract,
            categories=categories,
            published=published,
            updated=updated,
            url=f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else "",
            pdf_url=pdf_url,
        )
        papers.append(paper)

    return papers


def search_arxiv(config: dict) -> list[Paper]:
    """按7方向搜索 arXiv，去重后返回所有论文"""
    arxiv_cfg = config.get("arxiv", {})
    categories = arxiv_cfg.get("categories", ["cs.AI", "cs.CL", "cs.LG"])
    max_results = arxiv_cfg.get("max_results_per_query", 15)
    delay = arxiv_cfg.get("request_delay", 3)
    sort_by = arxiv_cfg.get("sort_by", "submittedDate")
    days_back = arxiv_cfg.get("days_back", 7)

    all_papers: dict[str, Paper] = {}  # arxiv_id -> Paper

    for direction in config.get("directions", []):
        dir_id = direction["id"]
        query = build_arxiv_query(direction, categories, days_back=days_back)
        logger.info(f"搜索方向 [{dir_id}]...")

        try:
            xml_text = search_arxiv_raw(query, max_results=max_results, sort_by=sort_by)
            papers = parse_arxiv_response(xml_text)
            logger.info(f"  方向 [{dir_id}] 获取 {len(papers)} 篇论文")

            for p in papers:
                if p.arxiv_id and p.arxiv_id not in all_papers:
                    all_papers[p.arxiv_id] = p

        except Exception as e:
            logger.warning(f"  方向 [{dir_id}] 搜索失败: {e}")

        time.sleep(delay)

    logger.info(f"arXiv 搜索完成，去重后共 {len(all_papers)} 篇论文")
    return list(all_papers.values())


# ═══════════════════════════════════════════════════════════
# 相关性评分
# ═══════════════════════════════════════════════════════════

def score_paper(paper: Paper, config: dict) -> Paper:
    """对单篇论文进行三维相关性评分

    评分维度：
    1. keyword_score: 标题+摘要关键词匹配密度（含标题加权+新鲜度加权）
    2. defect_score: 匹配到的架构缺陷数量（归一化）
    3. direction_score: 匹配到的改进方向数量（归一化+方向关键词精确匹配加分）
    """
    scoring_cfg = config.get("scoring", {})
    kw_weight = scoring_cfg.get("keyword_weight", 0.4)
    defect_weight = scoring_cfg.get("defect_weight", 0.3)
    dir_weight = scoring_cfg.get("direction_weight", 0.3)
    recency_bonus = scoring_cfg.get("recency_bonus", 0.05)  # 新鲜度加分
    title_match_bonus = scoring_cfg.get("title_match_bonus", 0.1)  # 标题匹配加分

    text = (paper.title + " " + paper.abstract).lower()
    title_text = paper.title.lower()

    # ── 1. 关键词匹配（增强版 v2）──
    # 方向级关键词密度（取最匹配方向的密度，而非全局密度）
    dir_keyword_sets = {}
    for direction in config.get("directions", []):
        dir_keyword_sets[direction["id"]] = set(kw.lower() for kw in direction["keywords"])
    defect_keyword_sets = {}
    for defect_id, kws in config.get("defect_keywords", {}).items():
        defect_keyword_sets[defect_id] = set(kw.lower() for kw in kws)

    all_keywords = set()
    for kws in dir_keyword_sets.values():
        all_keywords.update(kws)
    for kws in defect_keyword_sets.values():
        all_keywords.update(kws)

    matched_kw = [kw for kw in all_keywords if kw in text]
    paper.matched_keywords = matched_kw

    # 方向级密度：每个方向独立计算匹配密度，取最大值
    # 这避免了全局180+关键词做分母导致密度极低的问题
    max_dir_density = 0.0
    for dir_id, dir_kws in dir_keyword_sets.items():
        if len(dir_kws) > 0:
            dir_matched = sum(1 for kw in dir_kws if kw in text)
            dir_density = dir_matched / len(dir_kws)
            max_dir_density = max(max_dir_density, dir_density)

    # 缺陷级密度：每个缺陷独立计算，取最大值
    max_defect_density = 0.0
    for defect_id, defect_kws in defect_keyword_sets.items():
        if len(defect_kws) > 0:
            defect_matched = sum(1 for kw in defect_kws if kw in text)
            defect_density = defect_matched / len(defect_kws)
            max_defect_density = max(max_defect_density, defect_density)

    # 综合关键词密度 = 方向密度×0.6 + 缺陷密度×0.4（方向权重更高）
    keyword_density = 0.6 * max_dir_density + 0.4 * max_defect_density
    # 绝对匹配数（匹配3个关键词达到0.6，5个达到1.0）
    keyword_abs = min(len(matched_kw) / 5.0, 1.0)
    # 密度权重0.3，绝对数权重0.7（绝对匹配数更有区分度）
    paper.keyword_score = 0.3 * keyword_density + 0.7 * keyword_abs

    # 标题匹配加分：关键词出现在标题中权重更高
    title_matches = sum(1 for kw in matched_kw if kw in title_text)
    if title_matches >= 2:
        paper.keyword_score = min(paper.keyword_score + title_match_bonus, 1.0)
        logger.debug(f"  标题匹配加分 +{title_match_bonus:.2f} (标题命中{title_matches}个关键词)")

    # 新鲜度加分：最近7天的论文加分
    if paper.published:
        try:
            from datetime import timezone
            pub_date = datetime.fromisoformat(paper.published.replace("Z", "+00:00"))
            days_ago = (datetime.now(timezone.utc) - pub_date).days
            if days_ago <= 7:
                freshness = recency_bonus * (1.0 - days_ago / 7.0)
                paper.keyword_score = min(paper.keyword_score + freshness, 1.0)
                logger.debug(f"  新鲜度加分 +{freshness:.3f} ({days_ago}天前)")
        except Exception:
            pass

    # ── 2. 缺陷映射（增强版 v2）──
    matched_defects = set()
    defect_keywords = config.get("defect_keywords", {})
    for defect_id, kws in defect_keywords.items():
        for kw in kws:
            if kw.lower() in text:
                matched_defects.add(int(defect_id))
                break
    paper.matched_defects = sorted(matched_defects)
    # 缺陷分数：使用对数缩放而非线性归一化
    # 匹配1个=0.3, 2个=0.5, 3个=0.65, 5个=0.85, 7个+=1.0
    n_defects = len(matched_defects)
    if n_defects == 0:
        paper.defect_score = 0.0
    else:
        paper.defect_score = min(1.0 - 0.7 ** n_defects, 1.0)

    # ── 3. 方向映射（增强版 v3：精确+模糊双层匹配）──
    matched_dirs = []
    dir_detail_scores = []
    for direction in config.get("directions", []):
        dir_kws = [kw.lower() for kw in direction["keywords"]]
        # 精确匹配：完整关键词短语出现在文本中
        exact_match_count = sum(1 for kw in dir_kws if kw in text)
        # 模糊匹配：关键词拆分为单词，至少60%的单词出现在文本中
        fuzzy_match_count = 0
        for kw in dir_kws:
            words = kw.split()
            if len(words) <= 1:
                continue  # 单词关键词已由精确匹配覆盖
            words_found = sum(1 for w in words if w in text)
            if words_found >= len(words) * 0.6 and words_found < len(words):
                fuzzy_match_count += 1
        dir_match_count = exact_match_count + fuzzy_match_count * 0.5
        # 标题中匹配方向关键词的加分
        dir_title_matches = sum(1 for kw in dir_kws if kw in title_text)
        if dir_match_count >= 0.5:  # 至少半个模糊匹配
            matched_dirs.append(direction["id"])
            # 方向精确匹配得分：密度+标题加分
            dir_score = dir_match_count / len(dir_kws) + dir_title_matches * 0.3
            dir_detail_scores.append(dir_score)

    paper.matched_directions = matched_dirs
    # 方向分数：使用对数缩放 + 精确匹配加分
    # 匹配1个方向=0.3, 2个=0.5, 3个=0.65, 5个+=1.0
    n_dirs = len(matched_dirs)
    if n_dirs == 0:
        base_dir_score = 0.0
    else:
        base_dir_score = min(1.0 - 0.7 ** n_dirs, 1.0)
    # 精确匹配加分：方向内关键词密度高时额外加分
    if dir_detail_scores:
        max_dir_score = max(dir_detail_scores)
        # 精确加分：密度×0.3（最多0.3），标题匹配额外×0.2
        dir_precision_bonus = min(max_dir_score * 0.3, 0.3)
        paper.direction_score = min(base_dir_score + dir_precision_bonus, 1.0)
    else:
        paper.direction_score = base_dir_score

    # ── 综合评分 ──
    paper.relevance_score = (
        kw_weight * paper.keyword_score
        + defect_weight * paper.defect_score
        + dir_weight * paper.direction_score
    )

    # 详细日志
    logger.debug(
        f"  评分: {paper.relevance_score:.3f} = "
        f"kw={paper.keyword_score:.3f}(×{kw_weight}) + "
        f"defect={paper.defect_score:.3f}(×{defect_weight}) + "
        f"dir={paper.direction_score:.3f}(×{dir_weight}) | "
        f"标题命中={title_matches}, 缺陷={paper.matched_defects}, 方向={paper.matched_directions}"
    )

    return paper


def score_papers(papers: list[Paper], config: dict) -> list[Paper]:
    """批量评分"""
    for paper in papers:
        score_paper(paper, config)
    # 按相关性降序排序
    papers.sort(key=lambda p: p.relevance_score, reverse=True)
    return papers


# ═══════════════════════════════════════════════════════════
# 过滤与分类
# ═══════════════════════════════════════════════════════════

def filter_and_classify(papers: list[Paper], config: dict) -> tuple[list[Paper], list[Paper], list[Paper]]:
    """按阈值过滤并分为高/中/低三档"""
    scoring_cfg = config.get("scoring", {})
    high_threshold = scoring_cfg.get("high_relevance_threshold", 0.5)
    medium_threshold = scoring_cfg.get("medium_relevance_threshold", 0.3)
    low_threshold = scoring_cfg.get("low_relevance_threshold", 0.15)

    high = [p for p in papers if p.relevance_score >= high_threshold]
    medium = [p for p in papers if medium_threshold <= p.relevance_score < high_threshold]
    low = [p for p in papers if low_threshold <= p.relevance_score < medium_threshold]

    logger.info(f"分类结果: 高={len(high)}, 中={len(medium)}, 低={len(low)}, 过滤={len(papers)-len(high)-len(medium)-len(low)}")
    return high, medium, low


# ═══════════════════════════════════════════════════════════
# LLM 洞察提取（可选）
# ═══════════════════════════════════════════════════════════

def extract_insight_with_llm(paper: Paper, config: dict) -> Paper:
    """使用 LLM 提取论文洞察和 YANZHITI 映射

    支持多种 LLM 后端：
    1. OpenAI 兼容 API（LM Studio / OpenRouter / OpenAI）
    2. 项目内置 dual_model_gateway
    """
    # 检查环境变量确定 LLM 后端
    llm_base_url = os.environ.get("TECH_RADAR_LLM_BASE_URL", "")
    llm_api_key = os.environ.get("TECH_RADAR_LLM_API_KEY", "")
    llm_model = os.environ.get("TECH_RADAR_LLM_MODEL", "")

    if not llm_base_url:
        # 尝试使用项目内置 gateway
        gateway_url = "http://127.0.0.1:8000/v1"
        try:
            import urllib.request
            import ssl as _ssl
            req = urllib.request.Request(gateway_url + "/models", headers={"User-Agent": "tech-radar"})
            _ctx = _ssl.create_default_context()
            _ctx.check_hostname = False
            _ctx.verify_mode = _ssl.CERT_NONE
            urllib.request.urlopen(req, timeout=3, context=_ctx)
            llm_base_url = gateway_url
            llm_api_key = "local"
            llm_model = "default"
        except Exception:
            logger.warning("未配置 LLM 后端，跳过洞察提取。设置 TECH_RADAR_LLM_BASE_URL 环境变量以启用。")
            return paper

    prompt = f"""你是YANZHITI自进化系统的技术雷达分析师。请分析以下arXiv论文，提取对YANZHITI的洞察。

## 论文信息
标题: {paper.title}
作者: {', '.join(paper.authors[:5])}
摘要: {paper.abstract[:1500]}
匹配关键词: {', '.join(paper.matched_keywords)}
匹配缺陷: {', '.join(str(d) for d in paper.matched_defects)}
匹配方向: {', '.join(paper.matched_directions)}

## 请回答
1. **核心贡献**（1-2句话概括论文核心创新点）
2. **YANZHITI映射**（该论文可解决哪些架构缺陷？如何映射到7大改进方向？）
3. **突破点建议**（基于该论文，YANZHITI可新增哪些具体突破点？）

请用中文回答，保持简洁。"""

    try:
        import urllib.request
        import json as _json

        data = _json.dumps({
            "model": llm_model or "default",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 500,
            "temperature": 0.3,
        }).encode("utf-8")

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "YANZHITI-TechRadar/1.0",
        }
        if llm_api_key and llm_api_key != "local":
            headers["Authorization"] = f"Bearer {llm_api_key}"

        req = urllib.request.Request(
            llm_base_url.rstrip("/") + "/chat/completions",
            data=data,
            headers=headers,
            method="POST",
        )
        import ssl as _ssl2
        _ctx2 = _ssl2.create_default_context()
        _ctx2.check_hostname = False
        _ctx2.verify_mode = _ssl2.CERT_NONE
        with urllib.request.urlopen(req, timeout=60, context=_ctx2) as resp:
            result = _json.loads(resp.read().decode("utf-8"))
            content = result["choices"][0]["message"]["content"]
            paper.insight = content

    except Exception as e:
        logger.warning(f"LLM 洞察提取失败 [{paper.arxiv_id}]: {e}")

    return paper


# ═══════════════════════════════════════════════════════════
# 报告生成
# ═══════════════════════════════════════════════════════════

def generate_markdown_report(report: RadarReport, config: dict) -> str:
    """生成 Markdown 格式报告"""
    lines = []
    lines.append(f"# YANZHITI 技术雷达报告")
    lines.append("")
    lines.append(f"> 扫描日期: {report.scan_date}")
    lines.append(f"> 论文总数: {report.papers_found} | 高相关: {report.papers_high} | 中相关: {report.papers_medium} | 低相关: {report.papers_low}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # ── 方向摘要 ──
    lines.append("## 方向覆盖摘要")
    lines.append("")
    lines.append("| 改进方向 | 相关论文数 |")
    lines.append("|----------|-----------|")
    for dir_id, count in sorted(report.direction_summary.items(), key=lambda x: -x[1]):
        lines.append(f"| {dir_id} | {count} |")
    lines.append("")

    # ── 缺陷覆盖摘要 ──
    lines.append("## 缺陷覆盖摘要")
    lines.append("")
    lines.append("| 缺陷# | 相关论文数 |")
    lines.append("|-------|-----------|")
    for defect_id, count in sorted(report.defect_summary.items(), key=lambda x: x[0]):
        lines.append(f"| #{defect_id} | {count} |")
    lines.append("")

    # ── 高相关性论文 ──
    high_papers = [p for p in report.papers if p.relevance_score >= config.get("scoring", {}).get("high_relevance_threshold", 0.5)]
    if high_papers:
        lines.append("## 🔴 高相关性论文")
        lines.append("")
        for i, p in enumerate(high_papers, 1):
            lines.append(f"### {i}. {p.title}")
            lines.append(f"- **arXiv**: [{p.arxiv_id}]({p.url})")
            lines.append(f"- **作者**: {', '.join(p.authors[:5])}")
            lines.append(f"- **发布日期**: {p.published[:10] if p.published else 'N/A'}")
            lines.append(f"- **相关性**: {p.relevance_score:.3f} (关键词={p.keyword_score:.3f}, 缺陷={p.defect_score:.3f}, 方向={p.direction_score:.3f})")
            lines.append(f"- **匹配关键词**: {', '.join(p.matched_keywords[:10])}")
            lines.append(f"- **映射缺陷**: {', '.join(f'#{d}' for d in p.matched_defects)}")
            lines.append(f"- **映射方向**: {', '.join(p.matched_directions)}")
            if config.get("report", {}).get("include_abstract", True):
                lines.append(f"- **摘要**: {p.abstract[:500]}...")
            if p.insight:
                lines.append(f"- **洞察**: {p.insight}")
            lines.append("")

    # ── 中相关性论文 ──
    med_threshold = config.get("scoring", {}).get("medium_relevance_threshold", 0.3)
    hi_threshold = config.get("scoring", {}).get("high_relevance_threshold", 0.5)
    med_papers = [p for p in report.papers if med_threshold <= p.relevance_score < hi_threshold]
    if med_papers:
        lines.append("## 🟡 中相关性论文")
        lines.append("")
        lines.append("| # | 标题 | arXiv ID | 相关性 | 缺陷 | 方向 |")
        lines.append("|---|------|----------|--------|------|------|")
        for i, p in enumerate(med_papers, 1):
            defects_str = ",".join(f"#{d}" for d in p.matched_defects[:3])
            dirs_str = ",".join(p.matched_directions[:2])
            title_short = p.title[:60] + "..." if len(p.title) > 60 else p.title
            lines.append(f"| {i} | {title_short} | [{p.arxiv_id}]({p.url}) | {p.relevance_score:.3f} | {defects_str} | {dirs_str} |")
        lines.append("")

    # ── 低相关性论文（仅列表）──
    low_threshold = config.get("scoring", {}).get("low_relevance_threshold", 0.15)
    low_papers = [p for p in report.papers if low_threshold <= p.relevance_score < med_threshold]
    if low_papers:
        lines.append("## 🟢 低相关性论文（仅标题）")
        lines.append("")
        for p in low_papers:
            lines.append(f"- [{p.title}]({p.url}) ({p.relevance_score:.3f})")
        lines.append("")

    lines.append("---")
    lines.append(f"*报告由 YANZHITI 技术雷达自动生成于 {report.scan_date}*")

    return "\n".join(lines)


def generate_json_report(report: RadarReport) -> dict:
    """生成 JSON 格式报告"""
    return {
        "scan_date": report.scan_date,
        "summary": {
            "total": report.papers_found,
            "high": report.papers_high,
            "medium": report.papers_medium,
            "low": report.papers_low,
        },
        "direction_summary": report.direction_summary,
        "defect_summary": {str(k): v for k, v in report.defect_summary.items()},
        "papers": [
            {
                "arxiv_id": p.arxiv_id,
                "title": p.title,
                "authors": p.authors,
                "abstract": p.abstract[:500] if p.abstract else "",
                "published": p.published,
                "url": p.url,
                "relevance_score": round(p.relevance_score, 4),
                "keyword_score": round(p.keyword_score, 4),
                "defect_score": round(p.defect_score, 4),
                "direction_score": round(p.direction_score, 4),
                "matched_keywords": p.matched_keywords,
                "matched_defects": p.matched_defects,
                "matched_directions": p.matched_directions,
                "insight": p.insight,
            }
            for p in report.papers
        ],
    }


# ═══════════════════════════════════════════════════════════
# 已处理论文记录
# ═══════════════════════════════════════════════════════════

def load_processed_papers(processed_file: str) -> set[str]:
    """加载已处理论文 ID 集合"""
    path = Path(processed_file)
    if not path.exists():
        return set()
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return set(data.get("processed_ids", []))


def save_processed_papers(processed_file: str, paper_ids: set[str], existing_ids: set[str]):
    """保存已处理论文 ID"""
    path = Path(processed_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    all_ids = existing_ids | paper_ids
    data = {
        "last_updated": datetime.now().isoformat(),
        "total_count": len(all_ids),
        "processed_ids": sorted(all_ids),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


# ═══════════════════════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════════════════════

def run_tech_radar(config_path: str, dry_run: bool = False, use_llm: bool = False, integrate: bool = False, integrate_mode: str = "suggest") -> RadarReport:
    """技术雷达主流程"""
    config = load_config(config_path)

    # ── 1. 搜索 arXiv ──
    logger.info("=" * 60)
    logger.info("YANZHITI 技术雷达启动")
    logger.info("=" * 60)

    if dry_run:
        logger.info("[DRY-RUN] 跳过 arXiv 搜索，使用示例数据")
        papers = _generate_sample_papers()
    else:
        papers = search_arxiv(config)

    if not papers:
        logger.warning("未找到任何论文，退出")
        return RadarReport(scan_date=datetime.now().strftime("%Y-%m-%d"))

    # ── 2. 去重（跳过已处理论文）──
    roadmap_cfg = config.get("roadmap", {})
    processed_file = roadmap_cfg.get("processed_papers_file", "tech_radar_reports/processed_papers.json")
    processed_file = str(PROJECT_ROOT / processed_file)
    processed_ids = load_processed_papers(processed_file)
    new_papers = [p for p in papers if p.arxiv_id not in processed_ids]
    logger.info(f"去重: 总计{len(papers)}篇, 已处理{len(processed_ids)}篇, 新论文{len(new_papers)}篇")

    # ── 3. 相关性评分 ──
    logger.info("开始相关性评分...")
    scored_papers = score_papers(new_papers, config)

    # ── 4. 过滤分类 ──
    high, medium, low = filter_and_classify(scored_papers, config)

    # ── 5. LLM 洞察提取（可选）──
    if use_llm:
        logger.info(f"对 {len(high)} 篇高相关性论文提取 LLM 洞察...")
        for p in high:
            extract_insight_with_llm(p, config)
            time.sleep(1)  # 避免 LLM API 限流

    # ── 6. 构建报告 ──
    report = RadarReport(
        scan_date=datetime.now().strftime("%Y-%m-%d %H:%M"),
        papers_found=len(new_papers),
        papers_high=len(high),
        papers_medium=len(medium),
        papers_low=len(low),
        papers=high + medium + low,
    )

    # 方向摘要
    dir_count: dict[str, int] = {}
    for p in report.papers:
        for d in p.matched_directions:
            dir_count[d] = dir_count.get(d, 0) + 1
    report.direction_summary = dir_count

    # 缺陷摘要
    defect_count: dict[int, int] = {}
    for p in report.papers:
        for d in p.matched_defects:
            defect_count[d] = defect_count.get(d, 0) + 1
    report.defect_summary = defect_count

    # ── 7. 输出报告 ──
    report_cfg = config.get("report", {})
    output_dir = PROJECT_ROOT / report_cfg.get("output_dir", "tech_radar_reports")
    output_dir.mkdir(parents=True, exist_ok=True)

    date_str = datetime.now().strftime("%Y%m%d_%H%M%S")

    # Markdown 报告
    if report_cfg.get("format") in ("markdown", "both"):
        md_path = output_dir / f"tech_radar_{date_str}.md"
        md_content = generate_markdown_report(report, config)
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(md_content)
        logger.info(f"Markdown 报告已保存: {md_path}")

    # JSON 报告
    if report_cfg.get("format") in ("json", "both"):
        json_path = output_dir / f"tech_radar_{date_str}.json"
        json_data = generate_json_report(report)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(json_data, f, indent=2, ensure_ascii=False)
        logger.info(f"JSON 报告已保存: {json_path}")

    # ── 8. 更新已处理记录 ──
    new_ids = {p.arxiv_id for p in report.papers}
    save_processed_papers(processed_file, new_ids, processed_ids)

    # ── 9. 路线图集成（可选）──
    json_path_str = str(output_dir / f"tech_radar_{date_str}.json")
    if integrate and (report.papers_high > 0 or report.papers_medium > 0):
        logger.info(f"自动集成路线图（模式: {integrate_mode}）...")
        try:
            from roadmap_integrator import integrate_report
            # 使用相同配置文件
            config_path_abs = str(Path(config_path).resolve())
            diff = integrate_report(
                report_path=json_path_str,
                config_path=config_path_abs,
                mode=integrate_mode,  # 使用命令行指定的模式
            )
            if diff:
                if integrate_mode == "auto":
                    logger.info("路线图已自动更新（auto模式）")
                else:
                    logger.info("路线图集成 diff 已生成，请查看后用 --integrate-mode auto 确认")
        except ImportError:
            logger.warning("无法导入 roadmap_integrator，跳过自动集成")
            logger.info(f"  可手动运行: python scripts/roadmap_integrator.py --report {json_path_str}")
    elif report.papers_high > 0 or report.papers_medium > 0:
        logger.info("检测到高/中相关性论文，可运行 roadmap_integrator.py 更新路线图")
        logger.info(f"  命令: python scripts/roadmap_integrator.py --report {json_path_str}")

    logger.info("=" * 60)
    logger.info(f"技术雷达扫描完成: {report.papers_found}篇论文, 高相关{report.papers_high}篇, 中相关{report.papers_medium}篇")
    logger.info("=" * 60)

    return report


def _generate_sample_papers() -> list[Paper]:
    """生成示例论文数据（用于 dry-run 测试）"""
    return [
        Paper(
            arxiv_id="2609.00001",
            title="Compositional Generalization via Meta-Learning for Compositionality with Neuro-Symbolic Verification",
            authors=["Alice Smith", "Bob Jones"],
            abstract="We propose a novel approach combining meta-learning for compositionality (MLC) with neuro-symbolic verification to achieve systematic generalization. Our method extracts compositional rules from training data and verifies them through symbolic constraints, addressing the gap between neural flexibility and symbolic precision.",
            categories=["cs.AI", "cs.CL"],
            published="2026-09-01T10:00:00Z",
            url="https://arxiv.org/abs/2609.00001",
        ),
        Paper(
            arxiv_id="2609.00002",
            title="Darwin Gödel Machine: Open-Ended Architecture Search with Self-Referential Improvement",
            authors=["Carol Lee", "David Wang"],
            abstract="We introduce the Darwin Gödel Machine, a framework for open-ended architecture search that combines self-referential improvement with evolutionary selection pressure. The system autonomously discovers and validates architectural modifications, achieving continuous self-improvement without human intervention.",
            categories=["cs.AI", "cs.LG"],
            published="2026-09-02T14:00:00Z",
            url="https://arxiv.org/abs/2609.00002",
        ),
        Paper(
            arxiv_id="2609.00003",
            title="Agentic RAG: Proactive Multi-Step Retrieval with Time-Aware Context",
            authors=["Eve Chen", "Frank Zhao"],
            abstract="We present Agentic RAG, a proactive retrieval-augmented generation framework that plans multi-step retrieval strategies and incorporates temporal awareness. Unlike passive single-retrieval approaches, our system autonomously determines when and what to retrieve, significantly improving answer quality on time-sensitive queries.",
            categories=["cs.AI", "cs.CL"],
            published="2026-09-03T09:00:00Z",
            url="https://arxiv.org/abs/2609.00003",
        ),
        Paper(
            arxiv_id="2609.00004",
            title="Causal-Audit: Causal Analysis for Self-Healing Systems with Confidence Calibration",
            authors=["Grace Liu", "Henry Park"],
            abstract="We propose Causal-Audit, a four-module framework for causal analysis in self-healing systems. Our approach replaces frequency-based confidence with causal attribution, enabling more accurate failure diagnosis and repair. We demonstrate significant improvements in self-healing accuracy across multiple benchmarks.",
            categories=["cs.AI", "cs.SE"],
            published="2026-09-01T16:00:00Z",
            url="https://arxiv.org/abs/2609.00004",
        ),
        Paper(
            arxiv_id="2609.00005",
            title="ThinkPRM: Process Reward Models with Step-Level Verification for Recursive Self-Improvement",
            authors=["Ivy Zhang", "Jack Wu"],
            abstract="We introduce ThinkPRM, a process reward model that provides step-level verification for recursive self-improvement systems. Our approach combines formal verification with behavioral testing, enabling reliable assessment of improvement proposals at each step of the RSI loop.",
            categories=["cs.AI", "cs.LG"],
            published="2026-09-02T11:00:00Z",
            url="https://arxiv.org/abs/2609.00005",
        ),
    ]


# ═══════════════════════════════════════════════════════════
# CLI 入口
# ═══════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(description="YANZHITI 技术雷达 — 自动化前沿论文发现与洞察提取")
    parser.add_argument(
        "--config", "-c",
        default=str(Path(__file__).parent / "tech_radar_config.yaml"),
        help="配置文件路径（默认: scripts/tech_radar_config.yaml）",
    )
    parser.add_argument(
        "--dry-run", "-n",
        action="store_true",
        help="干运行模式，使用示例数据（不调用 arXiv API）",
    )
    parser.add_argument(
        "--llm",
        action="store_true",
        help="启用 LLM 洞察提取（需要配置 LLM API）",
    )
    parser.add_argument(
        "--integrate", "-i",
        action="store_true",
        help="扫描后自动集成到路线图（生成 diff）",
    )
    parser.add_argument(
        "--integrate-mode",
        choices=["suggest", "auto"],
        default="suggest",
        help="路线图集成模式: suggest(仅生成diff) 或 auto(自动写入MD)",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="详细日志输出",
    )
    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    report = run_tech_radar(
        config_path=args.config,
        dry_run=args.dry_run,
        use_llm=args.llm,
        integrate=args.integrate,
        integrate_mode=args.integrate_mode,
    )

    # 打印摘要
    print(f"\n{'='*60}")
    print(f"YANZHITI 技术雷达扫描完成")
    print(f"{'='*60}")
    print(f"扫描日期: {report.scan_date}")
    print(f"论文总数: {report.papers_found}")
    print(f"  高相关: {report.papers_high}")
    print(f"  中相关: {report.papers_medium}")
    print(f"  低相关: {report.papers_low}")
    if report.direction_summary:
        print(f"\n方向覆盖:")
        for d, c in sorted(report.direction_summary.items(), key=lambda x: -x[1]):
            print(f"  {d}: {c}篇")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()