# -*- coding: utf-8 -*-
"""任务分解器 - Task Decomposer

PIKE-RAG核心组件之一:
- 复杂任务分解为子任务
- 子任务执行计划编排
- 任务依赖管理
- 执行结果聚合
"""

from __future__ import annotations

import re
import hashlib
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Set
from enum import Enum

logger = __import__("logging").getLogger(__name__)


class TaskType(Enum):
    """任务类型"""
    RETRIEVAL = "retrieval"           # 检索任务
    EXTRACTION = "extraction"          # 抽取任务
    REASONING = "reasoning"           # 推理任务
    SYNTHESIS = "synthesis"           # 综合任务
    VERIFICATION = "verification"     # 验证任务
    OTHER = "other"                   # 其他任务


class TaskStatus(Enum):
    """任务状态"""
    PENDING = "pending"       # 待执行
    RUNNING = "running"       # 执行中
    COMPLETED = "completed"   # 已完成
    FAILED = "failed"         # 失败
    SKIPPED = "skipped"       # 跳过


@dataclass
class SubTask:
    """子任务"""
    task_id: str
    task_type: TaskType
    description: str
    dependencies: List[str] = field(default_factory=list)  # 依赖的任务ID
    status: TaskStatus = TaskStatus.PENDING
    result: Any = None
    error: str = ""
    confidence: float = 0.0
    execution_order: int = 0

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "task_id": self.task_id,
            "task_type": self.task_type.value,
            "description": self.description,
            "dependencies": self.dependencies,
            "status": self.status.value,
            "result": self.result,
            "error": self.error,
            "confidence": self.confidence,
            "execution_order": self.execution_order,
        }


@dataclass
class ExecutionPlan:
    """执行计划"""
    plan_id: str
    query: str
    tasks: List[SubTask]
    execution_order: List[str] = field(default_factory=list)  # 任务ID列表
    final_answer: str = ""
    overall_confidence: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "plan_id": self.plan_id,
            "query": self.query,
            "tasks": [task.to_dict() for task in self.tasks],
            "execution_order": self.execution_order,
            "final_answer": self.final_answer,
            "overall_confidence": self.overall_confidence,
        }


class TaskDecomposer:
    """任务分解器

    将复杂查询分解为可执行的子任务序列。
    支持:
    - 自动识别子任务
    - 任务依赖分析
    - 执行顺序编排
    - 结果聚合
    """

    def __init__(
        self,
        use_llm: bool = False,
        llm_client: Optional[Any] = None
    ):
        """初始化任务分解器

        Args:
            use_llm: 是否使用LLM进行分解
            llm_client: LLM客户端
        """
        self.use_llm = use_llm
        self.llm_client = llm_client
        self._task_counter = 0

    def decompose(
        self,
        query: str,
        query_type: Optional[str] = None
    ) -> ExecutionPlan:
        """分解任务

        Args:
            query: 查询问题
            query_type: 问题类型(来自QueryClassifier)

        Returns:
            ExecutionPlan: 执行计划
        """
        plan_id = self._generate_plan_id()

        if self.use_llm and self.llm_client:
            return self._decompose_with_llm(query, query_type, plan_id)
        return self._decompose_with_rules(query, query_type, plan_id)

    def _decompose_with_rules(
        self,
        query: str,
        query_type: Optional[str],
        plan_id: str
    ) -> ExecutionPlan:
        """使用规则进行任务分解"""
        tasks: List[SubTask] = []

        # 基础任务: 检索
        retrieval_task = SubTask(
            task_id=self._next_task_id(),
            task_type=TaskType.RETRIEVAL,
            description=f"检索与 '{query}' 相关的信息"
        )
        tasks.append(retrieval_task)

        # 根据问题类型添加额外任务
        if query_type:
            if query_type == "bridging":
                # 需要关联推理
                tasks.append(SubTask(
                    task_id=self._next_task_id(),
                    task_type=TaskType.REASONING,
                    description="关联多个知识片段进行推理",
                    dependencies=[retrieval_task.task_id]
                ))
                tasks.append(SubTask(
                    task_id=self._next_task_id(),
                    task_type=TaskType.VERIFICATION,
                    description="验证推理结果的正确性",
                    dependencies=[tasks[-1].task_id]
                ))

            elif query_type == "comparative":
                # 需要比较
                tasks.append(SubTask(
                    task_id=self._next_task_id(),
                    task_type=TaskType.EXTRACTION,
                    description="抽取需要比较的实体信息",
                    dependencies=[retrieval_task.task_id]
                ))
                tasks.append(SubTask(
                    task_id=self._next_task_id(),
                    task_type=TaskType.SYNTHESIS,
                    description="综合比较结果",
                    dependencies=[tasks[-1].task_id]
                ))

            elif query_type == "quantitative":
                # 需要定量分析
                tasks.append(SubTask(
                    task_id=self._next_task_id(),
                    task_type=TaskType.EXTRACTION,
                    description="抽取数值数据",
                    dependencies=[retrieval_task.task_id]
                ))
                tasks.append(SubTask(
                    task_id=self._next_task_id(),
                    task_type=TaskType.REASONING,
                    description="进行计算和推理",
                    dependencies=[tasks[-1].task_id]
                ))

            elif query_type == "summarizing":
                # 需要总结
                tasks.append(SubTask(
                    task_id=self._next_task_id(),
                    task_type=TaskType.SYNTHESIS,
                    description="总结检索到的信息",
                    dependencies=[retrieval_task.task_id]
                ))

            elif query_type == "predictive":
                # 需要预测
                tasks.append(SubTask(
                    task_id=self._next_task_id(),
                    task_type=TaskType.EXTRACTION,
                    description="抽取相关历史数据和趋势",
                    dependencies=[retrieval_task.task_id]
                ))
                tasks.append(SubTask(
                    task_id=self._next_task_id(),
                    task_type=TaskType.REASONING,
                    description="基于数据进行预测推理",
                    dependencies=[tasks[-1].task_id]
                ))

        # 默认添加综合任务
        synthesis_task = SubTask(
            task_id=self._next_task_id(),
            task_type=TaskType.SYNTHESIS,
            description="综合所有信息生成最终答案",
            dependencies=[tasks[-1].task_id] if tasks else []
        )
        tasks.append(synthesis_task)

        # 计算执行顺序
        execution_order = self._compute_execution_order(tasks)

        # 设置执行顺序
        for task in tasks:
            if task.status == TaskStatus.PENDING:
                task.execution_order = execution_order.index(task.task_id)

        return ExecutionPlan(
            plan_id=plan_id,
            query=query,
            tasks=tasks,
            execution_order=execution_order
        )

    def _decompose_with_llm(
        self,
        query: str,
        query_type: Optional[str],
        plan_id: str
    ) -> ExecutionPlan:
        """使用LLM进行任务分解"""
        prompt = f"""将以下查询分解为具体的执行任务。

查询: {query}
问题类型: {query_type or "未知"}

任务类型说明:
- retrieval: 从知识库检索相关信息
- extraction: 从检索结果中抽取关键信息
- reasoning: 进行推理分析
- synthesis: 综合信息生成答案
- verification: 验证结果的正确性

返回JSON格式:
{{
    "tasks": [
        {{
            "task_type": "任务类型",
            "description": "任务描述",
            "dependencies": ["依赖的任务ID列表"]
        }},
        ...
    ]
}}
"""
        try:
            response = self.llm_client.chat(comessages=[{"role": "user", "content": prompt}])
            import json
            data = json.loads(response)

            tasks = []
            for i, task_data in enumerate(data.get("tasks", [])):
                task = SubTask(
                    task_id=self._next_task_id(),
                    task_type=TaskType(task_data.get("task_type", "other")),
                    description=task_data.get("description", ""),
                    dependencies=task_data.get("dependencies", [])
                )
                tasks.append(task)

            execution_order = self._compute_execution_order(tasks)

            return ExecutionPlan(
                plan_id=plan_id,
                query=query,
                tasks=tasks,
                execution_order=execution_order
            )
        except Exception as e:
            logger.warning(f"LLM任务分解失败，回退到规则分解: {e}")
            return self._decompose_with_rules(query, query_type, plan_id)

    def _compute_execution_order(self, tasks: List[SubTask]) -> List[str]:
        """计算任务执行顺序(拓扑排序)

        Args:
            tasks: 任务列表

        Returns:
            List[str]: 任务ID的有序列表
        """
        # 构建依赖图
        graph: Dict[str, Set[str]] = {task.task_id: set(task.dependencies) for task in tasks}
        in_degree: Dict[str, int] = {task.task_id: len(task.dependencies) for task in tasks}

        # Kahn算法
        queue = [tid for tid, degree in in_degree.items() if degree == 0]
        result = []

        while queue:
            current = queue.pop(0)
            result.append(current)

            for tid, deps in graph.items():
                if current in deps:
                    in_degree[tid] -= 1
                    if in_degree[tid] == 0:
                        queue.append(tid)

        # 处理循环依赖(如果有)
        if len(result) < len(tasks):
            remaining = [t.task_id for t in tasks if t.task_id not in result]
            result.extend(remaining)

        return result

    def merge_results(
        self,
        plan: ExecutionPlan,
        task_results: Dict[str, Any]
    ) -> Dict[str, Any]:
        """合并子任务结果

        Args:
            plan: 执行计划
            task_results: 任务ID -> 结果的映射

        Returns:
            Dict[str, Any]: 合并后的结果
        """
        all_results = []
        for task in plan.tasks:
            if task.task_id in task_results:
                all_results.append(task_results[task.task_id])

        # 计算整体置信度
        confidences = [
            task_results.get(tid, {}).get("confidence", 0.0)
            for tid in plan.execution_order
            if tid in task_results
        ]
        overall_confidence = sum(confidences) / len(confidences) if confidences else 0.0

        return {
            "query": plan.query,
            "task_results": all_results,
            "execution_order": plan.execution_order,
            "overall_confidence": overall_confidence,
            "num_tasks": len(plan.tasks),
            "completed_tasks": len([r for r in all_results if r])
        }

    def _next_task_id(self) -> str:
        """生成下一个任务ID"""
        self._task_counter += 1
        return f"task_{self._task_counter}"

    def _generate_plan_id(self) -> str:
        """生成计划ID"""
        import time
        content = f"{time.time()}_{self._task_counter}"
        return hashlib.md5(content.encode()).hexdigest()[:8]

    def get_required_tasks(self, query_type: Optional[str]) -> List[TaskType]:
        """获取指定问题类型需要的任务类型

        Args:
            query_type: 问题类型

        Returns:
            List[TaskType]: 任务类型列表
        """
        task_mapping = {
            "factual": [TaskType.RETRIEVAL, TaskType.SYNTHESIS],
            "bridging": [TaskType.RETRIEVAL, TaskType.REASONING, TaskType.VERIFICATION, TaskType.SYNTHESIS],
            "quantitative": [TaskType.RETRIEVAL, TaskType.EXTRACTION, TaskType.REASONING, TaskType.SYNTHESIS],
            "comparative": [TaskType.RETRIEVAL, TaskType.EXTRACTION, TaskType.SYNTHESIS],
            "summarizing": [TaskType.RETRIEVAL, TaskType.SYNTHESIS],
            "predictive": [TaskType.RETRIEVAL, TaskType.EXTRACTION, TaskType.REASONING, TaskType.SYNTHESIS],
            "creative": [TaskType.RETRIEVAL, TaskType.SYNTHESIS],
        }
        return task_mapping.get(query_type, [TaskType.RETRIEVAL, TaskType.SYNTHESIS])