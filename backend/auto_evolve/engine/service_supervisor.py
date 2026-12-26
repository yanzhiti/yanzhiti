# -*- coding: utf-8 -*-
"""服务监控与自动重启（ServiceSupervisor）— Erlang OTP风格。

参考 XINGZIERAI44 的 ServiceSupervisor，为 YANZHITI 源码自进化提供：
1. 后端/前端健康检查
2. 自动重启（指数退避）
3. 服务状态监控
4. 全部复活（resurrect_all）

设计原则：
- OTP风格：监控→检测→重启→确认
- 指数退避：重启间隔 2^n 秒，最大60秒
- 窗口限制：5次/300秒窗口，超出则停止重启
- 非阻塞：健康检查使用HTTP请求，超时不阻塞
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import subprocess
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("yzt.engine.service_supervisor")


class ServiceStatus(str, Enum):
    """服务状态。"""
    RUNNING = "running"       # 正常运行
    STOPPED = "stopped"       # 已停止
    STARTING = "starting"     # 正在启动
    DEGRADED = "degraded"     # 降级运行
    FAILED = "failed"         # 启动失败
    RESTARTING = "restarting" # 正在重启


class ServiceType(str, Enum):
    """服务类型。"""
    BACKEND = "backend"   # Python后端
    FRONTEND = "frontend" # Node.js前端


@dataclass
class ServiceInfo:
    """服务信息。"""
    name: str
    service_type: ServiceType
    status: ServiceStatus = ServiceStatus.STOPPED
    pid: Optional[int] = None
    port: int = 0
    health_url: str = ""
    restart_count: int = 0
    last_restart: float = 0.0
    last_health_check: float = 0.0
    process: Optional[subprocess.Popen] = None


@dataclass
class RestartWindow:
    """重启窗口 — 限制重启频率。"""
    max_restarts: int = 5       # 窗口内最大重启次数
    window_seconds: float = 300.0  # 窗口时间（秒）
    restart_times: List[float] = field(default_factory=list)

    @property
    def can_restart(self) -> bool:
        """是否允许重启。"""
        now = time.monotonic()
        # 清理过期记录
        self.restart_times = [
            t for t in self.restart_times
            if now - t < self.window_seconds
        ]
        return len(self.restart_times) < self.max_restarts

    def record_restart(self) -> None:
        """记录一次重启。"""
        self.restart_times.append(time.monotonic())


class ServiceSupervisor:
    """服务监控与自动重启管理器。

    使用方法：
        sup = ServiceSupervisor(project_root="/path/to/project")

        # 启动后端
        sup.start_backend()

        # 健康检查
        ok = sup.check_health(ServiceType.BACKEND)

        # 自动重启
        sup.ensure_running(ServiceType.BACKEND)

        # 全部复活
        sup.resurrect_all()
    """

    # 默认端口（与 src/yanzhiti/cli/app_cmd.py --port default 对齐）
    BACKEND_PORT = 8665
    FRONTEND_PORT = 8655

    # 健康检查端点
    BACKEND_HEALTH_URL = "http://localhost:8665/api/version"
    FRONTEND_HEALTH_URL = "http://localhost:8655"

    # 重启参数
    MAX_BACKOFF_SECONDS = 60.0  # 最大退避时间
    BASE_BACKOFF_SECONDS = 2.0  # 基础退避时间
    HEALTH_CHECK_TIMEOUT = 5.0  # 健康检查超时

    def __init__(self, project_root: str) -> None:
        self.project_root = Path(project_root)
        self._services: Dict[ServiceType, ServiceInfo] = {}
        self._restart_windows: Dict[ServiceType, RestartWindow] = {}

        # 初始化后端信息
        self._services[ServiceType.BACKEND] = ServiceInfo(
            name="yanzhiti-backend",
            service_type=ServiceType.BACKEND,
            port=self.BACKEND_PORT,
            health_url=self.BACKEND_HEALTH_URL,
        )
        self._restart_windows[ServiceType.BACKEND] = RestartWindow()

        # 初始化前端信息
        self._services[ServiceType.FRONTEND] = ServiceInfo(
            name="yanzhiti-frontend",
            service_type=ServiceType.FRONTEND,
            port=self.FRONTEND_PORT,
            health_url=self.FRONTEND_HEALTH_URL,
        )
        self._restart_windows[ServiceType.FRONTEND] = RestartWindow()

    # ============================================================
    # 启动/停止
    # ============================================================

    def start_backend(self) -> bool:
        """启动后端服务。"""
        info = self._services[ServiceType.BACKEND]
        logger.info("[ServiceSupervisor] 启动后端: %s", info.name)

        try:
            # 查找后端启动脚本
            backend_dir = self.project_root / "src" / "yanzhiti"
            if not backend_dir.exists():
                backend_dir = self.project_root

            # 尝试多种启动方式
            start_cmd = self._find_backend_start_cmd()
            if not start_cmd:
                logger.error("[ServiceSupervisor] 未找到后端启动命令")
                info.status = ServiceStatus.FAILED
                return False

            # 2026-12-18 修复（人工，真实工程债 RT-00x 门9 结构性阻断的根因）：
            # ① 裸 `python` 在守护进程 PATH 下解析到缺第三方依赖的托管解释器
            #    （实测 ModuleNotFoundError: httpx），改用当前解释器 sys.executable；
            # ② cwd 原来落在包目录 src/yanzhiti 内，而 `python -m yanzhiti.app`
            #    需要包的**父目录**（src/）在 cwd 或 PYTHONPATH 里 —— cwd 层级
            #    错一层导致 ModuleNotFoundError: No module named 'yanzhiti'。
            #    统一改为 cwd=包父目录 + PYTHONPATH 兜底。
            _pkg_parent = (
                backend_dir.parent if backend_dir.name == "yanzhiti" else backend_dir
            )
            _env = os.environ.copy()
            _env["PYTHONPATH"] = str(_pkg_parent) + os.pathsep + _env.get(
                "PYTHONPATH", ""
            )
            process = subprocess.Popen(
                start_cmd,
                cwd=str(_pkg_parent),
                env=_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=True,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            )
            info.process = process
            info.pid = process.pid
            info.status = ServiceStatus.STARTING
            info.last_restart = time.monotonic()

            logger.info("[ServiceSupervisor] 后端启动中 PID=%d", process.pid)
            return True
        except Exception as e:
            logger.error("[ServiceSupervisor] 后端启动失败: %s", e)
            info.status = ServiceStatus.FAILED
            return False

    def start_frontend(self) -> bool:
        """启动前端服务。"""
        info = self._services[ServiceType.FRONTEND]
        logger.info("[ServiceSupervisor] 启动前端: %s", info.name)

        try:
            console_dir = self.project_root / "console"
            if not console_dir.exists():
                logger.error("[ServiceSupervisor] console目录不存在")
                info.status = ServiceStatus.FAILED
                return False

            process = subprocess.Popen(
                "npm run dev",
                cwd=str(console_dir),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=True,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            )
            info.process = process
            info.pid = process.pid
            info.status = ServiceStatus.STARTING
            info.last_restart = time.monotonic()

            logger.info("[ServiceSupervisor] 前端启动中 PID=%d", process.pid)
            return True
        except Exception as e:
            logger.error("[ServiceSupervisor] 前端启动失败: %s", e)
            info.status = ServiceStatus.FAILED
            return False

    def stop_service(self, service_type: ServiceType) -> bool:
        """停止服务。"""
        info = self._services.get(service_type)
        if not info:
            return False

        if info.process and info.process.poll() is None:
            try:
                if os.name == "nt":
                    # Windows: 使用 taskkill 杀进程树（包括子进程）
                    subprocess.call(
                        ["taskkill", "/F", "/T", "/PID", str(info.process.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    try:
                        info.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                else:
                    info.process.terminate()
                    try:
                        info.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        info.process.kill()
                        info.process.wait(timeout=3)
            except Exception as e:
                logger.warning("[ServiceSupervisor] 停止%s异常: %s", info.name, e)

        info.status = ServiceStatus.STOPPED
        info.process = None
        info.pid = None
        logger.info("[ServiceSupervisor] %s已停止", info.name)
        return True

    # ============================================================
    # 健康检查
    # ============================================================

    def check_health(self, service_type: ServiceType) -> bool:
        """检查服务健康状态。"""
        import urllib.request
        import urllib.error

        info = self._services.get(service_type)
        if not info:
            return False

        try:
            req = urllib.request.Request(info.health_url)
            resp = urllib.request.urlopen(req, timeout=self.HEALTH_CHECK_TIMEOUT)
            is_healthy = resp.status == 200

            if is_healthy:
                info.status = ServiceStatus.RUNNING
                info.last_health_check = time.monotonic()
            return is_healthy
        except Exception:
            # 检查进程是否还在运行
            if info.process and info.process.poll() is None:
                info.status = ServiceStatus.STARTING
            else:
                info.status = ServiceStatus.FAILED
            return False

    def check_all_health(self) -> Dict[str, bool]:
        """检查所有服务健康状态。"""
        results = {}
        for st in ServiceType:
            results[st.value] = self.check_health(st)
        return results

    # ============================================================
    # 自动重启
    # ============================================================

    def ensure_running(self, service_type: ServiceType) -> bool:
        """确保服务正在运行，否则自动重启。

        使用指数退避策略：
        - 第1次重启: 2秒后
        - 第2次重启: 4秒后
        - 第3次重启: 8秒后
        - ...
        - 最大: 60秒后

        窗口限制：5次/300秒
        """
        info = self._services.get(service_type)
        window = self._restart_windows.get(service_type)
        if not info or not window:
            return False

        # 健康检查
        if self.check_health(service_type):
            return True

        # 检查重启窗口
        if not window.can_restart:
            logger.warning(
                "[ServiceSupervisor] %s重启次数超限(%d次/%ds)",
                info.name, window.max_restarts, int(window.window_seconds),
            )
            info.status = ServiceStatus.FAILED
            return False

        # 计算退避时间
        backoff = min(
            self.BASE_BACKOFF_SECONDS ** (info.restart_count + 1),
            self.MAX_BACKOFF_SECONDS,
        )
        logger.info(
            "[ServiceSupervisor] %s将在%.1fs后重启(第%d次)",
            info.name, backoff, info.restart_count + 1,
        )
        time.sleep(backoff)

        # 停止旧进程
        self.stop_service(service_type)

        # 启动新进程
        if service_type == ServiceType.BACKEND:
            ok = self.start_backend()
        else:
            ok = self.start_frontend()

        if ok:
            info.restart_count += 1
            window.record_restart()
            # 等待启动
            time.sleep(3)
            return self.check_health(service_type)

        return False

    def resurrect_all(self) -> Dict[str, bool]:
        """复活所有失败的服务。"""
        results = {}
        for st in ServiceType:
            info = self._services.get(st)
            if info and info.status in (ServiceStatus.FAILED, ServiceStatus.STOPPED):
                results[st.value] = self.ensure_running(st)
            else:
                results[st.value] = self.check_health(st)
        return results

    def spawn_restart(self, service_type: ServiceType) -> bool:
        """安全重启服务（避免自毁）。

        当 BlueGreenDeployer 运行在后端进程中时，直接 stop+start
        会杀死当前进程导致部署流程中断。spawn_restart 采用策略：

        1. 后端：启动新进程后等待健康检查，新进程就绪后旧进程自动退出
        2. 前端：Vite HMR 会自动热重载，通常不需要重启

        Returns:
            True 如果新服务已启动（不一定健康）
        """
        info = self._services.get(service_type)
        if not info:
            return False

        if service_type == ServiceType.BACKEND:
            # 后端安全重启：先启动新实例，等健康后旧实例自然退出
            logger.info(
                "[ServiceSupervisor] spawn_restart: 启动新后端实例(旧PID=%d)",
                info.pid or 0,
            )
            ok = self.start_backend()
            if ok:
                logger.info(
                    "[ServiceSupervisor] 新后端已启动 PID=%d, 等待健康检查...",
                    info.pid or 0,
                )
                # 等待新实例健康（但不杀死旧实例）
                for _ in range(12):  # 最多等60秒
                    time.sleep(5)
                    if self.check_health(service_type):
                        logger.info("[ServiceSupervisor] 新后端实例健康，部署完成")
                        return True
                logger.warning("[ServiceSupervisor] 新后端健康检查超时，但进程已启动")
                return True
            return False

        elif service_type == ServiceType.FRONTEND:
            # 前端：Vite HMR 会自动热重载，无需重启
            logger.info(
                "[ServiceSupervisor] 前端文件变更，Vite HMR 将自动热重载，无需重启"
            )
            return True

        return False

    # ============================================================
    # 状态查询
    # ============================================================

    def get_status(self) -> Dict[str, Any]:
        """获取所有服务状态。"""
        status = {}
        for st, info in self._services.items():
            status[st.value] = {
                "name": info.name,
                "status": info.status.value,
                "pid": info.pid,
                "port": info.port,
                "restart_count": info.restart_count,
                "last_restart": info.last_restart,
            }
        return status

    # ============================================================
    # 辅助方法
    # ============================================================

    def _find_backend_start_cmd(self) -> Optional[str]:
        """查找后端启动命令。"""
        # 2026-12-18 修复：统一使用当前解释器（sys.executable）。
        # ① 裸 `python` 在守护进程 PATH 下会解析到缺第三方依赖的托管解释器
        #    （实测 ModuleNotFoundError: httpx）；
        # ② `yanzhiti` CLI 入口脚本自身可能绑定到错误解释器，不再优先。
        #    改为始终走 `sys.executable -m yanzhiti.app`（配合 start_backend
        #    修复的 cwd=包父目录 + PYTHONPATH 兜底）。
        try:
            import importlib.util
            spec = importlib.util.find_spec("yanzhiti")
            if spec and spec.origin:
                # 入口是包级 `python -m yanzhiti`（__main__.py → cli.main:cli）；
                # `yanzhiti.app` 是无 __main__ 的子包，不可直接 -m 执行（实测）。
                return f'"{sys.executable}" -m yanzhiti app --port {self.BACKEND_PORT}'
        except Exception:
            pass

        # Windows: 使用 python -m 方式
        main_py = self.project_root / "src" / "yanzhiti" / "main.py"
        if main_py.exists():
            return f'"{sys.executable}" -m yanzhiti app --port {self.BACKEND_PORT}'

        # Makefile（需要 make 可用）
        if (self.project_root / "Makefile").exists():
            # 检查 Makefile 是否有 run-backend 目标
            try:
                with open(self.project_root / "Makefile", encoding="utf-8") as f:
                    if "run-backend" in f.read():
                        return "make run-backend"
            except Exception:
                pass

        # 启动脚本（优先 .ps1/.bat on Windows）
        is_windows = os.name == "nt"
        if is_windows:
            for script in ["scripts/dev.ps1", "scripts/start_dev.ps1", "start_dev.bat"]:
                if (self.project_root / script).exists():
                    return f"powershell -File {self.project_root / script}"
        for script in ["scripts/start_dev.sh", "start_dev.sh"]:
            if (self.project_root / script).exists():
                return f"bash {script}"

        return None

    def __del__(self) -> None:
        """清理：停止所有服务。"""
        for st in ServiceType:
            self.stop_service(st)