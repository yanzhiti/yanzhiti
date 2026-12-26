# -*- coding: utf-8 -*-
"""SAI Monitor — Superhuman Adaptive Intelligence 核心指标追踪.

驱动来源：Yann LeCun SAI 框架
核心理念：不追求拟人认知，专注跨域问题解决速度

关键指标：
1. Adaptation Speed（适应速度）— ΔPerformance / ΔTime × ΔDomainCount
2. Domain Count（跨域数量）— 系统能处理的不同任务域
3. Performance Gain（性能增益）— 相比基线的提升幅度

SAI 能力等级：
- Superhuman: score >= 5.0（超越人类适应速度）
- Advanced: score >= 3.0（高级适应能力）
- Adaptive: score >= 1.5（基础适应能力）
- Basic: score < 1.5（初始适应阶段）

人类弱势领域优先：
- 能源网络优化、分子结构预测、供应链优化、金融风控
- 这些领域人类天然弱势，SAI 优势明显
"""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)


@dataclass
class SAIScore:
    """SAI 综合评分."""
    score: float = 0.0
    level: str = "Basic"
    description: str = "初始适应阶段"
    
    # 核心指标
    adaptation_speed: float = 0.0  # 适应速度
    domain_count: int = 0          # 跨域数量
    performance_gain: float = 0.0  # 性能增益
    
    # 辅助指标
    total_tasks: int = 0
    successful_tasks: int = 0
    success_rate: float = 0.0
    
    # 元数据
    calculated_at: float = field(default_factory=time.time)
    
    def to_dict(self) -> dict:
        return {
            "score": round(self.score, 3),
            "level": self.level,
            "description": self.description,
            "metrics": {
                "adaptation_speed": round(self.adaptation_speed, 3),
                "domain_count": self.domain_count,
                "performance_gain": round(self.performance_gain, 3),
            },
            "tasks": {
                "total": self.total_tasks,
                "successful": self.successful_tasks,
                "success_rate": round(self.success_rate, 3),
            },
            "calculated_at": self.calculated_at,
        }


@dataclass
class TaskResult:
    """任务结果 — 用于计算 SAI 指标."""
    task_id: str
    domain: str                    # 任务域（energy/finance/healthcare/manufacturing/logistics/code/chat）
    performance: float             # 0-1 性能得分
    timestamp: float = field(default_factory=time.time)
    cost: float = 0.0
    latency_ms: float = 0.0
    was_successful: bool = True
    metadata: dict = field(default_factory=dict)


class DomainClassifier:
    """域分类器 — 自动识别任务属于哪个域.
    
    人类弱势领域（SAI 优先）：
    - energy: 能源网络优化、电网调度、可再生能源分配
    - finance: 金融风控、欺诈检测、市场预测
    - healthcare: 医疗诊断、药物发现、分子结构预测
    - manufacturing: 质量控制、生产优化、供应链管理
    - logistics: 物流路径、库存管理、配送优化
    
    人类中性领域：
    - code: 代码生成、重构建议、自动编程
    - analysis: 数据分析、报告生成、趋势预测
    
    人类强势领域（SAI 劣势）：
    - chat: 日常闲聊、情感交流、创意写作
    - translation: 语言翻译、文化理解
    """
    
    # 域关键词映射
    DOMAIN_KEYWORDS = {
        "energy": ["能源", "电网", "电力", "可再生能源", "太阳能", "风能", "储能", "energy", "power", "grid"],
        "finance": ["金融", "风控", "欺诈", "市场", "股票", "投资", "finance", "risk", "fraud", "market"],
        "healthcare": ["医疗", "诊断", "药物", "分子", "基因", "healthcare", "medical", "drug", "molecule"],
        "manufacturing": ["制造", "生产", "质量", "供应链", "manufacturing", "production", "quality"],
        "logistics": ["物流", "配送", "库存", "路径", "logistics", "delivery", "inventory", "route"],
        "code": ["代码", "编程", "重构", "code", "programming", "refactor", "function", "class"],
        "analysis": ["分析", "数据", "报告", "趋势", "analysis", "data", "report", "trend"],
        "chat": ["聊天", "闲聊", "故事", "创意", "chat", "story", "creative", "fun"],
        "translation": ["翻译", "语言", "文化", "translation", "language", "culture"],
    }
    
    def classify(self, context: dict) -> str:
        """根据上下文分类任务域."""
        # 优先使用显式指定的域
        if "domain" in context:
            return context["domain"]
        
        # 从工具名和参数推断
        text = f"{context.get('tool_name', '')} {context.get('args', {})}".lower()
        
        # 计算每个域的匹配分数
        scores = {}
        for domain, keywords in self.DOMAIN_KEYWORDS.items():
            score = sum(1 for kw in keywords if kw in text)
            if score > 0:
                scores[domain] = score
        
        if not scores:
            return "chat"  # 默认域
        
        # 返回最高分的域
        return max(scores, key=scores.get)


class SAIMonitor:
    """SAI 适应速度监控 — 核心指标追踪.
    
    核心公式（对数平滑版）：
    AdaptationSpeed = ΔPerformance / log(1 + ΔTime_seconds) × log(1 + ΔDomainCount)
    
    为什么用对数平滑：
    - 原始公式时间维度过小（毫秒级），导致适应速度爆炸
    - 对数平滑后，时间/域数量的边际效应递减，更符合实际
    - 避免早期少量数据导致指标失真
    """
    
    # SAI 能力等级阈值
    LEVEL_THRESHOLDS = {
        "Superhuman": 5.0,
        "Advanced": 3.0,
        "Adaptive": 1.5,
        "Basic": 0.0,
    }
    
    LEVEL_DESCRIPTIONS = {
        "Superhuman": "超越人类适应速度",
        "Advanced": "高级适应能力",
        "Adaptive": "基础适应能力",
        "Basic": "初始适应阶段",
    }
    
    def __init__(self, window_size: int = 100):
        self._window_size = window_size
        self._task_results: deque[TaskResult] = deque(maxlen=1000)
        self._domain_classifier = DomainClassifier()
        
        # 缓存的 SAI 评分
        self._cached_score: Optional[SAIScore] = None
        self._cache_timestamp: float = 0.0
        self._cache_ttl: float = 5.0  # 5秒缓存
        
        # 统计
        self._record_count = 0
    
    def record_task(self, context: dict, result: Any, success: bool, cost: float = 0.0, latency_ms: float = 0.0) -> None:
        """记录任务结果 — 计算 SAI 指标.
        
        Args:
            context: 决策上下文
            result: 执行结果
            success: 是否成功
            cost: 成本（美元）
            latency_ms: 延迟（毫秒）
        """
        # 分类任务域
        domain = self._domain_classifier.classify(context)
        
        # 估算性能得分（基于成功率和质量）
        performance = 1.0 if success else 0.0
        if isinstance(result, dict) and "quality" in result:
            performance = result["quality"]
        
        # 创建任务结果
        task_result = TaskResult(
            task_id=f"{domain}_{self._record_count}",
            domain=domain,
            performance=performance,
            cost=cost,
            latency_ms=latency_ms,
            was_successful=success,
            metadata={"context": context},
        )
        
        self._task_results.append(task_result)
        self._record_count += 1
        
        # 使缓存失效
        self._cached_score = None
    
    def get_sai_score(self) -> SAIScore:
        """获取 SAI 综合评分（带缓存）."""
        now = time.time()
        
        # 检查缓存
        if self._cached_score and (now - self._cache_timestamp) < self._cache_ttl:
            return self._cached_score
        
        # 计算新的评分
        score = self._calculate_sai_score()
        
        # 更新缓存
        self._cached_score = score
        self._cache_timestamp = now
        
        return score
    
    def _calculate_sai_score(self) -> SAIScore:
        """计算 SAI 综合评分."""
        if not self._task_results:
            return SAIScore()
        
        # 取最近 window_size 条记录
        recent = list(self._task_results)[-self._window_size:]
        
        # 1. 计算适应速度
        adaptation_speed = self._calculate_adaptation_speed(recent)
        
        # 2. 计算跨域数量
        domains = set(r.domain for r in recent)
        domain_count = len(domains)
        
        # 3. 计算性能增益
        performance_gain = self._calculate_performance_gain(recent)
        
        # 4. 计算成功率
        successful = [r for r in recent if r.was_successful]
        success_rate = len(successful) / len(recent) if recent else 0.0
        
        # 5. 计算综合评分
        # SAI Score = AdaptationSpeed × log(1 + DomainCount) × (1 + PerformanceGain)
        score = adaptation_speed * math.log(1 + domain_count) * (1 + performance_gain)
        
        # 6. 确定等级
        level = self._classify_level(score)
        
        return SAIScore(
            score=score,
            level=level,
            description=self.LEVEL_DESCRIPTIONS[level],
            adaptation_speed=adaptation_speed,
            domain_count=domain_count,
            performance_gain=performance_gain,
            total_tasks=len(recent),
            successful_tasks=len(successful),
            success_rate=success_rate,
        )
    
    def _calculate_adaptation_speed(self, results: list[TaskResult]) -> float:
        """计算适应速度 — SAI 核心指标（对数平滑版）.
        
        公式: AdaptationSpeed = ΔPerformance / log(1 + ΔTime_seconds) × log(1 + ΔDomainCount)
        """
        if len(results) < 2:
            return 0.0
        
        # 性能提升
        first_perf = results[0].performance
        last_perf = results[-1].performance
        delta_performance = last_perf - first_perf
        
        # 时间跨度（秒）
        time_span = results[-1].timestamp - results[0].timestamp
        if time_span <= 0:
            return 0.0
        
        # 跨域数量
        domains = set(r.domain for r in results)
        domain_count = len(domains)
        
        # 对数平滑
        log_time = math.log(1 + time_span)
        log_domains = math.log(1 + domain_count)
        
        # 适应速度 = ΔPerformance / log(1 + ΔTime) × log(1 + ΔDomainCount)
        return (delta_performance / log_time) * log_domains
    
    def _calculate_performance_gain(self, results: list[TaskResult]) -> float:
        """计算性能增益 — 相比基线的提升幅度."""
        if len(results) < 5:
            return 0.0
        
        # 基线：前20%的平均性能
        baseline_count = max(1, len(results) // 5)
        baseline = sum(r.performance for r in results[:baseline_count]) / baseline_count
        
        # 当前：后20%的平均性能
        current_count = max(1, len(results) // 5)
        current = sum(r.performance for r in results[-current_count:]) / current_count
        
        # 增益 = (当前 - 基线) / 基线
        if baseline <= 0:
            return 0.0
        
        return (current - baseline) / baseline
    
    def _classify_level(self, score: float) -> str:
        """根据评分确定 SAI 等级."""
        for level, threshold in sorted(self.LEVEL_THRESHOLDS.items(), key=lambda x: x[1], reverse=True):
            if score >= threshold:
                return level
        return "Basic"
    
    def get_domain_stats(self) -> dict:
        """获取各域统计."""
        if not self._task_results:
            return {}
        
        recent = list(self._task_results)[-self._window_size:]
        
        stats = {}
        for domain in set(r.domain for r in recent):
            domain_results = [r for r in recent if r.domain == domain]
            successful = [r for r in domain_results if r.was_successful]
            
            stats[domain] = {
                "count": len(domain_results),
                "success_count": len(successful),
                "success_rate": len(successful) / len(domain_results) if domain_results else 0.0,
                "avg_performance": sum(r.performance for r in domain_results) / len(domain_results) if domain_results else 0.0,
                "avg_cost": sum(r.cost for r in domain_results) / len(domain_results) if domain_results else 0.0,
                "avg_latency_ms": sum(r.latency_ms for r in domain_results) / len(domain_results) if domain_results else 0.0,
            }
        
        return stats
    
    def get_human_weakness_domains(self) -> list[str]:
        """获取人类弱势领域（SAI 优先目标域）."""
        return ["energy", "finance", "healthcare", "manufacturing", "logistics"]
    
    def get_stats(self) -> dict:
        """获取 SAI 监控统计."""
        score = self.get_sai_score()
        
        return {
            "sai_score": score.to_dict(),
            "domain_stats": self.get_domain_stats(),
            "human_weakness_domains": self.get_human_weakness_domains(),
            "total_records": self._record_count,
            "window_size": self._window_size,
        }
