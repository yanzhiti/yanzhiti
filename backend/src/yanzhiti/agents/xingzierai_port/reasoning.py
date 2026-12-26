# -*- coding: utf-8 -*-
"""Reasoning Techniques - Chain of Thought, Tree of Thought, Self-Correction

Based on Agentic Design Patterns Chapter 17:
- Chain of Thought (CoT): Step-by-step reasoning
- Tree of Thought (ToT): Explore multiple reasoning paths
- Self-Correction: Evaluate and improve reasoning
- ReAct: Reasoning and Acting
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional, List, Dict, Callable
from enum import Enum
from abc import ABC, abstractmethod

logger = logging.getLogger(__name__)


class ReasoningStatus(Enum):
    """Status of reasoning step."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class ReasoningStep:
    """A single step in reasoning process."""
    step_number: int
    thought: str
    action: Optional[str] = None
    observation: Optional[str] = None
    status: ReasoningStatus = ReasoningStatus.PENDING
    confidence: float = 1.0
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ReasoningPath:
    """A complete reasoning path."""
    steps: List[ReasoningStep]
    final_answer: Optional[str] = None
    score: float = 0.0
    is_valid: bool = True


class BaseReasoning(ABC):
    """Base class for reasoning techniques."""
    
    @abstractmethod
    def reason(self, problem: str, context: Optional[Dict] = None) -> ReasoningPath:
        """Perform reasoning on a problem.
        
        Args:
            problem: Problem to solve
            context: Optional context
            
        Returns:
            Reasoning path
        """
        pass


class ChainOfThought(BaseReasoning):
    """Chain of Thought reasoning.
    
    Breaks down complex problems into sequential reasoning steps.
    """
    
    def __init__(self, max_steps: int = 10):
        self.max_steps = max_steps
    
    def reason(self, problem: str, context: Optional[Dict] = None) -> ReasoningPath:
        """Generate chain of thought reasoning.
        
        Args:
            problem: Problem to solve
            context: Optional context information
            
        Returns:
            Reasoning path with steps
        """
        steps = []
        
        # Step 1: Problem understanding
        steps.append(ReasoningStep(
            step_number=1,
            thought=f"Understanding the problem: {problem}",
            status=ReasoningStatus.COMPLETED,
            confidence=1.0
        ))
        
        # Step 2: Decompose problem
        sub_problems = self._decompose_problem(problem)
        steps.append(ReasoningStep(
            step_number=2,
            thought=f"Breaking down into sub-problems: {sub_problems}",
            status=ReasoningStatus.COMPLETED,
            confidence=0.9
        ))
        
        # Step 3: Solve each sub-problem
        for i, sub_problem in enumerate(sub_problems, start=3):
            if i > self.max_steps:
                break
            
            solution = self._solve_sub_problem(sub_problem, context)
            steps.append(ReasoningStep(
                step_number=i,
                thought=f"Solving: {sub_problem}",
                observation=solution,
                status=ReasoningStatus.COMPLETED,
                confidence=0.8
            ))
        
        # Final step: Synthesize answer
        final_answer = self._synthesize_answer(steps)
        steps.append(ReasoningStep(
            step_number=len(steps) + 1,
            thought="Synthesizing final answer from all steps",
            observation=final_answer,
            status=ReasoningStatus.COMPLETED,
            confidence=0.85
        ))
        
        return ReasoningPath(
            steps=steps,
            final_answer=final_answer,
            score=0.85,
            is_valid=True
        )
    
    def _decompose_problem(self, problem: str) -> List[str]:
        """Decompose problem into sub-problems."""
        # Simple decomposition based on keywords
        if " and " in problem.lower():
            return [p.strip() for p in problem.split(" and ")]
        elif "以及" in problem:
            return [p.strip() for p in problem.split("以及")]
        else:
            return [problem]
    
    def _solve_sub_problem(self, sub_problem: str, context: Optional[Dict]) -> str:
        """Solve a sub-problem."""
        # In production, this would use LLM
        return f"Solution for: {sub_problem[:50]}..."
    
    def _synthesize_answer(self, steps: List[ReasoningStep]) -> str:
        """Synthesize final answer from steps."""
        # Combine all observations
        observations = [s.observation for s in steps if s.observation]
        return " ".join(observations) if observations else "Answer derived from reasoning steps"
    
    def verify_reasoning(self, path: ReasoningPath) -> Dict[str, Any]:
        """Verify the reasoning path.
        
        Args:
            path: Reasoning path to verify
            
        Returns:
            Verification result
        """
        issues = []
        
        # Check for gaps
        for i, step in enumerate(path.steps[:-1]):
            if step.observation and not path.steps[i + 1].thought:
                issues.append(f"Gap between step {i+1} and {i+2}")
        
        # Check confidence
        low_confidence_steps = [s for s in path.steps if s.confidence < 0.5]
        if low_confidence_steps:
            issues.append(f"{len(low_confidence_steps)} steps have low confidence")
        
        return {
            "is_valid": len(issues) == 0,
            "issues": issues,
            "total_steps": len(path.steps),
            "avg_confidence": sum(s.confidence for s in path.steps) / len(path.steps) if path.steps else 0
        }


class TreeOfThought(BaseReasoning):
    """Tree of Thought reasoning.
    
    Explores multiple reasoning paths and selects the best one.
    """
    
    def __init__(self, max_depth: int = 5, branching_factor: int = 3):
        self.max_depth = max_depth
        self.branching_factor = branching_factor
    
    def reason(self, problem: str, context: Optional[Dict] = None) -> ReasoningPath:
        """Generate tree of thought reasoning.
        
        Args:
            problem: Problem to solve
            context: Optional context
            
        Returns:
            Best reasoning path
        """
        # Generate multiple reasoning paths
        paths = self._generate_paths(problem, context)
        
        # Evaluate paths
        scored_paths = [(path, self._evaluate_path(path)) for path in paths]
        
        # Select best path
        best_path = max(scored_paths, key=lambda x: x[1])
        
        return best_path[0]
    
    def _generate_paths(self, problem: str, context: Optional[Dict]) -> List[ReasoningPath]:
        """Generate multiple reasoning paths."""
        paths = []
        
        # Generate variations
        for i in range(self.branching_factor):
            steps = []
            
            # Different approaches
            approaches = [
                "Direct approach",
                "Alternative approach",
                "Step-by-step breakdown"
            ]
            
            approach = approaches[i % len(approaches)]
            
            # Build path
            steps.append(ReasoningStep(
                step_number=1,
                thought=f"Using {approach}: {problem}",
                status=ReasoningStatus.COMPLETED,
                confidence=0.9 - (i * 0.1)
            ))
            
            # Add reasoning steps
            for step_num in range(2, self.max_depth + 1):
                steps.append(ReasoningStep(
                    step_number=step_num,
                    thought=f"Reasoning step {step_num} using {approach}",
                    observation=f"Intermediate result {step_num}",
                    status=ReasoningStatus.COMPLETED,
                    confidence=max(0.5, 0.9 - (step_num * 0.1))
                ))
            
            path = ReasoningPath(
                steps=steps,
                final_answer=f"Answer using {approach}",
                score=0.0,  # Will be evaluated
                is_valid=True
            )
            paths.append(path)
        
        return paths
    
    def _evaluate_path(self, path: ReasoningPath) -> float:
        """Evaluate a reasoning path."""
        # Calculate score based on confidence and completeness
        if not path.steps:
            return 0.0
        
        avg_confidence = sum(s.confidence for s in path.steps) / len(path.steps)
        completeness = len([s for s in path.steps if s.observation]) / len(path.steps)
        
        return avg_confidence * 0.6 + completeness * 0.4
    
    def explore_paths(self, problem: str, context: Optional[Dict] = None) -> List[ReasoningPath]:
        """Explore and return all paths for analysis."""
        paths = self._generate_paths(problem, context)
        
        # Score all paths
        for path in paths:
            path.score = self._evaluate_path(path)
        
        # Sort by score
        paths.sort(key=lambda p: p.score, reverse=True)
        
        return paths


class SelfCorrection:
    """Self-correction mechanism for reasoning.
    
    Evaluates and improves reasoning iteratively.
    """
    
    def __init__(self, max_iterations: int = 3):
        self.max_iterations = max_iterations
    
    def correct(self, path: ReasoningPath, evaluator: Optional[Callable] = None) -> ReasoningPath:
        """Apply self-correction to reasoning path.
        
        Args:
            path: Original reasoning path
            evaluator: Optional custom evaluator
            
        Returns:
            Corrected reasoning path
        """
        current_path = path
        
        for iteration in range(self.max_iterations):
            # Evaluate current path
            evaluation = self._evaluate(current_path, evaluator)
            
            if evaluation["is_valid"] and evaluation["score"] > 0.8:
                logger.info(f"Reasoning valid after {iteration} iterations")
                break
            
            # Apply corrections
            current_path = self._apply_corrections(current_path, evaluation)
            
            logger.info(f"Applied corrections in iteration {iteration + 1}")
        
        return current_path
    
    def _evaluate(self, path: ReasoningPath, evaluator: Optional[Callable] = None) -> Dict[str, Any]:
        """Evaluate reasoning path."""
        if evaluator:
            return evaluator(path)
        
        # Default evaluation
        issues = []
        
        # Check for logical gaps
        for i in range(len(path.steps) - 1):
            if not path.steps[i].observation and not path.steps[i + 1].thought:
                issues.append(f"Logical gap at step {i + 1}")
        
        # Check confidence
        low_confidence = [s for s in path.steps if s.confidence < 0.6]
        if low_confidence:
            issues.append(f"Low confidence in {len(low_confidence)} steps")
        
        # Calculate score
        score = sum(s.confidence for s in path.steps) / len(path.steps) if path.steps else 0
        
        return {
            "is_valid": len(issues) == 0,
            "score": score,
            "issues": issues
        }
    
    def _apply_corrections(self, path: ReasoningPath, evaluation: Dict) -> ReasoningPath:
        """Apply corrections based on evaluation."""
        corrected_steps = []
        
        for i, step in enumerate(path.steps):
            # Boost confidence for corrected steps
            corrected_step = ReasoningStep(
                step_number=step.step_number,
                thought=step.thought,
                action=step.action,
                observation=step.observation or f"Added observation for step {i + 1}",
                status=step.status,
                confidence=min(1.0, step.confidence + 0.1),
                metadata={**step.metadata, "corrected": True}
            )
            corrected_steps.append(corrected_step)
        
        return ReasoningPath(
            steps=corrected_steps,
            final_answer=path.final_answer,
            score=evaluation["score"],
            is_valid=evaluation["is_valid"]
        )


class ReAct:
    """ReAct: Reasoning and Acting.
    
    Interleaves reasoning (thought) with actions (tool use).
    """
    
    def __init__(self, tools: Optional[Dict[str, Callable]] = None):
        self.tools = tools or {}
        self.max_iterations = 10
    
    def run(self, query: str, context: Optional[Dict] = None) -> ReasoningPath:
        """Run ReAct loop.
        
        Args:
            query: User query
            context: Optional context
            
        Returns:
            Complete reasoning path with actions
        """
        steps = []
        current_query = query
        
        for iteration in range(self.max_iterations):
            # Step 1: Think
            thought = self._think(current_query, context)
            step = ReasoningStep(
                step_number=iteration + 1,
                thought=thought,
                status=ReasoningStatus.IN_PROGRESS
            )
            
            # Step 2: Decide action
            action, action_input = self._decide_action(thought)
            
            if action == "finish":
                step.observation = action_input
                step.status = ReasoningStatus.COMPLETED
                steps.append(step)
                break
            
            step.action = f"{action}({action_input})"
            
            # Step 3: Act
            observation = self._act(action, action_input)
            step.observation = observation
            step.status = ReasoningStatus.COMPLETED
            
            steps.append(step)
            
            # Update query for next iteration
            current_query = observation
        
        # Generate final answer
        final_answer = self._generate_answer(steps)
        
        return ReasoningPath(
            steps=steps,
            final_answer=final_answer,
            score=0.9,
            is_valid=True
        )
    
    def _think(self, query: str, context: Optional[Dict]) -> str:
        """Generate thought about next step."""
        return f"Thinking about: {query[:50]}..."
    
    def _decide_action(self, thought: str) -> tuple:
        """Decide next action based on thought."""
        # Simple decision logic
        if "answer" in thought.lower() or "conclusion" in thought.lower():
            return "finish", "Final answer based on reasoning"
        elif "search" in thought.lower():
            return "search", "relevant information"
        else:
            return "analyze", "current state"
    
    def _act(self, action: str, action_input: str) -> str:
        """Execute action."""
        if action in self.tools:
            try:
                return self.tools[action](action_input)
            except Exception as e:
                return f"Error executing {action}: {e}"
        
        # Default actions
        if action == "search":
            return f"Search results for: {action_input}"
        elif action == "analyze":
            return f"Analysis of: {action_input}"
        elif action == "finish":
            return action_input
        else:
            return f"Unknown action: {action}"
    
    def _generate_answer(self, steps: List[ReasoningStep]) -> str:
        """Generate final answer from steps."""
        # Combine all observations
        observations = [s.observation for s in steps if s.observation]
        return " ".join(str(o) for o in observations if o)


class ReasoningEngine:
    """Engine for managing different reasoning techniques."""
    
    def __init__(self):
        self.cot = ChainOfThought()
        self.tot = TreeOfThought()
        self.self_correction = SelfCorrection()
        self.react = ReAct()
    
    def solve(
        self,
        problem: str,
        method: str = "cot",
        context: Optional[Dict] = None,
        use_correction: bool = True
    ) -> ReasoningPath:
        """Solve problem using specified reasoning method.
        
        Args:
            problem: Problem to solve
            method: Reasoning method (cot, tot, react)
            context: Optional context
            use_correction: Whether to apply self-correction
            
        Returns:
            Reasoning path
        """
        # Select reasoning method
        if method == "cot":
            path = self.cot.reason(problem, context)
        elif method == "tot":
            path = self.tot.reason(problem, context)
        elif method == "react":
            path = self.react.run(problem, context)
        else:
            raise ValueError(f"Unknown reasoning method: {method}")
        
        # Apply self-correction if enabled
        if use_correction:
            path = self.self_correction.correct(path)
        
        return path
    
    def compare_methods(self, problem: str, context: Optional[Dict] = None) -> Dict[str, ReasoningPath]:
        """Compare different reasoning methods on same problem.
        
        Args:
            problem: Problem to solve
            context: Optional context
            
        Returns:
            Dictionary of method -> path
        """
        results = {}
        
        for method in ["cot", "tot", "react"]:
            try:
                path = self.solve(problem, method, context, use_correction=False)
                results[method] = path
            except Exception as e:
                logger.error(f"Method {method} failed: {e}")
        
        return results


# Global instance
_engine_instance: Optional[ReasoningEngine] = None


def get_reasoning_engine() -> ReasoningEngine:
    """Get global reasoning engine instance.
    
    Returns:
        ReasoningEngine instance
    """
    global _engine_instance
    if _engine_instance is None:
        _engine_instance = ReasoningEngine()
    return _engine_instance
