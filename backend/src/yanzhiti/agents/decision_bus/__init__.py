"""EvoAgent DecisionBus - 4层决策总线(Rule/WorldModel/Market/Evolution)"""
from .core import DecisionBus, DecisionBusBuilder, Bidder, Bid, AuctionOutcome, DecisionReceipt, BidderType
from .rule_layer import RuleLayer
from .world_model import WorldModelLayer, MCTSPlanner
from .market_layer import MarketLayer, VickreyAuction
from .evolution_layer import EvolutionLayer

# P0 可视化编排 + P1a MCP 集成（lazy import 避免循环依赖）
def __getattr__(name):
    _lazy = {
        "VariablePool": ".variable_pool",
        "VariableReference": ".variable_pool",
        "Scope": ".variable_pool",
        "WorkflowDSL": ".workflow_dsl",
        "NodeDefinition": ".workflow_dsl",
        "EdgeDefinition": ".workflow_dsl",
        "WorkflowValidationError": ".workflow_dsl",
        "NodeRegistry": ".node_registry",
        "NodeRegistryError": ".node_registry",
        "WorkflowEngine": ".workflow_engine",
        "WorkflowEngineError": ".workflow_engine",
        "MCPToolExecutor": ".mcp_integration",
        "MCPClientPool": ".mcp_integration",
        "MCPClientPoolError": ".mcp_integration",
        "MCPToolExecutorError": ".mcp_integration",
        "create_mcp_node_factory": ".mcp_integration",
        "register_mcp_tools": ".mcp_integration",
        # P1b RPA→APA 跃迁
        "RiskLevel": ".rpa_apa",
        "RPAAction": ".rpa_apa",
        "RPAActionRegistry": ".rpa_apa",
        "RPAActionRegistryError": ".rpa_apa",
        "RPAExecutor": ".rpa_apa",
        "RPAExecutorError": ".rpa_apa",
        "APASupervisor": ".rpa_apa",
        "APASupervisorError": ".rpa_apa",
        # P2 可观测性 AgentSight
        "SpanKind": ".agent_sight",
        "SpanStatus": ".agent_sight",
        "Span": ".agent_sight",
        "Trace": ".agent_sight",
        "AgentMetrics": ".agent_sight",
        "AgentSight": ".agent_sight",
        "AgentSightError": ".agent_sight",
        # P3 Skill生命周期 EvoSkill
        "EvoLevel": ".evo_skill",
        "SkillSpec": ".evo_skill",
        "SkillVersion": ".evo_skill",
        "SkillHub": ".evo_skill",
        "SkillHubError": ".evo_skill",
        "EvoCreator": ".evo_skill",
        "EvoEvaluator": ".evo_skill",
        "EvaluationResult": ".evo_skill",
        "EvoEvolver": ".evo_skill",
        "EvolveResult": ".evo_skill",
        "EvoSkillEngine": ".evo_skill",
        "EvoSkillError": ".evo_skill",
        # 护城河1 RSI自进化加固
        "EvolutionCheckpoint": ".rsi_fortress",
        "TrackedAction": ".rsi_fortress",
        "SafetyResult": ".rsi_fortress",
        "EffectivenessTracker": ".rsi_fortress",
        "SafetyBelt": ".rsi_fortress",
        "RSIFortress": ".rsi_fortress",
        "RSIFortressError": ".rsi_fortress",
        # 护城河2 三层认知架构
        "System1": ".cognitive_trio",
        "System2": ".cognitive_trio",
        "System3": ".cognitive_trio",
        "AnalysisResult": ".cognitive_trio",
        "CognitiveTrio": ".cognitive_trio",
        # Phase2a DAG高级特性
        "SubDAGNode": ".dag_advanced",
        "TimeoutAction": ".dag_advanced",
        "TimeoutPolicy": ".dag_advanced",
        "TimeoutNode": ".dag_advanced",
        "BranchGroup": ".dag_advanced",
        "SwitchCase": ".dag_advanced",
        "SwitchRouter": ".dag_advanced",
        # Phase2b Swarm多智能体协作
        "SwarmTask": ".swarm_advanced",
        "CapabilityNode": ".swarm_advanced",
        "CapabilityMatcher": ".swarm_advanced",
        "SwarmHealthMonitor": ".swarm_advanced",
        "DelegatedSwarm": ".swarm_advanced",
        "SwarmOrchestrator": ".swarm_advanced",
        "SwarmOrchestratorError": ".swarm_advanced",
        # Phase2c ExperienceCompiler高级特性
        "ExperienceFilter": ".experience_advanced",
        "ToolPattern": ".experience_advanced",
        "PatternRecognizer": ".experience_advanced",
        "CrossToolPattern": ".experience_advanced",
        "VerificationRule": ".experience_advanced",
        "VerificationResult": ".experience_advanced",
        "SkillVerifier": ".experience_advanced",
        "ExperienceStore": ".experience_advanced",
        # Phase2d CognitiveTrio高级特性
        "CognitiveMemory": ".cognitive_advanced",
        "CognitiveFeedbackLoop": ".cognitive_advanced",
        "SurpriseAccumulator": ".cognitive_advanced",
        "CognitiveState": ".cognitive_advanced",
        "CognitiveMetrics": ".cognitive_advanced",
        # Phase2e RSI Fortress高级特性
        "EvolutionPipeline": ".rsi_advanced",
        "RollbackManager": ".rsi_advanced",
        "InvariantGuardian": ".rsi_advanced",
        "InvariantViolation": ".rsi_advanced",
        "EvolutionAuditLog": ".rsi_advanced",
        "AuditEntry": ".rsi_advanced",
        "FortressHealth": ".rsi_advanced",
        # Phase3a WorldModel
        "SimulationResult": ".world_model",
        "MCTSNode": ".world_model",
        "EnvironmentSimulator": ".world_model",
        "RuleBasedSimulator": ".world_model",
        # Phase3b A2A协议
        "A2ATaskState": ".a2a",
        "AAPClaims": ".a2a",
        "A2ATask": ".a2a",
        "A2ARouter": ".a2a",
        # Phase3c 经济层
        "AgentBalance": ".economy",
        "EconomyState": ".economy",
        "IterativeVCGStrategy": ".market_layer_vcg",
        "SettlementRecord": ".settlement",
        "SettlementProvider": ".settlement",
        "InMemorySettlement": ".settlement",
        "ShapleyAttributor": ".shapley",
        # Phase3d 信任+SAI
        "ToolReceipt": ".trust",
        "ReceiptValidator": ".trust",
        "AuditEvent": ".trust",
        "ClioAuditor": ".trust",
        "SAIScore": ".sai_monitor",
        "TaskResult": ".sai_monitor",
        "DomainClassifier": ".sai_monitor",
        "SAIMonitor": ".sai_monitor",
        # Phase3e 基础设施
        "EvalMetrics": ".eval",
        "EvalCollector": ".eval",
        "DecisionEvent": ".events",
        "DecisionEventBus": ".events",
        "CachedDecision": ".cache",
        "DecisionCache": ".cache",
        "EconomyCheckpoint": ".persistence",
        # Phase4b DAG编排层
        "NodeStatus": ".dag",
        "FailStrategy": ".dag",
        "DAGNode": ".dag",
        "NodeState": ".dag",
        "DAG": ".dag",
        # Phase4b 规则层
        "VetoResult": ".rule_layer",
        "VetoBidder": ".rule_layer",
        # Phase4b 市场层
        "AuctionStrategy": ".market_layer",
        # Phase4d 进化层+经验编译+Swarm
        "SkillMD": ".experience_compiler",
        "Experience": ".experience_compiler",
        "ExperienceCompiler": ".experience_compiler",
        "TopologyKind": ".swarm",
        "ConsensusKind": ".swarm",
        "SwarmProposal": ".swarm",
        "SwarmDecision": ".swarm",
        "Topology": ".swarm",
        "Consensus": ".swarm",
        "SwarmNode": ".swarm",
        "Swarm": ".swarm",
        "build_swarm": ".swarm",
        # Phase4e 7个Bidder
        "SafetyVetoBidder": ".bidders",
        "CostVetoBidder": ".bidders",
        "ModelBidder": ".bidders",
        "AntiCollusionBidder": ".bidders",
        "IntentConsistencyBidder": ".bidders",
        "MCPSafetyBidder": ".bidders",
        "CommunicationBidder": ".bidders",
    }
    if name in _lazy:
        import importlib
        mod = importlib.import_module(_lazy[name], __package__)
        return getattr(mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "DecisionBus", "DecisionBusBuilder", "Bidder", "Bid", "AuctionOutcome", "DecisionReceipt", "BidderType",
    "RuleLayer", "WorldModelLayer", "MCTSPlanner",
    "MarketLayer", "VickreyAuction", "EvolutionLayer",
    # P0 + P1a
    "VariablePool", "VariableReference", "Scope",
    "WorkflowDSL", "NodeDefinition", "EdgeDefinition", "WorkflowValidationError",
    "NodeRegistry", "NodeRegistryError",
    "WorkflowEngine", "WorkflowEngineError",
    "MCPToolExecutor", "MCPClientPool", "MCPClientPoolError", "MCPToolExecutorError",
    "create_mcp_node_factory", "register_mcp_tools",
    # P1b RPA→APA
    "RiskLevel", "RPAAction", "RPAActionRegistry", "RPAActionRegistryError",
    "RPAExecutor", "RPAExecutorError",
    "APASupervisor", "APASupervisorError",
    # P2 可观测性 AgentSight
    "SpanKind", "SpanStatus", "Span", "Trace",
    "AgentMetrics", "AgentSight", "AgentSightError",
    # P3 Skill生命周期 EvoSkill
    "EvoLevel", "SkillSpec", "SkillVersion",
    "SkillHub", "SkillHubError",
    "EvoCreator", "EvoEvaluator", "EvaluationResult",
    "EvoEvolver", "EvolveResult",
    "EvoSkillEngine", "EvoSkillError",
    # 护城河1 RSI自进化加固
    "EvolutionCheckpoint", "TrackedAction", "SafetyResult",
    "EffectivenessTracker", "SafetyBelt",
    "RSIFortress", "RSIFortressError",
    # 护城河2 三层认知架构
    "System1", "System2", "System3",
    "AnalysisResult", "CognitiveTrio",
    # Phase2a DAG高级特性
    "SubDAGNode", "TimeoutAction", "TimeoutPolicy", "TimeoutNode",
    "BranchGroup", "SwitchCase", "SwitchRouter",
    # Phase2b Swarm多智能体协作
    "SwarmTask", "CapabilityNode", "CapabilityMatcher",
    "SwarmHealthMonitor", "DelegatedSwarm",
    "SwarmOrchestrator", "SwarmOrchestratorError",
    # Phase2c ExperienceCompiler高级特性
    "ExperienceFilter", "ToolPattern", "PatternRecognizer",
    "CrossToolPattern",
    "VerificationRule", "VerificationResult", "SkillVerifier",
    "ExperienceStore",
    # Phase2d CognitiveTrio高级特性
    "CognitiveMemory", "CognitiveFeedbackLoop",
    "SurpriseAccumulator", "CognitiveState", "CognitiveMetrics",
    # Phase2e RSI Fortress高级特性
    "EvolutionPipeline", "RollbackManager",
    "InvariantGuardian", "InvariantViolation",
    "EvolutionAuditLog", "AuditEntry", "FortressHealth",
    # Phase3a WorldModel
    "SimulationResult", "MCTSNode",
    "EnvironmentSimulator", "RuleBasedSimulator",
    # Phase3b A2A协议
    "A2ATaskState", "AAPClaims", "A2ATask", "A2ARouter",
    # Phase3c 经济层
    "AgentBalance", "EconomyState",
    "IterativeVCGStrategy",
    "SettlementRecord", "SettlementProvider", "InMemorySettlement",
    "ShapleyAttributor",
    # Phase3d 信任+SAI
    "ToolReceipt", "ReceiptValidator", "AuditEvent", "ClioAuditor",
    "SAIScore", "TaskResult", "DomainClassifier", "SAIMonitor",
    # Phase3e 基础设施
    "EvalMetrics", "EvalCollector",
    "DecisionEvent", "DecisionEventBus",
    "CachedDecision", "DecisionCache",
    "EconomyCheckpoint",
    # Phase4b DAG编排层
    "NodeStatus", "FailStrategy", "DAGNode", "NodeState", "DAG",
    # Phase4b 规则层
    "VetoResult", "VetoBidder",
    # Phase4b 市场层
    "AuctionStrategy",
    # Phase4d 进化层+经验编译+Swarm
    "SkillMD", "Experience", "ExperienceCompiler",
    "TopologyKind", "ConsensusKind",
    "SwarmProposal", "SwarmDecision",
    "Topology", "Consensus",
    "SwarmNode", "Swarm", "build_swarm",
    # Phase4e 7个Bidder
    "SafetyVetoBidder", "CostVetoBidder", "ModelBidder",
    "AntiCollusionBidder", "IntentConsistencyBidder",
    "MCPSafetyBidder", "CommunicationBidder",
]
