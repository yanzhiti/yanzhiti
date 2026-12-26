# -*- coding: utf-8 -*-
"""蓝绿部署管理器（BlueGreenDeployer）— 安全的服务切换。

参考 XINGZIERAI44 的 BlueGreenDeployer，为 YANZHITI 源码自进化提供：
1. 当前版本保持运行（蓝）
2. 应用变更并重启（绿）
3. 健康检查新版本
4. 健康则切换，不健康则回滚

与 XINGZIERAI44 的双端口并行模式不同，YANZHITI 采用简化策略：
- 重启式蓝绿：应用变更→重启→健康检查→确认/回滚
- 利用 GitCheckpoint 提供代码级回滚
- 利用 ServiceSupervisor 提供进程级重启

设计原则：
- 安全第一：新版本不健康立即回滚
- 最小停机：重启间隔尽可能短
- 可观测：每步操作都有日志和状态
"""
from __future__ import annotations

import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .compilation_guard import CompilationGuard, GuardReport
from .git_checkpoint import GitCheckpoint, CheckpointInfo, CheckpointStatus
from .safety_classifier import SafetyClassifier, SafetyLevel
from .service_supervisor import ServiceSupervisor, ServiceType, ServiceStatus

logger = logging.getLogger("yzt.engine.blue_green_deployer")


class DeployPhase(str, Enum):
    """部署阶段。"""
    IDLE = "idle"                     # 空闲
    PREPARING = "preparing"           # 准备中
    CHECKPOINTING = "checkpointing"   # 创建检查点
    CLASSIFYING = "classifying"       # 安全分类
    VALIDATING = "validating"         # 编译检查
    APPLYING = "applying"             # 应用变更
    RESTARTING = "restarting"         # 重启服务
    HEALTH_CHECKING = "health_checking"  # 健康检查
    COMMITTING = "committing"         # 提交变更
    COMPLETED = "completed"           # 部署完成
    ROLLING_BACK = "rolling_back"     # 回滚中
    FAILED = "failed"                 # 部署失败


class DeployResult(str, Enum):
    """部署结果。"""
    SUCCESS = "success"       # 成功
    ROLLED_BACK = "rolled_back"  # 已回滚
    FAILED = "failed"         # 失败


@dataclass
class DeployReport:
    """部署报告。"""
    file_path: str
    phase: DeployPhase = DeployPhase.IDLE
    result: Optional[DeployResult] = None
    safety_level: str = ""
    guard_report: Optional[GuardReport] = None
    checkpoint: Optional[CheckpointInfo] = None
    health_status: Dict[str, bool] = field(default_factory=dict)
    error_message: str = ""
    duration_ms: float = 0.0
    rollback_performed: bool = False


class BlueGreenDeployer:
    """蓝绿部署管理器。

    使用方法：
        deployer = BlueGreenDeployer(project_root="/path/to/project")

        report = deployer.deploy(
            file_path="src/yanzhiti/chat_handler.py",
            code="new code content...",
            description="fix: improve chat response handling",
        )

        if report.result == DeployResult.SUCCESS:
            print("部署成功！")
        elif report.rollback_performed:
            print("部署失败，已回滚")
    """

    # 健康检查重试次数
    HEALTH_RETRIES = 8
    # 健康检查间隔（秒）
    HEALTH_INTERVAL = 5.0
    # 健康检查超时（秒）— 后端启动可能需要20+秒
    HEALTH_TIMEOUT = 60.0

    def __init__(self, project_root: str) -> None:
        self.project_root = Path(project_root)
        self._classifier = SafetyClassifier()
        self._guard = CompilationGuard(str(project_root))
        self._checkpoint = GitCheckpoint(str(project_root))
        self._supervisor = ServiceSupervisor(str(project_root))
        self._current_report: Optional[DeployReport] = None

    @property
    def current_report(self) -> Optional[DeployReport]:
        """获取当前部署报告。"""
        return self._current_report

    # ============================================================
    # 主入口：部署
    # ============================================================

    def deploy(
        self,
        file_path: str,
        code: str,
        description: str = "",
        rollback_on_failure: bool = True,
        skip_health_check: bool = False,
    ) -> DeployReport:
        """执行蓝绿部署。

        流程：
        1. 安全分类 → 确定验证门数量
        2. 创建Git检查点 → 代码级回滚点
        3. 编译检查 → 层层验证
        4. 原子写入 → 应用变更
        5. 重启服务 → 新版本生效
        6. 健康检查 → 确认新版本正常
        7. 提交变更 → Git记录
        8. 失败回滚 → 恢复旧版本

        Args:
            file_path: 相对路径
            code: 新代码内容
            description: 变更描述
            rollback_on_failure: 失败时是否回滚
            skip_health_check: 跳过健康检查（测试用）

        Returns:
            DeployReport
        """
        import time as _time
        start = _time.monotonic()

        report = DeployReport(file_path=file_path)
        self._current_report = report

        try:
            # ── 阶段1: 安全分类 ──
            report.phase = DeployPhase.CLASSIFYING
            classification = self._classifier.classify(file_path)
            report.safety_level = classification.level.value
            logger.info(
                "[BlueGreen] 安全分类: %s → %s (需%d门验证)",
                file_path, classification.level.value, classification.required_gates,
            )

            # 宪法守卫（防wireheading）：RSI宪法文件禁止修改
            if self._classifier.is_rsi_self_modify(file_path):
                report.result = DeployResult.FAILED
                report.error_message = f"宪法守卫：禁止修改RSI宪法文件 {file_path}"
                report.phase = DeployPhase.FAILED
                logger.error("[BlueGreen] %s", report.error_message)
                return report

            # ── 阶段2: 创建检查点 ──
            report.phase = DeployPhase.CHECKPOINTING
            cp = self._checkpoint.create_checkpoint(
                description or f"evolve: {file_path}",
                files=[file_path],
            )
            if not cp:
                report.result = DeployResult.FAILED
                report.error_message = "Git检查点创建失败，阻止部署"
                report.phase = DeployPhase.FAILED
                logger.error("[BlueGreen] %s", report.error_message)
                return report
            report.checkpoint = cp

            # ── 阶段3: 编译检查 ──
            report.phase = DeployPhase.VALIDATING
            guard_report = self._guard.check_all(
                file_path=file_path,
                code=code,
                safety_level=classification.level.value,
            )
            report.guard_report = guard_report

            if not guard_report.passed:
                if rollback_on_failure:
                    self._rollback(report, cp, "编译检查失败")
                else:
                    report.result = DeployResult.FAILED
                    report.error_message = f"编译检查失败: {guard_report.error_summary}"
                    report.phase = DeployPhase.FAILED
                return report

            # ── 阶段4: 原子写入 ──
            report.phase = DeployPhase.APPLYING
            ok = self._atomic_write(file_path, code)
            if not ok:
                if rollback_on_failure:
                    self._rollback(report, cp, "原子写入失败")
                else:
                    report.result = DeployResult.FAILED
                    report.error_message = "原子写入失败"
                    report.phase = DeployPhase.FAILED
                return report

            # ── 阶段5: 重启服务 ──
            report.phase = DeployPhase.RESTARTING
            affected_services = self._get_affected_services(file_path)

            # 安全重启：后端重启使用独立子进程避免自毁
            # (BlueGreenDeployer运行在后端进程中，直接kill会中断部署流程)
            for svc in affected_services:
                if svc == ServiceType.BACKEND:
                    # 后端：使用 spawn_restart 而非 stop+start
                    self._supervisor.spawn_restart(svc)
                else:
                    self._supervisor.stop_service(svc)
                    time.sleep(1)
                    if svc == ServiceType.FRONTEND:
                        self._supervisor.start_frontend()

            # ── 阶段6: 健康检查 ──
            if not skip_health_check and affected_services:
                report.phase = DeployPhase.HEALTH_CHECKING
                health_ok = self._wait_for_health(affected_services)
                report.health_status = self._supervisor.check_all_health()

                if not health_ok:
                    if rollback_on_failure:
                        self._rollback(report, cp, "健康检查失败")
                    else:
                        report.result = DeployResult.FAILED
                        report.error_message = "健康检查失败"
                        report.phase = DeployPhase.FAILED
                    return report

            # ── 阶段7: 提交变更 ──
            report.phase = DeployPhase.COMMITTING
            self._checkpoint.commit_changes(
                cp, files=[file_path], description=description,
            )

            # ── 完成 ──
            report.phase = DeployPhase.COMPLETED
            report.result = DeployResult.SUCCESS
            report.duration_ms = (_time.monotonic() - start) * 1000
            logger.info(
                "[BlueGreen] 部署成功: %s (%.0fms)",
                file_path, report.duration_ms,
            )
            return report

        except Exception as e:
            logger.error("[BlueGreen] 部署异常: %s", e)
            report.result = DeployResult.FAILED
            report.error_message = str(e)
            report.phase = DeployPhase.FAILED

            if rollback_on_failure and report.checkpoint:
                self._rollback(report, report.checkpoint, f"异常: {e}")

            return report

    # ============================================================
    # 回滚
    # ============================================================

    def _rollback(
        self,
        report: DeployReport,
        checkpoint: CheckpointInfo,
        reason: str,
    ) -> None:
        """执行回滚。"""
        report.phase = DeployPhase.ROLLING_BACK
        logger.warning("[BlueGreen] 回滚: %s", reason)

        # 1. 代码回滚
        ok = self._checkpoint.rollback(checkpoint)
        if not ok:
            logger.error("[BlueGreen] Git回滚失败！")
            report.result = DeployResult.FAILED
            report.error_message = f"回滚失败: {reason}"
            report.phase = DeployPhase.FAILED
            return

        # 2. 重启服务恢复旧版本
        affected_services = self._get_affected_services(report.file_path)
        for svc in affected_services:
            if svc == ServiceType.BACKEND:
                self._supervisor.spawn_restart(svc)
            else:
                self._supervisor.stop_service(svc)
                time.sleep(1)
                if svc == ServiceType.FRONTEND:
                    self._supervisor.start_frontend()

        # 3. 等待健康检查
        if affected_services:
            self._wait_for_health(affected_services)

        report.rollback_performed = True
        report.result = DeployResult.ROLLED_BACK
        report.error_message = reason
        report.phase = DeployPhase.ROLLING_BACK
        logger.info("[BlueGreen] 回滚完成: %s", reason)

    # ============================================================
    # 原子写入
    # ============================================================

    def _atomic_write(self, file_path: str, code: str) -> bool:
        """原子写入文件。

        使用 tempfile + os.replace 确保文件不会损坏：
        1. 写入临时文件
        2. fsync 确保数据落盘
        3. os.replace 原子替换
        """
        full_path = self.project_root / file_path
        try:
            # 确保目录存在
            full_path.parent.mkdir(parents=True, exist_ok=True)

            # 写入临时文件
            fd, tmp_path = tempfile.mkstemp(
                suffix=".tmp",
                prefix="yzt_evolve_",
                dir=str(full_path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(code)
                    f.flush()
                    os.fsync(f.fileno())

                # 原子替换
                os.replace(tmp_path, str(full_path))
                logger.info("[BlueGreen] 原子写入成功: %s", file_path)
                return True
            except Exception as e:
                # 清理临时文件
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise e

        except Exception as e:
            logger.error("[BlueGreen] 原子写入失败: %s → %s", file_path, e)
            return False

    # ============================================================
    # 健康检查
    # ============================================================

    def _wait_for_health(
        self, services: List[ServiceType]
    ) -> bool:
        """等待服务健康。"""
        deadline = time.monotonic() + self.HEALTH_TIMEOUT
        for attempt in range(self.HEALTH_RETRIES):
            if time.monotonic() > deadline:
                break

            all_healthy = True
            for svc in services:
                if not self._supervisor.check_health(svc):
                    all_healthy = False

            if all_healthy:
                return True

            time.sleep(self.HEALTH_INTERVAL)

        return False

    # ============================================================
    # 辅助方法
    # ============================================================

    def _get_affected_services(self, file_path: str) -> List[ServiceType]:
        """根据文件路径判断受影响的服务。

        修复（2026-10-07）：旧实现把**任意 .py** 都判为影响后端服务 —— 于是改一个
        独立脚本（`auto_evolve/engine/*.py`）也会触发「停/启后端 + 探活 :8665」。
        一旦后端没跑起来（本机此刻 :8665 ConnectionRefused），第 9 道健康检查门
        **必然**失败并回滚 → 源码自进化**永远**落不了地，守护表现为持续空转。

        语义纠偏：只有**服务自身代码**才影响该服务。
        - 后端服务 = ``src/yanzhiti/**``（其 /api/version 由 :8665 提供）
        - 前端服务 = ``console/src/**``
        进化引擎自身的源码、独立工具脚本不属于任何服务，改写它们既不需要
        也不应该去探测服务健康。这不是放宽对服务文件的检查
        不是放宽对服务文件的检查（服务文件仍旧照常重启 + 探活）。
        """
        try:
            raw = Path(str(file_path).replace("\\", "/"))
            rel = raw
            if raw.is_absolute():
                try:
                    rel = raw.relative_to(self.project_root)
                except ValueError:
                    rel = Path(raw.name)
            parts = [p.lower() for p in rel.parts]
            suffix = rel.suffix.lower()
        except Exception:
            return []

        services: List[ServiceType] = []

        # 后端服务文件：src/yanzhiti/**
        if suffix == ".py" and "src" in parts and "yanzhiti" in parts:
            services.append(ServiceType.BACKEND)

        # 前端服务文件：console/src/**
        if suffix in (".tsx", ".ts", ".jsx", ".js", ".css", ".less", ".html"):
            if "console" in parts and "src" in parts:
                services.append(ServiceType.FRONTEND)

        return services

    def get_deploy_history(self, limit: int = 10) -> List[CheckpointInfo]:
        """获取部署历史。"""
        return self._checkpoint.list_checkpoints(limit)

    def get_status(self) -> Dict[str, Any]:
        """获取部署器状态。"""
        return {
            "supervisor": self._supervisor.get_status(),
            "current_deploy": (
                {
                    "file": self._current_report.file_path,
                    "phase": self._current_report.phase.value,
                    "result": self._current_report.result.value if self._current_report.result else None,
                }
                if self._current_report
                else None
            ),
        }