#!/usr/bin/env python3
"""
RoutingHistory - 路由历史记录

记录和管理路由历史数据，用于分析和优化。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class RoutingRecord:
    """单条路由记录"""
    id: str
    timestamp: datetime
    prompt: str
    complexity: str
    task_type: str
    selected_model: str
    target_model: str
    success: bool
    latency_ms: float
    error: Optional[str] = None
    fallback_used: bool = False


class HistoryStore:
    """
    历史数据存储
    
    持久化路由历史记录。
    """

    def __init__(self, storage_path: Optional[str] = None):
        """
        初始化历史存储
        
        Args:
            storage_path: 存储路径
        """
        if storage_path is None:
            storage_path = Path.home() / ".xingzierai" / "routing_history.json"
        
        self.storage_path = Path(storage_path)
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        
        self.records: List[RoutingRecord] = []
        self._load_records()

    def _load_records(self):
        """从文件加载记录"""
        try:
            if self.storage_path.exists():
                with open(self.storage_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    for item in data:
                        self.records.append(RoutingRecord(
                            id=item['id'],
                            timestamp=datetime.fromisoformat(item['timestamp']),
                            prompt=item['prompt'],
                            complexity=item['complexity'],
                            task_type=item['task_type'],
                            selected_model=item['selected_model'],
                            target_model=item['target_model'],
                            success=item['success'],
                            latency_ms=item['latency_ms'],
                            error=item.get('error'),
                            fallback_used=item.get('fallback_used', False)
                        ))
        except Exception as e:
            logger.warning(f"Failed to load routing history: {e}")
            self.records = []

    def _save_records(self):
        """保存记录到文件"""
        try:
            # 只保留最近 10000 条记录
            if len(self.records) > 10000:
                self.records = self.records[-10000:]
            
            data = []
            for record in self.records:
                data.append({
                    'id': record.id,
                    'timestamp': record.timestamp.isoformat(),
                    'prompt': record.prompt,
                    'complexity': record.complexity,
                    'task_type': record.task_type,
                    'selected_model': record.selected_model,
                    'target_model': record.target_model,
                    'success': record.success,
                    'latency_ms': record.latency_ms,
                    'error': record.error,
                    'fallback_used': record.fallback_used
                })
            
            with open(self.storage_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save routing history: {e}")

    def add_record(self, record: RoutingRecord):
        """添加记录"""
        self.records.append(record)
        self._save_records()

    def get_records(
        self,
        limit: int = 100,
        model: Optional[str] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
    ) -> List[RoutingRecord]:
        """
        获取记录
        
        Args:
            limit: 返回数量限制
            model: 过滤模型
            start_time: 开始时间
            end_time: 结束时间
            
        Returns:
            List[RoutingRecord]: 记录列表
        """
        filtered = self.records
        
        if model:
            filtered = [r for r in filtered if r.selected_model == model]
        
        if start_time:
            filtered = [r for r in filtered if r.timestamp >= start_time]
        
        if end_time:
            filtered = [r for r in filtered if r.timestamp <= end_time]
        
        # 按时间倒序
        filtered = sorted(filtered, key=lambda r: r.timestamp, reverse=True)
        
        return filtered[:limit]

    def get_recent_switches(self, limit: int = 20) -> List[RoutingRecord]:
        """获取最近的模型切换记录"""
        # 查找使用了 fallback 的记录
        return [
            r for r in self.records[-1000:]  # 只检查最近 1000 条
            if r.fallback_used or r.selected_model != r.target_model
        ][-limit:]


class AnalyticsEngine:
    """
    分析引擎
    
    分析路由历史数据，生成统计信息。
    """

    def __init__(self, history_store: HistoryStore):
        """
        初始化分析引擎
        
        Args:
            history_store: 历史存储
        """
        self.history_store = history_store

    def get_daily_stats(self, days: int = 7) -> Dict[str, Any]:
        """
        获取每日统计
        
        Args:
            days: 天数
            
        Returns:
            Dict: 每日统计数据
        """
        start_time = datetime.now() - timedelta(days=days)
        records = self.history_store.get_records(start_time=start_time)
        
        stats = {
            "total_requests": len(records),
            "successful_requests": sum(1 for r in records if r.success),
            "failed_requests": sum(1 for r in records if not r.success),
            "success_rate": 0.0,
            "model_usage": {},
            "complexity_distribution": {},
            "avg_latency": 0.0,
        }
        
        if not records:
            return stats
        
        # 计算成功率
        stats["success_rate"] = stats["successful_requests"] / stats["total_requests"]
        
        # 模型使用统计
        for record in records:
            model = record.selected_model
            stats["model_usage"][model] = stats["model_usage"].get(model, 0) + 1
        
        # 复杂度分布
        for record in records:
            complexity = record.complexity
            stats["complexity_distribution"][complexity] = (
                stats["complexity_distribution"].get(complexity, 0) + 1
            )
        
        # 平均延迟
        total_latency = sum(r.latency_ms for r in records)
        stats["avg_latency"] = total_latency / len(records)
        
        return stats

    def get_hourly_distribution(self, hours: int = 24) -> List[Dict[str, Any]]:
        """
        获取每小时请求分布
        
        Args:
            hours: 小时数
            
        Returns:
            List: 每小时统计数据
        """
        start_time = datetime.now() - timedelta(hours=hours)
        records = self.history_store.get_records(start_time=start_time)
        
        # 按小时分组
        hourly_data = {}
        for record in records:
            hour_key = record.timestamp.strftime("%Y-%m-%d %H:00")
            if hour_key not in hourly_data:
                hourly_data[hour_key] = {
                    "hour": hour_key,
                    "total": 0,
                    "success": 0,
                    "local": 0,
                    "cloud": 0,
                }
            
            hourly_data[hour_key]["total"] += 1
            if record.success:
                hourly_data[hour_key]["success"] += 1
            
            if "local" in record.selected_model.lower() or "ollama" in record.selected_model.lower():
                hourly_data[hour_key]["local"] += 1
            else:
                hourly_data[hour_key]["cloud"] += 1
        
        return sorted(hourly_data.values(), key=lambda x: x["hour"])

    def get_cost_analysis(self) -> Dict[str, Any]:
        """
        获取成本分析
        
        Returns:
            Dict: 成本分析数据
        """
        # 假设成本
        COST_PER_CALL = {
            "local": 0.0,  # 本地免费
            "cloud": 0.01,  # 云端每次 $0.01
        }
        
        records = self.history_store.get_records(limit=10000)
        
        local_calls = 0
        cloud_calls = 0
        
        for record in records:
            if "local" in record.selected_model.lower() or "ollama" in record.selected_model.lower():
                local_calls += 1
            else:
                cloud_calls += 1
        
        total_cost = cloud_calls * COST_PER_CALL["cloud"]
        potential_cost = (local_calls + cloud_calls) * COST_PER_CALL["cloud"]
        savings = potential_cost - total_cost
        
        return {
            "local_calls": local_calls,
            "cloud_calls": cloud_calls,
            "total_cost_usd": round(total_cost, 4),
            "potential_cost_usd": round(potential_cost, 4),
            "savings_usd": round(savings, 4),
            "savings_percentage": round(savings / potential_cost * 100, 1) if potential_cost > 0 else 0,
        }


class RoutingHistory:
    """
    路由历史管理器
    
    整合历史存储和分析引擎。
    """

    def __init__(self, storage_path: Optional[str] = None):
        """
        初始化路由历史管理器
        
        Args:
            storage_path: 存储路径
        """
        import uuid
        
        self.history_store = HistoryStore(storage_path)
        self.analytics = AnalyticsEngine(self.history_store)
        
        logger.info("RoutingHistory: 初始化完成")

    def record_routing(
        self,
        prompt: str,
        complexity: str,
        task_type: str,
        selected_model: str,
        target_model: str,
        success: bool,
        latency_ms: float,
        error: Optional[str] = None,
    ):
        """
        记录一次路由
        
        Args:
            prompt: 用户问题
            complexity: 复杂度
            task_type: 任务类型
            selected_model: 实际使用的模型
            target_model: 目标模型
            success: 是否成功
            latency_ms: 延迟
            error: 错误信息
        """
        import uuid
        
        record = RoutingRecord(
            id=str(uuid.uuid4()),
            timestamp=datetime.now(),
            prompt=prompt,
            complexity=complexity,
            task_type=task_type,
            selected_model=selected_model,
            target_model=target_model,
            success=success,
            latency_ms=latency_ms,
            error=error,
            fallback_used=selected_model != target_model,
        )
        
        self.history_store.add_record(record)

    def get_switch_history(self, limit: int = 20) -> List[Dict[str, Any]]:
        """
        获取切换历史
        
        Args:
            limit: 返回数量
            
        Returns:
            List: 切换历史列表
        """
        records = self.history_store.get_recent_switches(limit)
        
        return [
            {
                "id": r.id,
                "timestamp": r.timestamp.isoformat(),
                "fromModel": r.target_model,
                "toModel": r.selected_model,
                "reason": r.error or "fallback" if r.fallback_used else "auto",
            }
            for r in records
        ]

    def get_daily_stats(self, days: int = 7) -> Dict[str, Any]:
        """获取每日统计"""
        return self.analytics.get_daily_stats(days)

    def get_hourly_distribution(self, hours: int = 24) -> List[Dict[str, Any]]:
        """获取每小时分布"""
        return self.analytics.get_hourly_distribution(hours)

    def get_cost_analysis(self) -> Dict[str, Any]:
        """获取成本分析"""
        return self.analytics.get_cost_analysis()


# 全局单例
_history: Optional[RoutingHistory] = None


def get_routing_history() -> RoutingHistory:
    """获取全局路由历史实例"""
    global _history
    if _history is None:
        _history = RoutingHistory()
    return _history


__all__ = [
    "RoutingHistory",
    "HistoryStore",
    "AnalyticsEngine",
    "RoutingRecord",
    "get_routing_history",
]
