# -*- coding: utf-8 -*-
"""Learning & Adaptation - Online Learning and Self-Improvement

Based on Agentic Design Patterns Chapter 9:
- Online learning from feedback
- Experience replay and memory
- Strategy optimization
- Self-improvement mechanisms
- Adaptation to user preferences
"""

from __future__ import annotations

import json
import logging
import hashlib
from dataclasses import dataclass, field, asdict
from typing import Any, Optional, List, Dict, Callable, Tuple
from datetime import datetime
from collections import defaultdict
import random

logger = logging.getLogger(__name__)


@dataclass
class Experience:
    """A learning experience."""
    experience_id: str = field(default_factory=lambda: hashlib.md5(
        datetime.now().isoformat().encode()
    ).hexdigest()[:12])
    context: Dict[str, Any] = field(default_factory=dict)
    action: str = ""
    outcome: Dict[str, Any] = field(default_factory=dict)
    reward: float = 0.0
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "experience_id": self.experience_id,
            "context": self.context,
            "action": self.action,
            "outcome": self.outcome,
            "reward": self.reward,
            "timestamp": self.timestamp,
            "metadata": self.metadata
        }


@dataclass
class Strategy:
    """A learned strategy."""
    strategy_id: str = field(default_factory=lambda: str(hash(datetime.now())))
    name: str = ""
    description: str = ""
    conditions: Dict[str, Any] = field(default_factory=dict)
    actions: List[str] = field(default_factory=list)
    success_rate: float = 0.0
    usage_count: int = 0
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())
    
    def update_success_rate(self, success: bool):
        """Update success rate with new result."""
        self.usage_count += 1
        # Incremental average
        if success:
            self.success_rate = (
                (self.success_rate * (self.usage_count - 1) + 1.0) / self.usage_count
            )
        else:
            self.success_rate = (
                (self.success_rate * (self.usage_count - 1)) / self.usage_count
            )
        self.updated_at = datetime.now().isoformat()


class ExperienceBuffer:
    """Buffer for storing and sampling experiences."""
    
    def __init__(self, max_size: int = 10000):
        self.max_size = max_size
        self.experiences: List[Experience] = []
        self.experience_index: Dict[str, int] = {}
    
    def add(self, experience: Experience) -> bool:
        """Add an experience to the buffer."""
        if len(self.experiences) >= self.max_size:
            # Remove oldest experience
            removed = self.experiences.pop(0)
            del self.experience_index[removed.experience_id]
        
        self.experiences.append(experience)
        self.experience_index[experience.experience_id] = len(self.experiences) - 1
        
        return True
    
    def sample(self, batch_size: int = 32) -> List[Experience]:
        """Sample a batch of experiences."""
        if len(self.experiences) < batch_size:
            return self.experiences.copy()
        
        return random.sample(self.experiences, batch_size)
    
    def get_recent(self, n: int = 10) -> List[Experience]:
        """Get n most recent experiences."""
        return self.experiences[-n:]
    
    def get_by_context(self, context_key: str, context_value: Any) -> List[Experience]:
        """Get experiences matching a context."""
        return [
            exp for exp in self.experiences
            if exp.context.get(context_key) == context_value
        ]
    
    def clear(self):
        """Clear all experiences."""
        self.experiences.clear()
        self.experience_index.clear()
    
    def get_stats(self) -> Dict[str, Any]:
        """Get buffer statistics."""
        if not self.experiences:
            return {"total": 0}
        
        rewards = [exp.reward for exp in self.experiences]
        return {
            "total": len(self.experiences),
            "avg_reward": sum(rewards) / len(rewards),
            "max_reward": max(rewards),
            "min_reward": min(rewards)
        }


class StrategyLibrary:
    """Library of learned strategies."""
    
    def __init__(self):
        self.strategies: Dict[str, Strategy] = {}
        self.strategy_index: Dict[str, List[str]] = defaultdict(list)
    
    def add_strategy(self, strategy: Strategy) -> str:
        """Add a strategy to the library."""
        self.strategies[strategy.strategy_id] = strategy
        
        # Index by conditions
        for key, value in strategy.conditions.items():
            index_key = f"{key}:{value}"
            self.strategy_index[index_key].append(strategy.strategy_id)
        
        logger.info(f"Added strategy: {strategy.name}")
        return strategy.strategy_id
    
    def find_strategies(
        self,
        context: Dict[str, Any],
        min_success_rate: float = 0.0
    ) -> List[Strategy]:
        """Find strategies matching a context."""
        matching_ids = set()
        
        # Find by context matching
        for key, value in context.items():
            index_key = f"{key}:{value}"
            matching_ids.update(self.strategy_index.get(index_key, []))
        
        # Filter by success rate
        matching_strategies = [
            self.strategies[sid] for sid in matching_ids
            if self.strategies[sid].success_rate >= min_success_rate
        ]
        
        # Sort by success rate
        matching_strategies.sort(key=lambda s: s.success_rate, reverse=True)
        
        return matching_strategies
    
    def get_best_strategy(self, context: Dict[str, Any]) -> Optional[Strategy]:
        """Get the best strategy for a context."""
        strategies = self.find_strategies(context)
        return strategies[0] if strategies else None
    
    def update_strategy(
        self,
        strategy_id: str,
        success: bool
    ) -> bool:
        """Update strategy with execution result."""
        if strategy_id not in self.strategies:
            return False
        
        self.strategies[strategy_id].update_success_rate(success)
        return True
    
    def get_stats(self) -> Dict[str, Any]:
        """Get library statistics."""
        if not self.strategies:
            return {"total": 0}
        
        success_rates = [s.success_rate for s in self.strategies.values()]
        return {
            "total": len(self.strategies),
            "avg_success_rate": sum(success_rates) / len(success_rates),
            "best_strategy": max(self.strategies.values(), key=lambda s: s.success_rate).name,
            "most_used": max(self.strategies.values(), key=lambda s: s.usage_count).name
        }


class OnlineLearner:
    """Online learning system for continuous improvement."""
    
    def __init__(self):
        self.experience_buffer = ExperienceBuffer()
        self.strategy_library = StrategyLibrary()
        self.learning_rate: float = 0.1
        self.exploration_rate: float = 0.2
        self.min_samples_for_learning: int = 10
    
    def record_experience(
        self,
        context: Dict[str, Any],
        action: str,
        outcome: Dict[str, Any],
        reward: float,
        metadata: Optional[Dict[str, Any]] = None
    ) -> Experience:
        """Record a learning experience."""
        experience = Experience(
            context=context,
            action=action,
            outcome=outcome,
            reward=reward,
            metadata=metadata or {}
        )
        
        self.experience_buffer.add(experience)
        logger.debug(f"Recorded experience: {experience.experience_id}")
        
        # Trigger learning if enough samples
        if len(self.experience_buffer.experiences) >= self.min_samples_for_learning:
            self._learn_from_experiences()
        
        return experience
    
    def _learn_from_experiences(self):
        """Learn from recorded experiences."""
        # Sample experiences
        batch = self.experience_buffer.sample(batch_size=32)
        
        # Group by context and action
        grouped = defaultdict(list)
        for exp in batch:
            context_key = tuple(sorted(exp.context.items()))
            action_key = exp.action
            grouped[(context_key, action_key)].append(exp)
        
        # Extract strategies
        for (context_key, action_key), experiences in grouped.items():
            if len(experiences) < 3:  # Need minimum samples
                continue
            
            # Calculate average reward
            avg_reward = sum(exp.reward for exp in experiences) / len(experiences)
            
            # Create or update strategy
            context_dict = dict(context_key)
            strategy_name = f"Strategy_{action_key}_{hash(str(context_key)) % 10000}"
            
            # Check if similar strategy exists
            existing = self.strategy_library.find_strategies(context_dict)
            
            if existing and existing[0].name.startswith(f"Strategy_{action_key}"):
                # Update existing
                strategy = existing[0]
                strategy.success_rate = (
                    strategy.success_rate * 0.9 + avg_reward * 0.1
                )
                strategy.updated_at = datetime.now().isoformat()
            else:
                # Create new strategy
                strategy = Strategy(
                    name=strategy_name,
                    description=f"Learned strategy for {action_key}",
                    conditions=context_dict,
                    actions=[action_key],
                    success_rate=max(0.0, min(1.0, avg_reward))
                )
                self.strategy_library.add_strategy(strategy)
        
        logger.info("Completed learning from experiences")
    
    def select_action(
        self,
        context: Dict[str, Any],
        available_actions: List[str]
    ) -> Tuple[str, float]:
        """Select an action using learned strategies."""
        # Exploration
        if random.random() < self.exploration_rate:
            action = random.choice(available_actions)
            confidence = 0.5
            logger.debug(f"Exploring action: {action}")
            return action, confidence
        
        # Exploitation - use learned strategies
        strategy = self.strategy_library.get_best_strategy(context)
        
        if strategy and strategy.actions:
            # Check if strategy action is available
            for action in strategy.actions:
                if action in available_actions:
                    confidence = strategy.success_rate
                    logger.debug(f"Using learned strategy: {action} (confidence: {confidence})")
                    return action, confidence
        
        # Fallback to random
        action = random.choice(available_actions)
        return action, 0.3
    
    def provide_feedback(
        self,
        experience_id: str,
        reward: float,
        feedback_text: Optional[str] = None
    ) -> bool:
        """Provide feedback on an experience."""
        # Find experience
        for exp in self.experience_buffer.experiences:
            if exp.experience_id == experience_id:
                exp.reward = reward
                if feedback_text:
                    exp.metadata["feedback"] = feedback_text
                
                logger.info(f"Updated experience {experience_id} with reward {reward}")
                return True
        
        return False
    
    def adapt_to_user(
        self,
        user_id: str,
        preference_updates: Dict[str, Any]
    ):
        """Adapt to user preferences."""
        # Record user preferences
        context = {"user_id": user_id, "type": "user_preference"}
        
        for pref_key, pref_value in preference_updates.items():
            self.record_experience(
                context={**context, "preference": pref_key},
                action=f"set_preference_{pref_key}",
                outcome={"value": pref_value},
                reward=1.0,  # Positive feedback for explicit preferences
                metadata={"user_id": user_id}
            )
        
        logger.info(f"Adapted to user {user_id} preferences")
    
    def get_learning_stats(self) -> Dict[str, Any]:
        """Get learning statistics."""
        return {
            "experience_buffer": self.experience_buffer.get_stats(),
            "strategy_library": self.strategy_library.get_stats(),
            "learning_rate": self.learning_rate,
            "exploration_rate": self.exploration_rate
        }
    
    def export_knowledge(self, filepath: str):
        """Export learned knowledge."""
        knowledge = {
            "strategies": [
                asdict(strategy) for strategy in self.strategy_library.strategies.values()
            ],
            "recent_experiences": [
                exp.to_dict() for exp in self.experience_buffer.get_recent(100)
            ],
            "stats": self.get_learning_stats(),
            "exported_at": datetime.now().isoformat()
        }
        
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(knowledge, f, indent=2, ensure_ascii=False)
        
        logger.info(f"Exported knowledge to {filepath}")
    
    def import_knowledge(self, filepath: str):
        """Import learned knowledge."""
        with open(filepath, 'r', encoding='utf-8') as f:
            knowledge = json.load(f)
        
        # Import strategies
        for strategy_data in knowledge.get("strategies", []):
            strategy = Strategy(**strategy_data)
            self.strategy_library.add_strategy(strategy)
        
        logger.info(f"Imported knowledge from {filepath}")


class SelfImprovingAgent:
    """Agent with self-improvement capabilities."""
    
    def __init__(self, agent_id: str):
        self.agent_id = agent_id
        self.learner = OnlineLearner()
        self.performance_history: List[Dict[str, Any]] = []
        self.improvement_targets: List[str] = []
        self.code_improvements: List[Dict[str, Any]] = []
    
    def execute_with_learning(
        self,
        task: str,
        context: Dict[str, Any],
        execute_fn: Callable
    ) -> Dict[str, Any]:
        """Execute a task with learning."""
        # Select action based on learned strategies
        available_actions = ["execute_direct", "execute_with_planning", "execute_with_tools"]
        action, confidence = self.learner.select_action(context, available_actions)
        
        # Execute
        start_time = datetime.now()
        try:
            result = execute_fn(task, action)
            success = True
            reward = 1.0
        except Exception as e:
            result = {"error": str(e)}
            success = False
            reward = -1.0
        
        duration = (datetime.now() - start_time).total_seconds()
        
        # Record experience
        outcome = {
            "success": success,
            "duration": duration,
            "result": result
        }
        
        self.learner.record_experience(
            context=context,
            action=action,
            outcome=outcome,
            reward=reward,
            metadata={"task": task}
        )
        
        # Record performance
        self.performance_history.append({
            "task": task,
            "action": action,
            "success": success,
            "duration": duration,
            "timestamp": datetime.now().isoformat()
        })
        
        return {
            "result": result,
            "action_taken": action,
            "confidence": confidence,
            "learned": True
        }
    
    def analyze_performance(self) -> Dict[str, Any]:
        """Analyze agent performance for improvement opportunities."""
        if not self.performance_history:
            return {"status": "no_data"}
        
        # Calculate metrics
        total = len(self.performance_history)
        successful = sum(1 for p in self.performance_history if p["success"])
        avg_duration = sum(p["duration"] for p in self.performance_history) / total
        
        # Identify issues
        issues = []
        if successful / total < 0.8:
            issues.append("low_success_rate")
        if avg_duration > 10.0:
            issues.append("slow_execution")
        
        # Generate improvement suggestions
        suggestions = []
        if "low_success_rate" in issues:
            suggestions.append("Review failed tasks and update strategies")
        if "slow_execution" in issues:
            suggestions.append("Optimize execution paths")
        
        return {
            "total_tasks": total,
            "success_rate": successful / total,
            "avg_duration": avg_duration,
            "issues": issues,
            "suggestions": suggestions
        }
    
    def suggest_code_improvements(self) -> List[Dict[str, Any]]:
        """Suggest code improvements based on learning."""
        suggestions = []
        
        # Analyze strategies
        for strategy in self.learner.strategy_library.strategies.values():
            if strategy.success_rate < 0.5 and strategy.usage_count > 5:
                suggestions.append({
                    "type": "strategy_refinement",
                    "target": strategy.name,
                    "reason": f"Low success rate: {strategy.success_rate:.2f}",
                    "suggestion": "Review and refine strategy conditions"
                })
        
        # Analyze performance patterns
        analysis = self.analyze_performance()
        for issue in analysis.get("issues", []):
            if issue == "slow_execution":
                suggestions.append({
                    "type": "performance_optimization",
                    "target": "execution_pipeline",
                    "reason": "Slow average execution time",
                    "suggestion": "Implement caching or parallelization"
                })
        
        self.code_improvements.extend(suggestions)
        return suggestions
    
    def apply_code_improvement(self, improvement_id: int) -> bool:
        """Apply a suggested code improvement."""
        if improvement_id >= len(self.code_improvements):
            return False
        
        improvement = self.code_improvements[improvement_id]
        
        # In a real implementation, this would:
        # 1. Generate code changes
        # 2. Test the changes
        # 3. Apply if tests pass
        
        logger.info(f"Applying improvement: {improvement['suggestion']}")
        
        # Mark as applied
        improvement["applied"] = True
        improvement["applied_at"] = datetime.now().isoformat()
        
        return True
    
    def get_improvement_report(self) -> Dict[str, Any]:
        """Get self-improvement report."""
        return {
            "agent_id": self.agent_id,
            "learning_stats": self.learner.get_learning_stats(),
            "performance_analysis": self.analyze_performance(),
            "pending_improvements": [
                imp for imp in self.code_improvements if not imp.get("applied")
            ],
            "applied_improvements": [
                imp for imp in self.code_improvements if imp.get("applied")
            ]
        }


# Global instance
_learning_system_instance: Optional[OnlineLearner] = None


def get_learning_system() -> OnlineLearner:
    """Get global learning system instance.
    
    Returns:
        OnlineLearner instance
    """
    global _learning_system_instance
    if _learning_system_instance is None:
        _learning_system_instance = OnlineLearner()
    return _learning_system_instance
