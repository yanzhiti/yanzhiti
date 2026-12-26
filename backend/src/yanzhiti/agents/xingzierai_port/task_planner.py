# -*- coding: utf-8 -*-
"""智能任务规划器 - Task Planner

基于 ReAct 和 Plan-and-Execute 框架，实现智能任务分解和规划。

功能:
1. 自动任务分解 - 将复杂任务分解为可执行的子任务
2. 依赖关系分析 - 分析子任务之间的依赖关系
3. 执行顺序规划 - 确定最优执行顺序
4. 动态调整 - 根据执行反馈动态调整计划

使用示例:
    planner = TaskPlanner()
    plan = planner.create_plan("帮我创建一个网站，包含首页、关于页面和联系页面")
    for step in plan.steps:
        print(f"步骤 {step.order}: {step.description}")
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

logger = logging.getLogger(__name__)


class TaskStatus(Enum):
    """任务状态枚举."""
    PENDING = "pending"      # 待执行
    IN_PROGRESS = "in_progress"  # 执行中
    COMPLETED = "completed"  # 已完成
    FAILED = "failed"        # 失败
    SKIPPED = "skipped"      # 已跳过


@dataclass
class SubTask:
    """子任务定义."""
    id: str                          # 任务唯一标识
    description: str                 # 任务描述
    order: int                       # 执行顺序
    dependencies: list[str] = field(default_factory=list)  # 依赖的任务ID
    status: TaskStatus = TaskStatus.PENDING
    result: Optional[str] = None     # 执行结果
    error: Optional[str] = None      # 错误信息
    estimated_time: Optional[int] = None  # 预估时间(秒)
    tools_required: list[str] = field(default_factory=list)  # 需要的工具


@dataclass
class TaskPlan:
    """任务计划."""
    original_task: str               # 原始任务描述
    steps: list[SubTask]             # 子任务列表
    created_at: str                  # 创建时间
    total_steps: int = 0             # 总步骤数
    completed_steps: int = 0         # 已完成步骤数
    
    def __post_init__(self):
        self.total_steps = len(self.steps)
        self.completed_steps = sum(
            1 for step in self.steps 
            if step.status == TaskStatus.COMPLETED
        )


class TaskPlanner:
    """智能任务规划器.
    
    基于大模型的推理能力，自动分析任务并生成执行计划。
    """
    
    # 常见任务模式识别
    TASK_PATTERNS = {
        "web_development": {
            "keywords": ["网站", "网页", "web", "html", "css", "javascript", "frontend"],
            "typical_steps": ["需求分析", "技术选型", "页面设计", "代码实现", "测试部署"]
        },
        "data_analysis": {
            "keywords": ["数据分析", "统计", "图表", "可视化", "pandas", "excel", "csv"],
            "typical_steps": ["数据收集", "数据清洗", "数据分析", "结果可视化", "报告生成"]
        },
        "document_creation": {
            "keywords": ["文档", "报告", "ppt", "word", "pdf", "写作", "生成"],
            "typical_steps": ["内容规划", "大纲设计", "内容撰写", "格式排版", "审核优化"]
        },
        "code_development": {
            "keywords": ["代码", "程序", "开发", "编程", "python", "javascript", "api"],
            "typical_steps": ["需求理解", "架构设计", "代码编写", "单元测试", "集成测试"]
        },
        "automation": {
            "keywords": ["自动化", "脚本", "批量", "定时", "cron", "workflow"],
            "typical_steps": ["流程分析", "脚本设计", "代码实现", "测试验证", "部署监控"]
        }
    }
    
    def __init__(self) -> None:
        """初始化任务规划器."""
        self.current_plan: Optional[TaskPlan] = None
        
    def detect_task_type(self, task_description: str) -> str:
        """检测任务类型.
        
        Args:
            task_description: 任务描述
            
        Returns:
            任务类型标识
        """
        task_lower = task_description.lower()
        
        scores = {}
        for task_type, pattern in self.TASK_PATTERNS.items():
            score = sum(
                1 for keyword in pattern["keywords"] 
                if keyword in task_lower
            )
            if score > 0:
                scores[task_type] = score
        
        if scores:
            return max(scores, key=scores.get)
        return "general"
    
    def create_plan(self, task_description: str) -> TaskPlan:
        """创建任务计划.
        
        分析任务描述，生成详细的执行计划。
        
        Args:
            task_description: 任务描述
            
        Returns:
            任务计划对象
        """
        from datetime import datetime
        
        logger.info(f"Creating plan for task: {task_description}")
        
        # 检测任务类型
        task_type = self.detect_task_type(task_description)
        logger.info(f"Detected task type: {task_type}")
        
        # 基于任务类型生成步骤
        steps = self._generate_steps(task_description, task_type)
        
        plan = TaskPlan(
            original_task=task_description,
            steps=steps,
            created_at=datetime.now().isoformat()
        )
        
        self.current_plan = plan
        logger.info(f"Plan created with {len(steps)} steps")
        
        return plan
    
    def _generate_steps(self, task_description: str, task_type: str) -> list[SubTask]:
        """生成任务步骤.
        
        Args:
            task_description: 任务描述
            task_type: 任务类型
            
        Returns:
            子任务列表
        """
        steps = []
        
        # 基于任务类型生成基础步骤
        if task_type in self.TASK_PATTERNS:
            pattern = self.TASK_PATTERNS[task_type]
            typical_steps = pattern["typical_steps"]
            
            for i, step_name in enumerate(typical_steps, 1):
                subtask = SubTask(
                    id=f"step_{i}",
                    description=f"{step_name}: {self._get_step_description(task_type, step_name, task_description)}",
                    order=i,
                    dependencies=[f"step_{i-1}"] if i > 1 else [],
                    estimated_time=self._estimate_time(task_type, step_name)
                )
                steps.append(subtask)
        else:
            # 通用任务分解
            steps = self._general_task_decomposition(task_description)
        
        return steps
    
    def _get_step_description(self, task_type: str, step_name: str, original_task: str) -> str:
        """获取步骤描述.
        
        Args:
            task_type: 任务类型
            step_name: 步骤名称
            original_task: 原始任务
            
        Returns:
            步骤详细描述
        """
        descriptions = {
            "web_development": {
                "需求分析": f"分析'{original_task}'的需求，确定功能列表和技术方案",
                "技术选型": "选择合适的前端框架、后端技术和数据库",
                "页面设计": "设计网站结构和页面布局",
                "代码实现": "编写HTML、CSS和JavaScript代码",
                "测试部署": "测试功能并部署网站"
            },
            "data_analysis": {
                "数据收集": f"收集'{original_task}'所需的数据源",
                "数据清洗": "清理和预处理原始数据",
                "数据分析": "执行统计分析和数据挖掘",
                "结果可视化": "创建图表和可视化展示",
                "报告生成": "生成数据分析报告"
            },
            "document_creation": {
                "内容规划": f"规划'{original_task}'的内容结构",
                "大纲设计": "设计文档大纲和章节结构",
                "内容撰写": "撰写文档正文内容",
                "格式排版": "设置格式、样式和排版",
                "审核优化": "检查内容并优化表达"
            },
            "code_development": {
                "需求理解": f"理解'{original_task}'的功能需求",
                "架构设计": "设计代码架构和模块划分",
                "代码编写": "实现核心功能代码",
                "单元测试": "编写并运行单元测试",
                "集成测试": "进行系统集成测试"
            },
            "automation": {
                "流程分析": f"分析'{original_task}'的自动化流程",
                "脚本设计": "设计自动化脚本架构",
                "代码实现": "编写自动化脚本",
                "测试验证": "测试脚本功能",
                "部署监控": "部署脚本并设置监控"
            }
        }
        
        return descriptions.get(task_type, {}).get(step_name, f"执行{step_name}")
    
    def _estimate_time(self, task_type: str, step_name: str) -> int:
        """预估步骤执行时间.
        
        Args:
            task_type: 任务类型
            step_name: 步骤名称
            
        Returns:
            预估时间(秒)
        """
        # 基础时间预估（分钟转换为秒）
        base_times = {
            "需求分析": 300,
            "技术选型": 180,
            "页面设计": 600,
            "代码实现": 1200,
            "测试部署": 300,
            "数据收集": 600,
            "数据清洗": 900,
            "数据分析": 1200,
            "结果可视化": 600,
            "报告生成": 300,
            "内容规划": 180,
            "大纲设计": 240,
            "内容撰写": 900,
            "格式排版": 300,
            "审核优化": 300,
            "需求理解": 300,
            "架构设计": 600,
            "代码编写": 1800,
            "单元测试": 600,
            "集成测试": 900,
            "流程分析": 300,
            "脚本设计": 600,
            "脚本实现": 900,
            "测试验证": 300,
            "部署监控": 300
        }
        
        return base_times.get(step_name, 600)
    
    def _general_task_decomposition(self, task_description: str) -> list[SubTask]:
        """通用任务分解.
        
        对于无法识别类型的任务，使用通用分解策略。
        
        Args:
            task_description: 任务描述
            
        Returns:
            子任务列表
        """
        # 简单的通用分解：分析 -> 执行 -> 验证
        return [
            SubTask(
                id="step_1",
                description=f"任务分析: 理解'{task_description}'的需求和目标",
                order=1,
                estimated_time=300
            ),
            SubTask(
                id="step_2",
                description="方案设计: 设计解决方案和实施步骤",
                order=2,
                dependencies=["step_1"],
                estimated_time=600
            ),
            SubTask(
                id="step_3",
                description="执行实施: 按照方案执行任务",
                order=3,
                dependencies=["step_2"],
                estimated_time=1200
            ),
            SubTask(
                id="step_4",
                description="结果验证: 检查结果并优化",
                order=4,
                dependencies=["step_3"],
                estimated_time=300
            )
        ]
    
    def update_step_status(
        self, 
        step_id: str, 
        status: TaskStatus, 
        result: Optional[str] = None,
        error: Optional[str] = None
    ) -> bool:
        """更新步骤状态.
        
        Args:
            step_id: 步骤ID
            status: 新状态
            result: 执行结果
            error: 错误信息
            
        Returns:
            是否更新成功
        """
        if not self.current_plan:
            logger.warning("No active plan to update")
            return False
        
        for step in self.current_plan.steps:
            if step.id == step_id:
                step.status = status
                if result:
                    step.result = result
                if error:
                    step.error = error
                
                logger.info(f"Updated step {step_id} to {status.value}")
                
                # 更新计划统计
                self.current_plan.completed_steps = sum(
                    1 for s in self.current_plan.steps 
                    if s.status == TaskStatus.COMPLETED
                )
                
                return True
        
        logger.warning(f"Step {step_id} not found in current plan")
        return False
    
    def get_next_executable_step(self) -> Optional[SubTask]:
        """获取下一个可执行的步骤.
        
        返回所有依赖都已完成的待执行步骤。
        
        Returns:
            下一个可执行的子任务，如果没有则返回None
        """
        if not self.current_plan:
            return None
        
        completed_ids = {
            step.id for step in self.current_plan.steps 
            if step.status == TaskStatus.COMPLETED
        }
        
        for step in self.current_plan.steps:
            if step.status == TaskStatus.PENDING:
                # 检查所有依赖是否已完成
                if all(dep in completed_ids for dep in step.dependencies):
                    return step
        
        return None
    
    def get_plan_progress(self) -> dict[str, Any]:
        """获取计划执行进度.
        
        Returns:
            进度信息字典
        """
        if not self.current_plan:
            return {"error": "No active plan"}
        
        total = self.current_plan.total_steps
        completed = self.current_plan.completed_steps
        progress_pct = (completed / total * 100) if total > 0 else 0
        
        status_counts = {}
        for status in TaskStatus:
            count = sum(1 for step in self.current_plan.steps if step.status == status)
            if count > 0:
                status_counts[status.value] = count
        
        return {
            "total_steps": total,
            "completed_steps": completed,
            "progress_percentage": round(progress_pct, 1),
            "status_breakdown": status_counts,
            "is_complete": completed == total,
            "current_plan": self.current_plan.original_task
        }
    
    def to_json(self) -> str:
        """将当前计划转换为JSON字符串.
        
        Returns:
            JSON字符串
        """
        if not self.current_plan:
            return json.dumps({"error": "No active plan"})
        
        plan_dict = {
            "original_task": self.current_plan.original_task,
            "created_at": self.current_plan.created_at,
            "total_steps": self.current_plan.total_steps,
            "completed_steps": self.current_plan.completed_steps,
            "steps": [
                {
                    "id": step.id,
                    "description": step.description,
                    "order": step.order,
                    "status": step.status.value,
                    "dependencies": step.dependencies,
                    "result": step.result,
                    "error": step.error,
                    "estimated_time": step.estimated_time
                }
                for step in self.current_plan.steps
            ]
        }
        
        return json.dumps(plan_dict, ensure_ascii=False, indent=2)


# 全局任务规划器实例
_task_planner_instance: Optional[TaskPlanner] = None


def get_task_planner() -> TaskPlanner:
    """获取全局任务规划器实例.
    
    Returns:
        TaskPlanner实例
    """
    global _task_planner_instance
    if _task_planner_instance is None:
        _task_planner_instance = TaskPlanner()
    return _task_planner_instance
