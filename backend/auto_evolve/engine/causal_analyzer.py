# -*- coding: utf-8 -*-
"""因果分析器——Causal-Audit 4模块阶段。

灵感来源：
- Causal-Audit(2026)：显式因果图+目标感知图构建+路径级因果证据聚合
- CauSim(2026)：自生成因果模拟器
- Caliper(2026)：词汇模式匹配→结构推理
- NoisyCausal(2026/ACL Oral)：模块化=LLM+显式因果结构

核心设计：
1. 目标感知：确定分析目标和相关变量
2. 图构建：构建因果图（LLM生成+显式结构验证）
3. 证据聚合：路径级因果证据聚合
4. 审计报告：生成因果审计报告和推荐

向后兼容：所有新功能为可选增强，现有模块不依赖此文件。
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.causal_analyzer")


# ─── 数据类 ──────────────────────────────────────────────────


@dataclass
class CausalNode:
    """因果图节点。"""
    id: str
    name: str
    node_type: str  # cause/effect/context/confounder
    value: Any = None
    confidence: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "node_type": self.node_type,
            "value": self.value, "confidence": self.confidence,
        }


@dataclass
class CausalEdge:
    """因果图边。"""
    source: str      # 源节点ID
    target: str      # 目标节点ID
    strength: float  # 因果强度 [0, 1]
    evidence: List[str] = field(default_factory=list)
    edge_type: str = "causal"  # causal/correlational/confounding

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source, "target": self.target,
            "strength": self.strength, "evidence": self.evidence,
            "edge_type": self.edge_type,
        }


@dataclass
class CausalGraph:
    """因果图。"""
    nodes: Dict[str, CausalNode] = field(default_factory=dict)
    edges: List[CausalEdge] = field(default_factory=list)
    target_variable: Optional[str] = None

    def add_node(self, node: CausalNode) -> None:
        self.nodes[node.id] = node

    def add_edge(self, edge: CausalEdge) -> None:
        self.edges.append(edge)

    def get_causes_of(self, target_id: str) -> List[CausalEdge]:
        """获取目标节点的所有因果前驱。"""
        return [e for e in self.edges if e.target == target_id and e.edge_type == "causal"]

    def get_causal_paths(self, source_id: str, target_id: str) -> List[List[str]]:
        """获取从源到目标的所有因果路径（BFS）。"""
        paths: List[List[str]] = []
        # 构建邻接表
        adj: Dict[str, List[str]] = defaultdict(list)
        for e in self.edges:
            if e.edge_type == "causal":
                adj[e.source].append(e.target)

        # BFS搜索
        queue: List[List[str]] = [[source_id]]
        visited_edges = set()
        while queue:
            path = queue.pop(0)
            current = path[-1]
            if current == target_id:
                paths.append(path)
                continue
            for neighbor in adj.get(current, []):
                edge_key = f"{current}->{neighbor}"
                if edge_key not in visited_edges and len(path) < 10:  # 防环+深度限制
                    visited_edges.add(edge_key)
                    queue.append(path + [neighbor])
        return paths

    def get_root_causes(self, target_id: str) -> List[CausalEdge]:
        """获取目标节点的根因（无入边的因果节点）。"""
        causes = self.get_causes_of(target_id)
        root_causes = []
        for edge in causes:
            # 检查源节点是否有自己的因果前驱
            predecessors = self.get_causes_of(edge.source)
            if not predecessors:
                root_causes.append(edge)
        return root_causes

    def to_dict(self) -> Dict[str, Any]:
        return {
            "nodes": {k: v.to_dict() for k, v in self.nodes.items()},
            "edges": [e.to_dict() for e in self.edges],
            "target_variable": self.target_variable,
        }


@dataclass
class CausalAuditReport:
    """因果审计报告。"""
    target: str
    causal_graph: CausalGraph
    root_causes: List[CausalEdge]
    confounders: List[CausalEdge]
    evidence_paths: List[List[str]]
    confidence: float
    recommendation: str
    ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target": self.target,
            "causal_graph": self.causal_graph.to_dict(),
            "root_causes": [e.to_dict() for e in self.root_causes],
            "confounders": [e.to_dict() for e in self.confounders],
            "evidence_paths": self.evidence_paths,
            "confidence": self.confidence,
            "recommendation": self.recommendation,
            "ts": self.ts,
        }


# ─── CausalAnalyzer ─────────────────────────────────────────


class CausalAnalyzer:
    """Causal-Audit风格因果分析器。

    4模块阶段：
    1. 目标感知：确定分析目标和相关变量
    2. 图构建：构建因果图（LLM生成+显式结构验证）
    3. 证据聚合：路径级因果证据聚合
    4. 审计报告：生成因果审计报告和推荐

    降级策略：无LLM时做规则式因果分析（关键词+共现统计）。
    """

    def __init__(self, llm_client: Any = None, data_dir: Optional[str] = None):
        self.llm_client = llm_client
        # 持久化
        try:
            from .config import engine_config
            cfg = engine_config()
            base = data_dir or cfg.data_dir
            self._store = JsonlStore(
                __import__("os").path.join(base, "causal_audit_reports.jsonl")
            )
        except Exception:
            self._store = None

    async def analyze(
        self, failure_events: List[Dict[str, Any]], target: str,
    ) -> CausalAuditReport:
        """执行完整因果分析（4模块阶段）。"""
        # 阶段1：目标感知
        goal_context = self._goal_awareness(failure_events, target)

        # 阶段2：图构建
        causal_graph = await self._build_graph(failure_events, goal_context)

        # 阶段3：证据聚合
        root_causes, confounders, evidence_paths = self._aggregate_evidence(
            causal_graph, target,
        )

        # 阶段4：根因分类（区分外部依赖错误与内部代码逻辑错误）
        root_cause_classifier = self.RootCauseClassifier()
        classified_causes = root_cause_classifier.classify(root_causes)
        external_root_causes = [
            cause for cause, meta in classified_causes.items()
            if meta.get("error_type") == "external_root_cause"
        ]
        internal_root_causes = [
            cause for cause, meta in classified_causes.items()
            if meta.get("error_type") != "external_root_cause"
        ]

        # 阶段5：审计报告
        report = self._generate_report(
            target, causal_graph, root_causes, confounders, evidence_paths,
        )
        report.external_root_causes = external_root_causes
        report.internal_root_causes = internal_root_causes

        # 持久化
        if self._store is not None:
            try:
                self._store.append(report.to_dict())
            except Exception as exc:
                logger.warning("因果审计报告持久化失败: %s", exc)

        return report

    def analyze_sync(
        self, failure_events: List[Dict[str, Any]], target: str,
    ) -> CausalAuditReport:
        """同步版因果分析（规则式降级，无需LLM）。"""
        goal_context = self._goal_awareness(failure_events, target)
        causal_graph = self._rule_build_graph(failure_events, goal_context)
        root_causes, confounders, evidence_paths = self._aggregate_evidence(
            causal_graph, target,
        )
        return self._generate_report(
            target, causal_graph, root_causes, confounders, evidence_paths,
        )

    # ─── 阶段1：目标感知 ────────────────────────────────────

    def _goal_awareness(
        self, events: List[Dict[str, Any]], target: str,
    ) -> Dict[str, Any]:
        """阶段1：目标感知——确定分析目标和相关变量。

        降级策略：从事件中提取工具名、错误类型、时间模式。
        """
        # 提取相关变量
        tools: Dict[str, int] = defaultdict(int)
        error_types: Dict[str, int] = defaultdict(int)
        time_gaps: List[float] = []

        prev_ts = None
        for event in events:
            tool = event.get("tool_name", event.get("tool", "unknown"))
            tools[tool] += 1

            error = event.get("error", event.get("comment", ""))
            # 提取错误类型关键词
            error_type = self._extract_error_type(error)
            error_types[error_type] += 1

            # 时间间隔模式
            ts = event.get("ts", "")
            if prev_ts and ts:
                try:
                    from datetime import datetime
                    t1 = datetime.fromisoformat(prev_ts.replace("Z", "+00:00"))
                    t2 = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    time_gaps.append((t2 - t1).total_seconds())
                except Exception:
                    pass
            prev_ts = ts

        return {
            "target": target,
            "related_tools": dict(tools),
            "error_types": dict(error_types),
            "time_pattern": {
                "avg_gap": sum(time_gaps) / len(time_gaps) if time_gaps else 0,
                "count": len(events),
            },
        }

    @staticmethod
    def _extract_error_type(error: str) -> str:
        """从错误信息提取错误类型。"""
        if not error:
            return "unknown"
        # 常见错误类型模式
        patterns = [
            (r"timeout|timed?\s*out", "timeout"),
            (r"connection|connect|network", "connection"),
            (r"permission|auth|unauthorized|forbidden", "permission"),
            (r"not\s*found|404|missing", "not_found"),
            (r"invalid|validation|schema|format", "validation"),
            (r"memory|oom|out\s*of\s*memory", "memory"),
            (r"rate\s*limit|throttl|too\s*many", "rate_limit"),
            (r"internal|500|server\s*error", "internal"),
        ]
        error_lower = error.lower()
        for pattern, etype in patterns:
            if re.search(pattern, error_lower):
                return etype
        return "other"

    # ─── 阶段2：图构建 ──────────────────────────────────────

    async def _build_graph(
        self, events: List[Dict[str, Any]], context: Dict[str, Any],
    ) -> CausalGraph:
        """阶段2：图构建——LLM生成+显式结构验证。"""
        if self.llm_client is not None:
            try:
                return await self._llm_build_graph(events, context)
            except Exception as exc:
                logger.warning("LLM因果图构建失败，降级为规则式: %s", exc)

        return self._rule_build_graph(events, context)

    def _rule_build_graph(
        self, events: List[Dict[str, Any]], context: Dict[str, Any],
    ) -> CausalGraph:
        """规则式因果图构建——基于关键词和共现统计。"""
        graph = CausalGraph(target_variable=context.get("target", ""))

        # 1. 从事件中创建节点
        tool_nodes: Dict[str, str] = {}
        error_nodes: Dict[str, str] = {}

        for i, event in enumerate(events[:20]):  # 最多20个事件
            tool = event.get("tool_name", event.get("tool", "unknown"))
            if tool not in tool_nodes:
                node_id = f"tool_{len(tool_nodes)}"
                graph.add_node(CausalNode(
                    id=node_id, name=tool, node_type="cause",
                    confidence=0.5,
                ))
                tool_nodes[tool] = node_id

            error = event.get("error", event.get("comment", ""))
            error_type = self._extract_error_type(error)
            if error_type not in error_nodes:
                node_id = f"error_{len(error_nodes)}"
                graph.add_node(CausalNode(
                    id=node_id, name=error_type, node_type="effect",
                    confidence=0.5,
                ))
                error_nodes[error_type] = node_id

        # 2. 创建目标节点
        target_id = "target"
        graph.add_node(CausalNode(
            id=target_id, name=context.get("target", "failure"),
            node_type="effect", confidence=1.0,
        ))

        # 3. 创建因果边（工具→错误类型→目标）
        for tool, tool_id in tool_nodes.items():
            count = context.get("related_tools", {}).get(tool, 1)
            strength = min(1.0, count / max(len(events), 1))
            graph.add_edge(CausalEdge(
                source=tool_id, target=target_id,
                strength=strength,
                evidence=[f"工具{tool}在{count}次事件中出现"],
                edge_type="causal",
            ))

        for etype, error_id in error_nodes.items():
            count = context.get("error_types", {}).get(etype, 1)
            strength = min(1.0, count / max(len(events), 1))
            # 错误类型→目标
            graph.add_edge(CausalEdge(
                source=error_id, target=target_id,
                strength=strength,
                evidence=[f"错误类型{etype}在{count}次事件中出现"],
                edge_type="causal",
            ))
            # 工具→错误类型（如果共现）
            for tool, tool_id in tool_nodes.items():
                graph.add_edge(CausalEdge(
                    source=tool_id, target=error_id,
                    strength=strength * 0.7,  # 间接因果，强度降低
                    evidence=[f"工具{tool}产生错误类型{etype}"],
                    edge_type="correlational",
                ))

        return graph

    async def _llm_build_graph(
        self, events: List[Dict[str, Any]], context: Dict[str, Any],
    ) -> CausalGraph:
        """LLM驱动的因果图构建。"""
        prompt = (
            "分析以下失败事件，构建因果图。\n"
            "输出格式：每行一条因果边，格式为：源节点→目标节点|强度(0-1)|类型(causal/correlational/confounding)\n\n"
            f"目标：{context.get('target', 'failure')}\n"
            f"事件：{events[:10]}\n\n"
            "因果边："
        )
        resp = await self.llm_client.chat(prompt)
        graph = CausalGraph(target_variable=context.get("target", ""))

        # 解析LLM输出
        target_id = "target"
        graph.add_node(CausalNode(
            id=target_id, name=context.get("target", "failure"),
            node_type="effect", confidence=1.0,
        ))

        for line in resp.strip().split("\n"):
            if "→" in line or "|" in line:
                try:
                    parts = line.split("|")
                    edge_part = parts[0].strip()
                    strength = float(parts[1].strip()) if len(parts) > 1 else 0.5
                    edge_type = parts[2].strip() if len(parts) > 2 else "causal"

                    if "→" in edge_part:
                        src, tgt = edge_part.split("→", 1)
                        src_name = src.strip()
                        tgt_name = tgt.strip()

                        # 添加节点
                        src_id = f"node_{len(graph.nodes)}"
                        graph.add_node(CausalNode(
                            id=src_id, name=src_name, node_type="cause",
                            confidence=strength,
                        ))
                        tgt_id = target_id if tgt_name == context.get("target", "") else f"node_{len(graph.nodes)}"
                        if tgt_id not in graph.nodes:
                            graph.add_node(CausalNode(
                                id=tgt_id, name=tgt_name, node_type="effect",
                                confidence=strength,
                            ))

                        graph.add_edge(CausalEdge(
                            source=src_id, target=tgt_id,
                            strength=strength,
                            evidence=[f"LLM因果分析: {line.strip()}"],
                            edge_type=edge_type,
                        ))
                except (ValueError, IndexError):
                    continue

        return graph

    # ─── 阶段3：证据聚合 ────────────────────────────────────

    def _aggregate_evidence(
        self, graph: CausalGraph, target: str,
    ) -> Tuple[List[CausalEdge], List[CausalEdge], List[List[str]]]:
        """阶段3：路径级因果证据聚合。"""
        target_id = None
        for nid, node in graph.nodes.items():
            if node.name == target or nid == "target":
                target_id = nid
                break

        if target_id is None:
            return [], [], []

        # 根因：无入边的因果节点
        root_causes = graph.get_root_causes(target_id)

        # 混淆因素：correlational/confounding类型的边
        confounders = [
            e for e in graph.edges
            if e.edge_type in ("correlational", "confounding") and e.target == target_id
        ]

        # 证据路径：从根因到目标的所有因果路径
        evidence_paths: List[List[str]] = []
        for rc in root_causes:
            paths = graph.get_causal_paths(rc.source, target_id)
            evidence_paths.extend(paths)

        # 按强度排序根因
        root_causes.sort(key=lambda e: e.strength, reverse=True)

        return root_causes, confounders, evidence_paths

    # ─── 阶段4：审计报告 ────────────────────────────────────

    def _generate_report(
        self,
        target: str,
        graph: CausalGraph,
        root_causes: List[CausalEdge],
        confounders: List[CausalEdge],
        evidence_paths: List[List[str]],
    ) -> CausalAuditReport:
        """阶段4：生成因果审计报告。"""
        # 计算整体置信度
        if root_causes:
            confidence = max(e.strength for e in root_causes)
        else:
            confidence = 0.0

        # 生成推荐
        recommendation = self._generate_recommendation(root_causes, confounders)

        return CausalAuditReport(
            target=target,
            causal_graph=graph,
            root_causes=root_causes,
            confounders=confounders,
            evidence_paths=evidence_paths,
            confidence=round(confidence, 3),
            recommendation=recommendation,
        )

    @staticmethod
    class RootCauseClassifier:
        """根因分类器：通过错误关键词匹配和错误类型分析区分外部依赖错误与内部代码逻辑错误。"""

        EXTERNAL_ERROR_KEYWORDS = [
            "SMTPAuthenticationError", "JSONDecodeError", "ConnectionError",
            "TimeoutError", "AuthenticationError", "PermissionError",
            "SSLError", "HTTPAuthError", "APIError", "RateLimitError",
            "CredentialError", "ConfigError", "NetworkError",
            "ConnectionRefusedError", "SocketError", "DNSSError",
        ]

        @classmethod
        def classify(cls, root_causes: List[CausalEdge]) -> Dict[str, List[CausalEdge]]:
            external = []
            internal = []
            for rc in root_causes:
                if cls._is_external(rc):
                    rc.external_root_cause = True
                    external.append(rc)
                else:
                    rc.external_root_cause = False
                    internal.append(rc)
            return {"external": external, "internal": internal}

        @classmethod
        def _is_external(cls, edge: CausalEdge) -> bool:
            error_info = str(edge.source)
            if edge.evidence:
                error_info += " " + " ".join(str(e) for e in edge.evidence)
            error_info_lower = error_info.lower()
            for keyword in cls.EXTERNAL_ERROR_KEYWORDS:
                if keyword.lower() in error_info_lower:
                    return True
            return False

    def _generate_recommendation(
        self, root_causes: List[CausalEdge], confounders: List[CausalEdge],
    ) -> str:
        """基于因果分析生成推荐。"""
        if not root_causes:
            return "未发现明确根因，建议增加观测数据或使用LLM增强分析。"

        # 使用根因分类器区分外部依赖错误与内部代码逻辑错误
        classified = self.RootCauseClassifier.classify(root_causes)
        external_causes = classified["external"]
        internal_causes = classified["internal"]

        parts = []

        # 外部依赖错误推荐
        for i, rc in enumerate(external_causes[:3]):
            src_node = rc.source
            parts.append(
                f"外部根因{i+1}: {src_node} (强度={rc.strength:.2f}), "
                f"证据: {rc.evidence[0] if rc.evidence else '无'}, "
                f"类型: external_root_cause"
            )
        if external_causes:
            parts.append(
                "触发流程: 配置/凭据更新流程（非代码修改），"
                "请检查外部服务配置、API凭据或网络连接。"
            )

        # 内部代码逻辑错误推荐
        for i, rc in enumerate(internal_causes[:3]):
            src_node = rc.source
            parts.append(
                f"内部根因{i+1}: {src_node} (强度={rc.strength:.2f}), "
                f"证据: {rc.evidence[0] if rc.evidence else '无'}, "
                f"类型: internal_code_error"
            )

        # 混淆因素警告
        if confounders:
            parts.append(
                f"警告: 发现{len(confounders)}个混淆因素，"
                "根因结论可能受混淆影响，需进一步验证。"
            )

        # 行动推荐
        if root_causes:
            top = root_causes[0]
            if getattr(top, 'external_root_cause', False):
                parts.append(
                    f"推荐: 根因'{top.source}'为外部依赖错误，"
                    "请优先执行配置/凭据更新流程，避免修改代码。"
                )
            elif top.strength >= 0.7:
                parts.append(
                    f"推荐: 优先修复根因'{top.source}'，"
                    "高置信度因果路径，预期可显著改善。"
                )
            elif top.strength >= 0.4:
                parts.append(
                    f"推荐: 建议修复根因'{top.source}'，"
                    "中等置信度，建议同时验证混淆因素。"
                )
            else:
                parts.append(
                    "推荐: 根因置信度较低，建议收集更多数据后重新分析。"
                )

        return "\n".join(parts)

    def _classify_root_cause(self, evidence):
        if len(evidence) < 2:
            raise ValueError('_classify_root_cause requires at least two root nodes')
        return self._classify_root_cause(evidence)

class ToolErrorClassifier:
    @staticmethod
    def failure_signature(error_type: str, error_message: str = "") -> str:
        auth_config_errors = {
            "SMTPAuthenticationError", "AuthenticationError",
            "ConfigError", "PermissionError", "AuthError",
            "SSLError", "ConnectionError", "CredentialError",
        }
        code_logic_errors = {
            "TypeError", "AttributeError", "ValueError",
            "KeyError", "IndexError", "NameError",
            "SyntaxError", "RuntimeError", "NotImplementedError",
            "TypeError", "ArithmeticError", "ZeroDivisionError",
        }
        if error_type in auth_config_errors:
            return "auth_config_failure"
        if error_type in code_logic_errors:
            return "code_logic_failure"
        return "unknown_failure"