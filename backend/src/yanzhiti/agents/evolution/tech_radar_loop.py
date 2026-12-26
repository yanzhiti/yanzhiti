# -*- coding: utf-8 -*-
"""TechRadarLoop — 技术雷达自进化闭环（OBSERVE → SCORE → INTEGRATE → REFLECT）。

将 scripts/tech_radar.py + roadmap_integrator.py 的外部脚本工作流
固化为 YANZHITI 运行时自进化能力，可被 AutoEvolver 调度。

设计原则：
  - 少用TOKEN，多总结固化成程序：评分/过滤/集成全部程序化，LLM仅用于REFLECT阶段
  - 配置驱动：7方向关键词、21缺陷关键词、评分阈值全部来自YAML
  - 复用已有架构：EvolutionArchive做论文去重、Introspector扩展洞察类型
  - 继承LoopTemplate：可注册到LoopCatalog，可被AutoEvolver调度

四阶段：
  OBSERVE  — 按配置方向搜索arXiv，去重后返回候选论文
  SCORE    — 三维评分（关键词×缺陷×方向），过滤高/中/低
  INTEGRATE— 将高/中相关论文映射到路线图（缺陷/论文/突破点）
  REFLECT  — 生成TechRadarInsight，供Introspector消费
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

# ── 项目根目录 ────────────────────────────────────────────
_PROJECT_ROOT = Path(__file__).resolve().parents[4]  # src/yanzhiti/agents/evolution/ → 项目根


# ═══════════════════════════════════════════════════════════
# 阶段枚举与数据类
# ═══════════════════════════════════════════════════════════

class RadarPhase(str, Enum):
    """技术雷达闭环阶段"""
    OBSERVE = "observe"      # 搜索arXiv
    SCORE = "score"          # 三维评分
    INTEGRATE = "integrate"  # 路线图集成
    REFLECT = "reflect"      # 洞察生成


@dataclass
class RadarPaper:
    """论文数据（精简版，与scripts/tech_radar.Paper对齐）"""
    arxiv_id: str
    title: str
    abstract: str = ""
    published: Optional[str] = None
    url: str = ""
    # 评分
    relevance_score: float = 0.0
    keyword_score: float = 0.0
    defect_score: float = 0.0
    direction_score: float = 0.0
    matched_keywords: List[str] = field(default_factory=list)
    matched_defects: List[int] = field(default_factory=list)
    matched_directions: List[str] = field(default_factory=list)
    # 洞察
    insight: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "arxiv_id": self.arxiv_id,
            "title": self.title,
            "relevance_score": round(self.relevance_score, 4),
            "keyword_score": round(self.keyword_score, 4),
            "defect_score": round(self.defect_score, 4),
            "direction_score": round(self.direction_score, 4),
            "matched_keywords": self.matched_keywords,
            "matched_defects": self.matched_defects,
            "matched_directions": self.matched_directions,
            "insight": self.insight,
        }


@dataclass
class RadarResult:
    """技术雷达一轮扫描结果"""
    scan_date: str = ""
    papers_found: int = 0
    papers_high: int = 0
    papers_medium: int = 0
    papers_low: int = 0
    papers: List[RadarPaper] = field(default_factory=list)
    direction_summary: Dict[str, int] = field(default_factory=dict)
    defect_summary: Dict[int, int] = field(default_factory=dict)
    # 集成结果
    roadmap_updated: bool = False
    papers_integrated: int = 0
    breakthroughs_added: int = 0
    defects_updated: int = 0
    # 反射洞察
    insights_generated: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scan_date": self.scan_date,
            "summary": {
                "total": self.papers_found,
                "high": self.papers_high,
                "medium": self.papers_medium,
                "low": self.papers_low,
            },
            "direction_summary": self.direction_summary,
            "defect_summary": {str(k): v for k, v in self.defect_summary.items()},
            "roadmap_updated": self.roadmap_updated,
            "papers_integrated": self.papers_integrated,
            "breakthroughs_added": self.breakthroughs_added,
            "insights_generated": self.insights_generated,
        }


# ═══════════════════════════════════════════════════════════
# 配置加载（复用tech_radar_config.yaml）
# ═══════════════════════════════════════════════════════════

def _load_config(config_path: Optional[str] = None) -> dict:
    """加载技术雷达配置，默认使用项目根目录的tech_radar_config.yaml"""
    import yaml
    if config_path is None:
        config_path = str(_PROJECT_ROOT / "scripts" / "tech_radar_config.yaml")
    path = Path(config_path)
    if not path.exists():
        logger.warning("TechRadar配置文件不存在: %s，使用空配置", path)
        return {"directions": [], "defect_keywords": {}, "scoring": {}}
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# ═══════════════════════════════════════════════════════════
# OBSERVE 阶段：搜索arXiv
# ═══════════════════════════════════════════════════════════

def observe(config: dict, processed_ids: Optional[set] = None) -> List[RadarPaper]:
    """OBSERVE阶段：按配置方向搜索arXiv，去重后返回候选论文。

    复用 scripts/tech_radar.py 的 search_arxiv + parse_arxiv_response。
    """
    # 延迟导入，避免循环依赖
    import sys
    scripts_dir = str(_PROJECT_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)

    try:
        from tech_radar import search_arxiv, parse_arxiv_response_raw
    except ImportError:
        # 回退：直接使用tech_radar的搜索函数
        from tech_radar import search_arxiv as _search_arxiv

        # search_arxiv返回list[Paper]，需转换为RadarPaper
        raw_papers = _search_arxiv(config)
        papers = []
        for p in raw_papers:
            if processed_ids and p.arxiv_id in processed_ids:
                continue
            papers.append(RadarPaper(
                arxiv_id=p.arxiv_id,
                title=p.title,
                abstract=p.abstract,
                published=p.published,
                url=p.url,
            ))
        return papers

    # 使用原始搜索函数
    raw_papers = _search_arxiv(config)
    papers = []
    for p in raw_papers:
        if processed_ids and p.arxiv_id in processed_ids:
            continue
        papers.append(RadarPaper(
            arxiv_id=p.arxiv_id,
            title=p.title,
            abstract=p.abstract,
            published=p.published,
            url=p.url,
        ))
    logger.info("OBSERVE: 搜索到 %d 篇候选论文（去重后）", len(papers))
    return papers


# ═══════════════════════════════════════════════════════════
# SCORE 阶段：三维评分
# ═══════════════════════════════════════════════════════════

def score(papers: List[RadarPaper], config: dict) -> tuple:
    """SCORE阶段：三维评分+过滤分类。

    复用 scripts/tech_radar.py 的 score_paper + filter_and_classify 逻辑。
    返回 (high, medium, low) 三档论文列表。
    """
    import sys
    scripts_dir = str(_PROJECT_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)

    try:
        from tech_radar import Paper as _Paper, score_paper as _score_paper, filter_and_classify as _filter
    except ImportError:
        logger.warning("SCORE: 无法导入tech_radar评分函数，使用内置简化评分")
        return _score_fallback(papers, config)

    # 将RadarPaper转为tech_radar.Paper进行评分
    scored_papers = []
    for rp in papers:
        tp = _Paper(
            arxiv_id=rp.arxiv_id,
            title=rp.title,
            abstract=rp.abstract,
            published=rp.published,
            url=rp.url,
        )
        tp = _score_paper(tp, config)
        # 回写评分到RadarPaper
        rp.relevance_score = tp.relevance_score
        rp.keyword_score = tp.keyword_score
        rp.defect_score = tp.defect_score
        rp.direction_score = tp.direction_score
        rp.matched_keywords = tp.matched_keywords
        rp.matched_defects = tp.matched_defects
        rp.matched_directions = tp.matched_directions
        scored_papers.append(rp)

    # 过滤分类
    scoring_cfg = config.get("scoring", {})
    high_threshold = scoring_cfg.get("high_relevance_threshold", 0.35)
    medium_threshold = scoring_cfg.get("medium_relevance_threshold", 0.2)
    low_threshold = scoring_cfg.get("low_relevance_threshold", 0.1)

    high = [p for p in scored_papers if p.relevance_score >= high_threshold]
    medium = [p for p in scored_papers if medium_threshold <= p.relevance_score < high_threshold]
    low = [p for p in scored_papers if low_threshold <= p.relevance_score < medium_threshold]

    logger.info(
        "SCORE: 高=%d, 中=%d, 低=%d, 过滤=%d",
        len(high), len(medium), len(low),
        len(scored_papers) - len(high) - len(medium) - len(low),
    )
    return high, medium, low


def _score_fallback(papers: List[RadarPaper], config: dict) -> tuple:
    """简化评分：当tech_radar.py不可用时的回退方案"""
    directions = config.get("directions", [])
    defect_keywords = config.get("defect_keywords", {})

    for paper in papers:
        text = (paper.title + " " + paper.abstract).lower()
        # 方向匹配
        matched_dirs = []
        for d in directions:
            d_kws = [kw.lower() for kw in d.get("keywords", [])]
            if any(kw in text for kw in d_kws):
                matched_dirs.append(d["id"])
        paper.matched_directions = matched_dirs
        paper.direction_score = min(1.0 - 0.7 ** len(matched_dirs), 1.0) if matched_dirs else 0.0
        # 缺陷匹配
        matched_defs = set()
        for did, kws in defect_keywords.items():
            if any(kw.lower() in text for kw in kws):
                matched_defs.add(int(did))
        paper.matched_defects = sorted(matched_defs)
        paper.defect_score = min(1.0 - 0.7 ** len(matched_defs), 1.0) if matched_defs else 0.0
        # 综合
        paper.relevance_score = 0.3 * paper.direction_score + 0.3 * paper.defect_score + 0.4 * (len(matched_dirs) / 7.0)

    papers.sort(key=lambda p: p.relevance_score, reverse=True)
    high = [p for p in papers if p.relevance_score >= 0.35]
    medium = [p for p in papers if 0.2 <= p.relevance_score < 0.35]
    low = [p for p in papers if 0.1 <= p.relevance_score < 0.2]
    return high, medium, low


# ═══════════════════════════════════════════════════════════
# INTEGRATE 阶段：路线图集成
# ═══════════════════════════════════════════════════════════

def integrate(
    high: List[RadarPaper],
    medium: List[RadarPaper],
    roadmap_path: Optional[str] = None,
    mode: str = "auto",
) -> Dict[str, Any]:
    """INTEGRATE阶段：将高/中相关论文映射到路线图。

    复用 scripts/roadmap_integrator.py 的集成逻辑。
    """
    import sys
    scripts_dir = str(_PROJECT_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)

    if roadmap_path is None:
        roadmap_path = str(_PROJECT_ROOT / "docs" / "YANZHITI_UNIFIED_ROADMAP.md")

    # 合并中高论文
    candidates = high + medium
    if not candidates:
        logger.info("INTEGRATE: 无中高相关论文，跳过集成")
        return {"roadmap_updated": False, "papers_integrated": 0, "breakthroughs_added": 0, "defects_updated": 0}

    # 转换为roadmap_integrator期望的dict格式
    papers_dicts = [p.to_dict() for p in candidates]

    try:
        from roadmap_integrator import (
            update_papers_section,
            update_breakthroughs_section,
            update_defect_section,
            update_roadmap_metadata,
        )
    except ImportError:
        logger.warning("INTEGRATE: 无法导入roadmap_integrator，跳过路线图集成")
        return {"roadmap_updated": False, "papers_integrated": 0, "breakthroughs_added": 0, "defects_updated": 0}

    # 读取路线图
    roadmap_file = Path(roadmap_path)
    if not roadmap_file.exists():
        logger.warning("INTEGRATE: 路线图文件不存在: %s", roadmap_path)
        return {"roadmap_updated": False, "papers_integrated": 0, "breakthroughs_added": 0, "defects_updated": 0}

    content = roadmap_file.read_text(encoding="utf-8")
    original = content

    # 三个维度的更新
    content = update_papers_section(content, papers_dicts)
    content = update_breakthroughs_section(content, papers_dicts)
    content = update_defect_section(content, papers_dicts)

    # 更新元信息
    report_meta = {"scan_date": time.strftime("%Y-%m-%d")}
    content = update_roadmap_metadata(content, report_meta)

    # 检查是否有变更
    if content != original:
        if mode == "auto":
            roadmap_file.write_text(content, encoding="utf-8")
            logger.info("INTEGRATE: 路线图已更新并写入")
        else:
            logger.info("INTEGRATE: 路线图有变更（suggest模式，未写入）")

    # 统计变更
    import re
    existing_ids = set(re.findall(r"https?://arxiv\.org/abs/([\d]+\.[\d]+(?:v\d+)?)", original))
    new_ids = set(re.findall(r"https?://arxiv\.org/abs/([\d]+\.[\d]+(?:v\d+)?)", content))
    added_ids = new_ids - existing_ids

    return {
        "roadmap_updated": content != original,
        "papers_integrated": len(added_ids),
        "breakthroughs_added": len(high) if high else 0,
        "defects_updated": sum(len(p.matched_defects) for p in candidates),
    }


# ═══════════════════════════════════════════════════════════
# REFLECT 阶段：洞察生成
# ═══════════════════════════════════════════════════════════

@dataclass
class TechRadarInsight:
    """技术雷达洞察（供Introspector消费）"""
    insight_id: str
    title: str
    description: str
    severity: str = "info"  # info/warning/critical
    evidence: Dict[str, Any] = field(default_factory=dict)
    recommendation: str = ""
    layer: str = "evolution"  # 固定为进化层
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "insight_id": self.insight_id,
            "title": self.title,
            "description": self.description,
            "severity": self.severity,
            "evidence": self.evidence,
            "recommendation": self.recommendation,
            "layer": self.layer,
            "created_at": self.created_at,
        }


def reflect(
    high: List[RadarPaper],
    medium: List[RadarPaper],
    result: RadarResult,
) -> List[TechRadarInsight]:
    """REFLECT阶段：基于扫描结果生成洞察（纯程序化，不消耗LLM TOKEN）。

    洞察类型：
    1. 方向覆盖洞察 — 哪些方向有新论文、哪些方向持续空白
    2. 缺陷覆盖洞察 — 哪些缺陷被论文命中、哪些缺陷长期无进展
    3. 高相关论文洞察 — 每篇高相关论文生成一条洞察
    4. 扫描统计洞察 — 本轮扫描整体统计
    """
    insights: List[TechRadarInsight] = []
    ts = int(time.time())

    # 1. 方向覆盖洞察
    all_papers = high + medium
    covered_dirs = set()
    for p in all_papers:
        covered_dirs.update(p.matched_directions)

    config = _load_config()
    all_dirs = {d["id"] for d in config.get("directions", [])}
    uncovered_dirs = all_dirs - covered_dirs

    if uncovered_dirs:
        insights.append(TechRadarInsight(
            insight_id=f"radar_dir_gap_{ts}",
            title="方向覆盖缺口",
            description=f"本轮扫描未发现以下方向的论文: {', '.join(uncovered_dirs)}",
            severity="warning",
            evidence={"uncovered_directions": list(uncovered_dirs), "covered_directions": list(covered_dirs)},
            recommendation="考虑调整搜索关键词或扩展搜索范围",
        ))

    # 2. 缺陷覆盖洞察
    covered_defects = set()
    for p in all_papers:
        covered_defects.update(p.matched_defects)

    # 21个缺陷中未覆盖的
    all_defect_ids = set(range(1, 22))
    uncovered_defects = all_defect_ids - covered_defects

    if len(uncovered_defects) > 10:
        insights.append(TechRadarInsight(
            insight_id=f"radar_defect_gap_{ts}",
            title="缺陷覆盖不足",
            description=f"21个缺陷中仅{len(covered_defects)}个被论文命中，{len(uncovered_defects)}个未覆盖",
            severity="warning",
            evidence={"covered_count": len(covered_defects), "uncovered_count": len(uncovered_defects)},
            recommendation="检查缺陷关键词是否需要更新或扩展",
        ))

    # 3. 高相关论文洞察（每篇生成一条，最多5条）
    for i, p in enumerate(high[:5]):
        insights.append(TechRadarInsight(
            insight_id=f"radar_high_{p.arxiv_id.replace('.', '_')}_{ts}",
            title=f"高相关论文: {p.title[:60]}",
            description=(
                f"评分={p.relevance_score:.3f}, "
                f"方向={','.join(p.matched_directions)}, "
                f"缺陷={','.join(f'#{d}' for d in p.matched_defects)}"
            ),
            severity="info",
            evidence=p.to_dict(),
            recommendation=f"建议深入分析该论文对缺陷#{p.matched_defects[0] if p.matched_defects else '?'}的改进价值",
        ))

    # 4. 扫描统计洞察
    insights.append(TechRadarInsight(
        insight_id=f"radar_stats_{ts}",
        title="技术雷达扫描统计",
        description=(
            f"本轮扫描: 总={result.papers_found}, "
            f"高={result.papers_high}, 中={result.papers_medium}, 低={result.papers_low}, "
            f"集成={result.papers_integrated}篇"
        ),
        severity="info",
        evidence=result.to_dict(),
    ))

    logger.info("REFLECT: 生成 %d 条洞察", len(insights))
    return insights


# ═══════════════════════════════════════════════════════════
# TechRadarLoop 主闭环
# ═══════════════════════════════════════════════════════════

class TechRadarLoop:
    """技术雷达自进化闭环 — OBSERVE → SCORE → INTEGRATE → REFLECT。

    可独立运行，也可被AutoEvolver调度。
    不继承LoopTemplate以避免对Oh-My-Paw的强依赖，
    但保持接口兼容（run方法签名一致）。
    """

    name: str = "TechRadar"
    description: str = "技术雷达自进化闭环：搜索→评分→集成→洞察"

    def __init__(
        self,
        config_path: Optional[str] = None,
        roadmap_path: Optional[str] = None,
        processed_file: Optional[str] = None,
        integrate_mode: str = "auto",
    ) -> None:
        self.config_path = config_path
        self.roadmap_path = roadmap_path
        self.processed_file = processed_file or str(
            _PROJECT_ROOT / "tech_radar_reports" / "processed_papers.json"
        )
        self.integrate_mode = integrate_mode
        self._config: Optional[dict] = None
        self._processed_ids: Optional[set] = None

    @property
    def config(self) -> dict:
        if self._config is None:
            self._config = _load_config(self.config_path)
        return self._config

    @property
    def processed_ids(self) -> set:
        if self._processed_ids is None:
            self._processed_ids = self._load_processed_ids()
        return self._processed_ids

    def _load_processed_ids(self) -> set:
        """加载已处理论文ID集合（防重复探索）"""
        path = Path(self.processed_file)
        if not path.exists():
            return set()
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return set(data.get("processed_ids", []))
        except Exception:
            return set()

    def _save_processed_ids(self, new_ids: set) -> None:
        """保存已处理论文ID"""
        all_ids = self.processed_ids | new_ids
        path = Path(self.processed_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "last_updated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "total_count": len(all_ids),
            "processed_ids": sorted(all_ids),
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    async def run(self, objective: str = "", **kwargs: Any) -> Dict[str, Any]:
        """执行完整的技术雷达闭环。

        Args:
            objective: 可选目标描述（未使用，保持接口兼容）
            **kwargs: 可选参数
                - config_path: 覆盖配置路径
                - roadmap_path: 覆盖路线图路径
                - integrate_mode: 覆盖集成模式

        Returns:
            RadarResult.to_dict() 格式的结果
        """
        # 合并kwargs覆盖
        config_path = kwargs.get("config_path", self.config_path)
        roadmap_path = kwargs.get("roadmap_path", self.roadmap_path)
        integrate_mode = kwargs.get("integrate_mode", self.integrate_mode)

        if config_path:
            self._config = _load_config(config_path)

        result = RadarResult(scan_date=time.strftime("%Y-%m-%d"))

        # ── OBSERVE ──
        logger.info("=== TechRadarLoop: OBSERVE 阶段 ===")
        papers = observe(self.config, self.processed_ids)
        result.papers_found = len(papers)

        if not papers:
            logger.info("OBSERVE: 未发现新论文，闭环结束")
            return result.to_dict()

        # ── SCORE ──
        logger.info("=== TechRadarLoop: SCORE 阶段 ===")
        high, medium, low = score(papers, self.config)
        result.papers_high = len(high)
        result.papers_medium = len(medium)
        result.papers_low = len(low)
        result.papers = high + medium + low

        # 统计方向/缺陷覆盖
        for p in result.papers:
            for d in p.matched_directions:
                result.direction_summary[d] = result.direction_summary.get(d, 0) + 1
            for d in p.matched_defects:
                result.defect_summary[d] = result.defect_summary.get(d, 0) + 1

        # ── INTEGRATE ──
        logger.info("=== TechRadarLoop: INTEGRATE 阶段 ===")
        integrate_result = integrate(high, medium, roadmap_path, integrate_mode)
        result.roadmap_updated = integrate_result["roadmap_updated"]
        result.papers_integrated = integrate_result["papers_integrated"]
        result.breakthroughs_added = integrate_result["breakthroughs_added"]
        result.defects_updated = integrate_result["defects_updated"]

        # 保存已处理论文ID
        new_ids = {p.arxiv_id for p in result.papers}
        self._save_processed_ids(new_ids)

        # ── REFLECT ──
        logger.info("=== TechRadarLoop: REFLECT 阶段 ===")
        insights = reflect(high, medium, result)
        result.insights_generated = len(insights)

        # 将洞察写入Introspector（如果可用）
        self._publish_insights(insights)

        logger.info(
            "=== TechRadarLoop 完成: 总=%d, 高=%d, 中=%d, 低=%d, 集成=%d, 洞察=%d ===",
            result.papers_found, result.papers_high, result.papers_medium,
            result.papers_low, result.papers_integrated, result.insights_generated,
        )
        return result.to_dict()

    def _publish_insights(self, insights: List[TechRadarInsight]) -> None:
        """将洞察发布到EvolutionIntrospector（如果可用）"""
        try:
            from .introspector import EvolutionIntrospector, Insight, ReflectionType, InsightSeverity

            introspector = EvolutionIntrospector()
            for tri in insights:
                # 映射severity
                severity_map = {
                    "info": InsightSeverity.INFO,
                    "warning": InsightSeverity.WARNING,
                    "critical": InsightSeverity.CRITICAL,
                }
                insight = Insight(
                    insight_id=tri.insight_id,
                    reflection_type=ReflectionType.TECH_RADAR_DISCOVERY,  # 技术雷达发现洞察
                    severity=severity_map.get(tri.severity, InsightSeverity.INFO),
                    title=tri.title,
                    description=tri.description,
                    evidence=tri.evidence,
                    recommendation=tri.recommendation,
                    layer="evolution",
                )
                introspector._insights.append(insight)
            introspector._persist()
            logger.info("已发布 %d 条洞察到Introspector", len(insights))
        except Exception as e:
            logger.debug("Introspector不可用，洞察仅记录到日志: %s", e)

    def run_sync(self, **kwargs: Any) -> Dict[str, Any]:
        """同步运行闭环（方便脚本调用）"""
        import asyncio
        return asyncio.run(self.run(**kwargs))