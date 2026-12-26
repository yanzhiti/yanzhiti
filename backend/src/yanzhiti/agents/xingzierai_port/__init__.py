# -*- coding: utf-8 -*-
"""
src.yanzhiti.agents.xingzierai_port Ported Modules

This package contains modules ported from the src.yanzhiti.agents.xingzierai_port project
(v0.7.1 from src.yanzhiti.agents.xingzierai_port main + v0.131.0 from XINGZIERAI44)
to enhance YANZHITI's capabilities. Each module is self-contained and
follows the original src.yanzhiti.agents.xingzierai_port design patterns.

== From src.yanzhiti.agents.xingzierai_port v0.7.1 ==

- smart_model_router: Intelligent local/cloud model routing
- model_router_enhanced: Enhanced model router with cost tracking
- task_planner: Smart task decomposition and planning
- plan_execute_verify: Plan-Execute-Verify agent loop
- a2a_protocol: Agent-to-Agent communication protocol
- guardrails: Safety and security patterns
- resilient_executor: Exception handling and recovery
- context_engineering: Advanced context management
- learning: Online learning and self-improvement
- reasoning: CoT, ToT, Self-Correction, ReAct
- evaluation_framework: Agent performance evaluation
- self_evolution: Self-improvement via code evolution
- prioritization: Task priority management
- viking_adapter: Viking model adapter
- rag.pike: PIKE-RAG (specialized knowledge RAG)

== From XINGZIERAI44 v0.131.0 ==

- agent_loop: Dual-layer decoupled architecture (Session+Execution)
  - loop.py: Generator-based agent loop with streaming
  - circuit_breaker.py: Dead loop and runaway protection
  - token_budget.py: Dynamic token budget monitoring (3-stage density)
  - auto_compact.py: Progressive context compression
  - branch_strategy.py: Smart branch selection and exploration
  - evaluator.py: SkepticEvaluator - independent evaluation layer
  - rollout.py: Tree-structured reasoning path with backtracking
  - persistence.py: Rollout tree save/restore
  - rollout_loop.py: Rollout-based loop execution
- smart_llm_client: Auto model switching with usage monitoring
- task_classifier: Task complexity classifier for routing
- concurrent_runner: Dual-model concurrent execution
- adaptive_learner: Adaptive routing strategy optimizer
- routing_history: Routing history tracking
- knowledge_graph: Graphify-inspired RAG (71.5x token reduction)
- data_flywheel: Data flywheel engine (interaction鈫抏valuation鈫抩ptimization)
- wiki: Wiki engine with ingest, lint, query
- telemetry: OpenTelemetry integration (tracing + metrics + logging)
- org: Organization (blackboard, messenger, orchestrator)
- code_engine: Code execution engine (agent, daemon, protocol, tools)
- code_bridge: XINGZIER-CODE bridge (WebSocket + FileSystem + HTTP)
- agentscope_core: AgentScope core library (model, formatter, tool, rag, etc.)
- agentscope_runtime: AgentScope runtime (adapters, engine, sandbox, deployers)
- a2a: Enhanced A2A protocol (client, server, registry, exceptions)
- agents_v2: Enhanced agents (intent_engine, plan_engine, priority_queue, etc.)
"""

# === From src.yanzhiti.agents.xingzierai_port v0.7.1 ===

# Smart Model Router
from . import smart_model_router
from .smart_model_router import SmartModelRouter, Route, RoutingDecision

# Enhanced Model Router
from . import model_router_enhanced
from .model_router_enhanced import EnhancedModelRouter

# Task Planner
from . import task_planner
from .task_planner import TaskPlanner, TaskPlan, SubTask

# Plan-Execute-Verify
from . import plan_execute_verify
from .plan_execute_verify import PlanExecuteVerifyAgent, Phase, Status

# A2A Protocol (v0.7.1)
from . import a2a_protocol
from .a2a_protocol import AgentCard, A2AMessage, A2ACoordinator

# Guardrails
from . import guardrails
from .guardrails import Guardrails, SafetyLevel, ValidationResult

# Resilient Executor
from . import resilient_executor
from .resilient_executor import ResilientExecutor, CircuitBreaker, RetryConfig

# Context Engineering
from . import context_engineering
from .context_engineering import ContextCache, ContextLayer, ContextEngineer

# Learning
from . import learning
from .learning import OnlineLearner, Experience, Strategy

# Reasoning
from . import reasoning
from .reasoning import ChainOfThought, TreeOfThought, SelfCorrection

# Evaluation Framework
from . import evaluation_framework
from .evaluation_framework import EvaluationFramework, Metric, AgentRun

# Self Evolution
from . import self_evolution
from .self_evolution import SelfEvolutionController, CodeChange, EvolutionResult

# Prioritization
from . import prioritization
from .prioritization import PrioritizationEngine, PriorityLevel, Task

# === From XINGZIERAI44 v0.131.0 ===

# Agent Loop
from . import agent_loop

# Smart LLM Client
from . import smart_llm_client

# Task Classifier
from . import task_classifier

# Concurrent Runner
from . import concurrent_runner

# Adaptive Learner
from . import adaptive_learner

# Routing History
from . import routing_history

# Knowledge Graph
from . import knowledge_graph

# Data Flywheel
from . import data_flywheel

# Wiki
from . import wiki

# Telemetry
from . import telemetry

# Org
from . import org

# Code Engine
from . import code_engine

# Code Bridge
from . import code_bridge

# AgentScope Core
from . import agentscope_core

# AgentScope Runtime
from . import agentscope_runtime

# A2A v2
from . import a2a

# Agents v2
from . import agents_v2

__all__ = [
    # v0.7.1 modules
    "SmartModelRouter", "Route", "RoutingDecision",
    "EnhancedModelRouter",
    "TaskPlanner", "TaskPlan", "SubTask",
    "PlanExecuteVerifyAgent", "Phase", "Status",
    "AgentCard", "A2AMessage", "A2ACoordinator",
    "Guardrails", "SafetyLevel", "ValidationResult",
    "ResilientExecutor", "CircuitBreaker", "RetryConfig",
    "ContextCache", "ContextLayer", "ContextEngineer",
    "OnlineLearner", "Experience", "Strategy",
    "ChainOfThought", "TreeOfThought", "SelfCorrection",
    "EvaluationFramework", "Metric", "AgentRun",
    "SelfEvolutionController", "CodeChange", "EvolutionResult",
    "PrioritizationEngine", "PriorityLevel", "Task",
    # v0.131.0 modules (import as submodules)
    "agent_loop", "smart_llm_client", "task_classifier",
    "concurrent_runner", "adaptive_learner", "routing_history",
    "knowledge_graph", "data_flywheel", "wiki",
    "telemetry", "org", "code_engine", "code_bridge",
    "agentscope_core", "agentscope_runtime",
    "a2a", "agents_v2",
]
