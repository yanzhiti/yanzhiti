# -*- coding: utf-8 -*-
"""CustomerAgent — 客户级专属 Agent 生命周期（AI-Native 组织原则 #1 落地骨架）。

设计目标（对应框架"Kavak 模式：单客户专属 Agent，具备长期记忆与全生命周期能力"）：
  * 以 customer_id（= 既有 user_id）为终身身份键，跨会话保留客户画像与记忆。
  * 聚合现有模块，不重写轮子：
      - SafeJSONSession   -> 会话级窗口（app/chats/session.py，按 user_id+session_id 落盘）
      - BaseMemoryManager -> 跨会话共享记忆池（agents/memory/，MindMemOS 式 user_id 关联）
      - GeneRuntime       -> 客户专属数字基因（gene/runtime.py，继承平台 gene + 本地演化 delta）
  * 实例化/进程调度等重活委托 XINGZIERAI instance_manager（本仓库仅持 registry 引用）。

本文件为骨架：标注 TODO 处为接各后端具体实现的接入点，可直接运行（无外部依赖即可实例化）。

进程隔离后端设计：
  * ``InstanceBackend`` 抽象基类定义 provision/deprovision/is_running 三件事。
  * 默认提供 ``XingzieraiInstanceAdapter``，lazy import ``XINGZIERAI.instance_manager``
    （按客户 ID 映射为合法命名实例，独立 workspace/端口/PID），缺包时降级为
    ``NoopInstanceBackend``（仅逻辑生命周期，无进程隔离），绝不因跨仓缺失而崩溃。
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from abc import ABC, abstractmethod
from pathlib import Path
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


class CustomerLifecycle(str, Enum):
    """客户-Agent 的生命周期状态。"""
    CREATED = "created"
    ACTIVE = "active"      # 当前有活跃会话窗口
    DORMANT = "dormant"    # 无活跃会话，但客户画像/记忆持久保留（可随时唤醒）
    ARCHIVED = "archived"  # 客户流失/注销，状态冻结


@dataclass
class CustomerAgentConfig:
    """CustomerAgent 的构造配置（纯数据，无 IO）。"""
    customer_id: str
    working_dir: str
    agent_id: str = "customer-agent"
    # 进程隔离后端：注入 InstanceBackend 实现（默认 NoopInstanceBackend）。
    # 生产环境应注入 XingzieraiInstanceAdapter 以启用命名实例隔离。
    instance_backend: Any | None = None
    # 客户基因：继承平台 gene 后可本地演化；为 None 时懒加载
    gene_runtime: Any | None = None
    # 记忆后端构造器：注入 BaseMemoryManager 子类工厂，避免硬依赖具体实现
    memory_factory: Any | None = None


# ---------------------------------------------------------------------- #
# 进程隔离后端（缺口 A 的实例化层）
# ---------------------------------------------------------------------- #
class InstanceBackend(ABC):
    """客户 Agent 进程隔离后端抽象。

    每个活跃客户 Agent 可映射为一个独立运行单元（命名实例 / 容器 / 进程），
    提供独立的 workspace、端口与生命周期。dormant 时停进程但保留状态。
    """

    @abstractmethod
    def provision(self, customer_id: str) -> str:
        """为客户分配/启动运行单元，返回实例标识（如实例名）。"""
        ...

    @abstractmethod
    def deprovision(self, customer_id: str) -> None:
        """停掉运行单元（保留持久状态，可重新 provision）。"""
        ...

    @abstractmethod
    def is_running(self, customer_id: str) -> bool:
        """查询运行单元是否在线。"""
        ...


class NoopInstanceBackend(InstanceBackend):
    """默认后端：仅逻辑生命周期，无进程隔离（跨仓缺失时降级用）。"""

    def provision(self, customer_id: str) -> str:
        return f"noop:{customer_id}"

    def deprovision(self, customer_id: str) -> None:
        return None

    def is_running(self, customer_id: str) -> bool:
        return False


class XingzieraiInstanceAdapter(InstanceBackend):
    """把客户 Agent 映射到 XINGZIERAI.instance_manager 的命名实例。

    适配逻辑：
      * 客户 ID -> 合法实例名（``cust-<hash8>``，满足 ``^[a-zA-Z0-9_-]+$`` 且非保留名）。
      * provision：调 ``update_instances_yaml`` 登记实例（独立 workspace/端口自动分配）。
      * deprovision：调 ``stop_instance_process`` 停进程（状态由 CustomerAgent 自行落盘）。
      * is_running：调 ``check_instance_running``。
    lazy import，缺失 XINGZIERAI 包时构造抛 ImportError 由调用方降级为 Noop。
    """

    def __init__(self, instances_root: str | None = None) -> None:
        self._im = None
        try:
            from XINGZIERAI.instance_manager import (
                check_instance_running,
                stop_instance_process,
                update_instances_yaml,
            )
            self._im = {
                "check_instance_running": check_instance_running,
                "stop_instance_process": stop_instance_process,
                "update_instances_yaml": update_instances_yaml,
            }
            self._instances_root = instances_root
        except Exception as exc:  # 降级：跨仓未安装
            logger.warning("[CustomerAgent] XINGZIERAI instance_manager 不可用，降级 Noop: %s", exc)
            raise

    @staticmethod
    def _instance_name(customer_id: str) -> str:
        h = abs(hash(customer_id)) % 10 ** 8
        return f"cust-{h:08d}"

    def provision(self, customer_id: str) -> str:
        name = self._instance_name(customer_id)
        if self._im is None:
            return name
        try:
            # 登记命名实例（端口/workspace 由 instance_manager 自动分配）。
            self._im["update_instances_yaml"](name, workspace=self._instances_root)
        except Exception as exc:  # 静默降级，不阻断客户 Agent 逻辑生命周期
            logger.warning("[CustomerAgent] provision %s 失败(忽略): %s", name, exc)
        return name

    def deprovision(self, customer_id: str) -> None:
        name = self._instance_name(customer_id)
        if self._im is None:
            return None
        try:
            self._im["stop_instance_process"](name)
        except Exception as exc:
            logger.warning("[CustomerAgent] deprovision %s 失败(忽略): %s", name, exc)
        return None

    def is_running(self, customer_id: str) -> bool:
        name = self._instance_name(customer_id)
        if self._im is None:
            return False
        try:
            return bool(self._im["check_instance_running"](name))
        except Exception:
            return False


class CustomerAgent:
    """单客户专属 Agent：聚合会话窗口、长期记忆、客户基因。

    用法示例：
        # 默认无隔离后端（仅逻辑生命周期）
        cfg = CustomerAgentConfig(customer_id="kavak_123", working_dir="/data/agents")
        ca = CustomerAgent(cfg)
        await ca.start()
        sid = await ca.bind_session()          # 开新对话窗口
        await ca.recall("上次推荐的车型")        # 跨会话记忆检索
        ca.fire_law("push_loan", ok=True)      # 触发客户基因业务定律
        await ca.to_dormant()                   # 关会话但保留客户状态（停运行单元）

        # 生产环境：注入 XINGZIERAI 命名实例隔离后端
        # cfg = CustomerAgentConfig(
        #     customer_id="kavak_123", working_dir="/data/agents",
        #     instance_backend=XingzieraiInstanceAdapter(instances_root="/data/xz_instances"),
        # )
    """

    def __init__(self, config: CustomerAgentConfig) -> None:
        self.config = config
        self.customer_id = config.customer_id
        self.state = CustomerLifecycle.CREATED
        # 进程隔离后端：默认 Noop；生产注入 XingzieraiInstanceAdapter
        self._backend: InstanceBackend = config.instance_backend or NoopInstanceBackend()
        # session_id -> SafeJSONSession；多窗口并存，会话级生命周期
        self._sessions: dict[str, Any] = {}
        self._memory: Any | None = None
        self._gene: Any | None = config.gene_runtime
        self._last_active_ts: float = time.time()
        self._lock = asyncio.Lock()
        self._notifications_path: Path = Path(self.config.working_dir) / "notifications.jsonl"

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #
    async def start(self) -> None:
        """初始化记忆与基因（懒加载）。"""
        if self.config.memory_factory is not None:
            # TODO(接入点): 用 BaseMemoryManager 子类工厂构造 user_id 共享池
            # self._memory = self.config.memory_factory(
            #     working_dir=self.config.working_dir,
            #     agent_id=self.config.agent_id,
            #     user_id=self.customer_id,
            # )
            # await self._memory.start()
            pass
        if self._gene is None:
            # TODO(接入点): 从 gene/load_gene.py 继承平台 gene 并注入 state_path
            # self._gene = init_runtime(enforce_constitution=True)
            pass
        # 实例化调度：为客户分配运行单元（命名实例/进程隔离）
        self._backend.provision(self.customer_id)
        async with self._lock:
            self.state = CustomerLifecycle.ACTIVE
        logger.info("[CustomerAgent] started customer_id=%s", self.customer_id)

    async def bind_session(self, session_id: str | None = None) -> str:
        """开一个新对话窗口（SafeJSONSession）。返回 session_id。"""
        # TODO(接入点): 调 SafeJSONSession(user_id=self.customer_id, session_id=...)
        sid = session_id or f"{self.customer_id}--{int(time.time()*1000)}"
        async with self._lock:
            self._sessions[sid] = None  # 占位，接入点替换为真实 session 对象
            self.state = CustomerLifecycle.ACTIVE
            self._last_active_ts = time.time()
        logger.info("[CustomerAgent] bound session=%s customer_id=%s", sid, self.customer_id)
        return sid

    async def to_dormant(self) -> None:
        """关闭所有会话窗口但保留客户画像与记忆（Kavak '3 个月后主动推贷款' 依赖此）。"""
        async with self._lock:
            for sid in list(self._sessions):
                # TODO(接入点): await self._sessions[sid].close()
                self._sessions.pop(sid, None)
            self.state = CustomerLifecycle.DORMANT
        # 停掉运行单元（保留持久状态，可重新 provision 唤醒）
        self._backend.deprovision(self.customer_id)
        await self._snapshot()
        logger.info("[CustomerAgent] dormant customer_id=%s (memory retained)", self.customer_id)

    async def archive(self) -> None:
        """冻结客户状态（流失/注销）。停运行单元并落盘冻结状态。"""
        async with self._lock:
            self.state = CustomerLifecycle.ARCHIVED
        self._backend.deprovision(self.customer_id)
        await self._snapshot()
        logger.info("[CustomerAgent] archived customer_id=%s", self.customer_id)

    # ------------------------------------------------------------------ #
    # 能力
    # ------------------------------------------------------------------ #
    async def recall(self, query: str, top_k: int = 5) -> list[dict]:
        """跨会话记忆检索（主动服务能力的基础，原则 #1）。

        委托 ``BaseMemoryManager.search_combined``（MindMemOS 式跨 agent 共享池，
        按 user_id 关联），返回与 query 相关的记忆片段。无记忆后端时返回空列表。
        """
        if self._memory is None:
            return []
        try:
            if hasattr(self._memory, "search_combined"):
                return await self._memory.search_combined(query, top_k=top_k)
            # 兼容旧接口
            if hasattr(self._memory, "memory_search"):
                return await self._memory.memory_search(query, top_k=top_k)
        except Exception as exc:  # 静默降级：检索失败不拖垮对话
            logger.warning("[CustomerAgent] recall 失败(忽略): %s", exc)
        return []

    def fire_law(self, tool: str, ok: bool) -> None:
        """触发客户专属数字基因的业务定律（原则 #1 + 基因工程）。

        双路触发（均静默，绝不拖垮宿主）：
          * 本客户 GeneRuntime（若有）：``GeneRuntime.fire`` 累加 uses/success。
          * 平台级静态聚合：``gene.bridge_xingzierai.fire_gene_law``（全局基因回流）。
        """
        event = "on_success" if ok else "on_error"
        if self._gene is not None:
            try:
                self._gene.fire(event, tool, ok)
            except Exception as exc:  # 静默
                logger.debug("[CustomerAgent] gene.fire 失败(忽略): %s", exc)
        # 平台级静态聚合（无 runtime 时也能累积全局经验）
        try:
            from ..gene.bridge_xingzierai import fire_gene_law
            fire_gene_law(event, tool, ok)
        except Exception:
            pass
        logger.debug(
            "[CustomerAgent] fire_law tool=%s ok=%s customer_id=%s",
            tool, ok, self.customer_id,
        )

    def notify(self, tool: str, ok: bool) -> None:
        """结果反馈统一入口（原则 #4 结果考核）。

        由 ``chats/api.notify_tool_outcome`` 在每次工具执行后调用：
          * 触发客户基因业务定律 ``fire_law``（基因工程回流）。
          * 追加一条结构化通知到 ``notifications.jsonl``（可观测 + 拉马克回流）。
        全程静默，绝不拖垮宿主对话。
        """
        # 1) 基因定律触发
        try:
            self.fire_law(tool, ok)
        except Exception as exc:  # 静默
            logger.debug("[CustomerAgent] fire_law 失败(忽略): %s", exc)

        # 2) 结构化通知落盘（原则 #4 可观测 + 回流源）
        # notify 在异步推理循环中由 on_acting 调用，禁止 asyncio.run（会报
        # "event loop already running"），直接同步追加即可（单次写盘开销极小）。
        try:
            import json
            import time

            path = self._notifications_path
            payload = {
                "ts": time.time(),
                "tool": tool,
                "ok": bool(ok),
                "customer_id": self.customer_id,
            }
            content = json.dumps(payload, ensure_ascii=False)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(content + "\n")
        except Exception as exc:  # pragma: no cover - 静默降级
            logger.debug("[CustomerAgent] notify 落盘失败(忽略): %s", exc)

    # ------------------------------------------------------------------ #
    # 持久化
    # ------------------------------------------------------------------ #
    async def _snapshot(self) -> None:
        """持久化客户级状态（dormant/archived 不丢客户画像）。"""
        # TODO(接入点): 写 customer_agent_state.json（lifecycle + last_active_ts + gene delta）
        pass

    async def close(self) -> None:
        """释放资源。"""
        if self._memory is not None:
            # TODO(接入点): await self._memory.close()
            pass
        if self._gene is not None:
            # TODO(接入点): self._gene.optimize(); self._gene.save()
            pass
        logger.info("[CustomerAgent] closed customer_id=%s", self.customer_id)
