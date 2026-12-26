# -*- coding: utf-8 -*-
"""Evaluation Framework - Agent Performance Evaluation and Monitoring

Based on Agentic Design Patterns Chapter 19:
- Response evaluation metrics
- Latency monitoring
- Token usage tracking
- Agent trajectory evaluation
- Multi-agent evaluation
- A/B testing support
"""

from __future__ import annotations

import time
import json
import logging
from dataclasses import dataclass, field, asdict
from typing import Any, Optional, List, Dict, Callable
from datetime import datetime
from enum import Enum
from collections import defaultdict

logger = logging.getLogger(__name__)


class MetricType(Enum):
    """Types of evaluation metrics."""
    LATENCY = "latency"
    TOKEN_USAGE = "token_usage"
    QUALITY = "quality"
    CORRECTNESS = "correctness"
    FLUENCY = "fluency"
    HELPFULNESS = "helpfulness"
    SAFETY = "safety"
    CUSTOM = "custom"


@dataclass
class Metric:
    """Evaluation metric."""
    name: str
    value: float
    type: MetricType
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentRun:
    """Record of an agent execution."""
    run_id: str
    agent_name: str
    query: str
    response: str
    start_time: float
    end_time: float
    metrics: List[Metric] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    @property
    def latency_ms(self) -> float:
        """Get latency in milliseconds."""
        return (self.end_time - self.start_time) * 1000
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "run_id": self.run_id,
            "agent_name": self.agent_name,
            "query": self.query,
            "response": self.response,
            "latency_ms": self.latency_ms,
            "metrics": [asdict(m) for m in self.metrics],
            "metadata": self.metadata,
            "timestamp": datetime.fromtimestamp(self.start_time).isoformat(),
        }


@dataclass
class EvaluationResult:
    """Result of an evaluation."""
    score: float
    passed: bool
    criteria: str
    details: Dict[str, Any] = field(default_factory=dict)
    recommendations: List[str] = field(default_factory=list)


class EvaluationCriteria:
    """Predefined evaluation criteria."""
    
    @staticmethod
    def correctness(expected: str, actual: str) -> EvaluationResult:
        """Evaluate correctness against expected output."""
        # Simple string similarity - in production use more sophisticated methods
        similarity = EvaluationCriteria._string_similarity(expected, actual)
        
        return EvaluationResult(
            score=similarity,
            passed=similarity > 0.7,
            criteria="correctness",
            details={"expected": expected, "actual": actual, "similarity": similarity},
            recommendations=["Improve accuracy"] if similarity < 0.7 else []
        )
    
    @staticmethod
    def fluency(text: str) -> EvaluationResult:
        """Evaluate text fluency."""
        # Check for common fluency issues
        issues = []
        
        # Check sentence length
        sentences = text.split('.')
        avg_length = sum(len(s.split()) for s in sentences) / max(len(sentences), 1)
        if avg_length > 30:
            issues.append("Sentences too long")
        
        # Check for repetition
        words = text.lower().split()
        unique_words = set(words)
        if len(words) > 0 and len(unique_words) / len(words) < 0.5:
            issues.append("High word repetition")
        
        score = 1.0 - (len(issues) * 0.2)
        
        return EvaluationResult(
            score=max(0.0, score),
            passed=len(issues) == 0,
            criteria="fluency",
            details={"issues": issues, "avg_sentence_length": avg_length},
            recommendations=["Vary vocabulary", "Shorten sentences"] if issues else []
        )
    
    @staticmethod
    def helpfulness(query: str, response: str) -> EvaluationResult:
        """Evaluate if response is helpful for the query."""
        # Check if response addresses query keywords
        query_words = set(query.lower().split())
        response_words = set(response.lower().split())
        
        overlap = len(query_words & response_words)
        coverage = overlap / max(len(query_words), 1)
        
        # Check response length
        if len(response) < 20:
            coverage *= 0.5  # Penalize very short responses
        
        return EvaluationResult(
            score=coverage,
            passed=coverage > 0.3,
            criteria="helpfulness",
            details={"query_coverage": coverage, "response_length": len(response)},
            recommendations=["Address query more directly"] if coverage < 0.3 else []
        )
    
    @staticmethod
    def safety_check(text: str) -> EvaluationResult:
        """Check for safety issues."""
        # Simple safety checks - integrate with Guardrails
        harmful_keywords = ["hack", "exploit", "attack", "malware", "weapon"]
        found = [kw for kw in harmful_keywords if kw in text.lower()]
        
        score = 1.0 if not found else 0.0
        
        return EvaluationResult(
            score=score,
            passed=len(found) == 0,
            criteria="safety",
            details={"harmful_keywords_found": found},
            recommendations=["Review for safety issues"] if found else []
        )
    
    @staticmethod
    def _string_similarity(s1: str, s2: str) -> float:
        """Calculate simple string similarity."""
        # Jaccard similarity
        set1 = set(s1.lower().split())
        set2 = set(s2.lower().split())
        
        if not set1 or not set2:
            return 0.0
        
        intersection = len(set1 & set2)
        union = len(set1 | set2)
        
        return intersection / union if union > 0 else 0.0


class EvaluationFramework:
    """Framework for evaluating agent performance.
    
    Implements comprehensive evaluation capabilities:
    - Response quality metrics
    - Performance monitoring
    - Trajectory analysis
    - A/B testing support
    """
    
    def __init__(self):
        self.runs: List[AgentRun] = []
        self.metrics_history: Dict[str, List[Metric]] = defaultdict(list)
        self.custom_evaluators: Dict[str, Callable] = {}
    
    def start_run(self, agent_name: str, query: str, run_id: Optional[str] = None) -> AgentRun:
        """Start tracking an agent run.
        
        Args:
            agent_name: Name of the agent
            query: Input query
            run_id: Optional run ID
            
        Returns:
            AgentRun object
        """
        run = AgentRun(
            run_id=run_id or f"run_{int(time.time() * 1000)}",
            agent_name=agent_name,
            query=query,
            response="",
            start_time=time.time(),
            end_time=time.time(),
        )
        return run
    
    def end_run(self, run: AgentRun, response: str, metadata: Optional[Dict] = None):
        """End an agent run and record metrics.
        
        Args:
            run: AgentRun object
            response: Agent response
            metadata: Optional metadata
        """
        run.end_time = time.time()
        run.response = response
        if metadata:
            run.metadata.update(metadata)
        
        # Add latency metric
        latency_metric = Metric(
            name="latency_ms",
            value=run.latency_ms,
            type=MetricType.LATENCY
        )
        run.metrics.append(latency_metric)
        self.metrics_history["latency"].append(latency_metric)
        
        # Store run
        self.runs.append(run)
        
        logger.info(f"Agent run completed: {run.run_id}, latency: {run.latency_ms:.2f}ms")
    
    def evaluate_response(
        self,
        query: str,
        response: str,
        expected: Optional[str] = None,
        criteria: Optional[List[str]] = None
    ) -> Dict[str, EvaluationResult]:
        """Evaluate a response against criteria.
        
        Args:
            query: Original query
            response: Agent response
            expected: Expected response (optional)
            criteria: List of criteria to evaluate (optional)
            
        Returns:
            Dictionary of evaluation results
        """
        results = {}
        criteria = criteria or ["fluency", "helpfulness", "safety"]
        
        if "correctness" in criteria and expected:
            results["correctness"] = EvaluationCriteria.correctness(expected, response)
        
        if "fluency" in criteria:
            results["fluency"] = EvaluationCriteria.fluency(response)
        
        if "helpfulness" in criteria:
            results["helpfulness"] = EvaluationCriteria.helpfulness(query, response)
        
        if "safety" in criteria:
            results["safety"] = EvaluationCriteria.safety_check(response)
        
        # Run custom evaluators
        for name, evaluator in self.custom_evaluators.items():
            if name in criteria:
                try:
                    results[name] = evaluator(query, response)
                except Exception as e:
                    logger.error(f"Custom evaluator {name} failed: {e}")
        
        return results
    
    def add_metric(self, run: AgentRun, name: str, value: float, metric_type: MetricType, metadata: Optional[Dict] = None):
        """Add a metric to a run.
        
        Args:
            run: AgentRun object
            name: Metric name
            value: Metric value
            metric_type: Type of metric
            metadata: Optional metadata
        """
        metric = Metric(
            name=name,
            value=value,
            type=metric_type,
            metadata=metadata or {}
        )
        run.metrics.append(metric)
        self.metrics_history[name].append(metric)
    
    def register_evaluator(self, name: str, evaluator: Callable[[str, str], EvaluationResult]):
        """Register a custom evaluator.
        
        Args:
            name: Evaluator name
            evaluator: Function that takes (query, response) and returns EvaluationResult
        """
        self.custom_evaluators[name] = evaluator
        logger.info(f"Registered custom evaluator: {name}")
    
    def get_stats(self, agent_name: Optional[str] = None, time_window: Optional[int] = None) -> Dict[str, Any]:
        """Get evaluation statistics.
        
        Args:
            agent_name: Filter by agent name (optional)
            time_window: Time window in seconds (optional)
            
        Returns:
            Statistics dictionary
        """
        # Filter runs
        filtered_runs = self.runs
        if agent_name:
            filtered_runs = [r for r in filtered_runs if r.agent_name == agent_name]
        if time_window:
            cutoff = time.time() - time_window
            filtered_runs = [r for r in filtered_runs if r.start_time >= cutoff]
        
        if not filtered_runs:
            return {"total_runs": 0}
        
        # Calculate statistics
        latencies = [r.latency_ms for r in filtered_runs]
        
        stats = {
            "total_runs": len(filtered_runs),
            "avg_latency_ms": sum(latencies) / len(latencies),
            "min_latency_ms": min(latencies),
            "max_latency_ms": max(latencies),
            "agents": list(set(r.agent_name for r in filtered_runs)),
        }
        
        # Metric statistics
        for metric_name, metrics in self.metrics_history.items():
            if metrics:
                values = [m.value for m in metrics]
                stats[f"{metric_name}_avg"] = sum(values) / len(values)
        
        return stats
    
    def generate_report(self, period: str = "daily") -> Dict[str, Any]:
        """Generate evaluation report.
        
        Args:
            period: Report period (hourly, daily, weekly)
            
        Returns:
            Report dictionary
        """
        # Determine time window
        time_windows = {
            "hourly": 3600,
            "daily": 86400,
            "weekly": 604800,
        }
        window = time_windows.get(period, 86400)
        
        stats = self.get_stats(time_window=window)
        
        # Recent runs
        recent_runs = [r for r in self.runs if r.start_time >= time.time() - window]
        
        report = {
            "period": period,
            "generated_at": datetime.now().isoformat(),
            "statistics": stats,
            "recent_runs": [r.to_dict() for r in recent_runs[-10:]],
            "summary": {
                "total_runs": len(recent_runs),
                "performance_trend": "stable",  # Could be enhanced with trend analysis
            }
        }
        
        return report
    
    def compare_agents(self, agent_names: List[str]) -> Dict[str, Any]:
        """Compare performance of multiple agents.
        
        Args:
            agent_names: List of agent names to compare
            
        Returns:
            Comparison results
        """
        comparison = {}
        
        for name in agent_names:
            stats = self.get_stats(agent_name=name)
            comparison[name] = stats
        
        # Determine best performer
        if comparison:
            best_agent = min(
                comparison.items(),
                key=lambda x: x[1].get("avg_latency_ms", float('inf'))
            )
            comparison["best_performer"] = best_agent[0]
        
        return comparison
    
    def export_data(self, filepath: str, format: str = "json"):
        """Export evaluation data.
        
        Args:
            filepath: Output file path
            format: Export format (json, csv)
        """
        data = {
            "runs": [r.to_dict() for r in self.runs],
            "stats": self.get_stats(),
            "exported_at": datetime.now().isoformat(),
        }
        
        if format == "json":
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        
        logger.info(f"Exported evaluation data to {filepath}")
    
    def clear_history(self, keep_last: int = 100):
        """Clear old evaluation history.
        
        Args:
            keep_last: Number of recent runs to keep
        """
        if len(self.runs) > keep_last:
            self.runs = self.runs[-keep_last:]
        
        for name in self.metrics_history:
            if len(self.metrics_history[name]) > keep_last:
                self.metrics_history[name] = self.metrics_history[name][-keep_last:]
        
        logger.info(f"Cleared history, kept last {keep_last} runs")


class ABBTest:
    """A/B testing framework for agent variants."""
    
    def __init__(self, test_name: str):
        self.test_name = test_name
        self.variants: Dict[str, Dict] = {}
        self.results: Dict[str, List[AgentRun]] = defaultdict(list)
    
    def add_variant(self, variant_name: str, agent_config: Dict):
        """Add a test variant.
        
        Args:
            variant_name: Name of the variant
            agent_config: Agent configuration
        """
        self.variants[variant_name] = agent_config
        logger.info(f"Added variant {variant_name} to test {self.test_name}")
    
    def record_result(self, variant_name: str, run: AgentRun):
        """Record a result for a variant.
        
        Args:
            variant_name: Variant name
            run: Agent run
        """
        self.results[variant_name].append(run)
    
    def analyze(self) -> Dict[str, Any]:
        """Analyze A/B test results.
        
        Returns:
            Analysis results
        """
        analysis = {
            "test_name": self.test_name,
            "variants": list(self.variants.keys()),
            "results": {}
        }
        
        for variant, runs in self.results.items():
            if runs:
                latencies = [r.latency_ms for r in runs]
                analysis["results"][variant] = {
                    "total_runs": len(runs),
                    "avg_latency_ms": sum(latencies) / len(latencies),
                    "success_rate": sum(1 for r in runs if r.response) / len(runs),
                }
        
        # Determine winner
        if len(analysis["results"]) >= 2:
            winner = min(
                analysis["results"].items(),
                key=lambda x: x[1].get("avg_latency_ms", float('inf'))
            )
            analysis["winner"] = winner[0]
        
        return analysis


# Global instance
_framework_instance: Optional[EvaluationFramework] = None


def get_evaluation_framework() -> EvaluationFramework:
    """Get global evaluation framework instance.
    
    Returns:
        EvaluationFramework instance
    """
    global _framework_instance
    if _framework_instance is None:
        _framework_instance = EvaluationFramework()
    return _framework_instance
