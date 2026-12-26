"""LangSmith 集成 - 将 EvoAgent 的 Trace 数据发送到 LangSmith 平台

LangSmith 是 LangChain 官方的 LLM 可观测性平台，提供：
- RunTree 链条追踪
- 评估数据集
- Prompt Hub
- 成本监控

参考: https://docs.smith.langchain.com
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


@dataclass
class LangSmithConfig:
    """LangSmith 配置

    属性:
        api_key: LangSmith API 密钥
        project: 项目名称
        endpoint: LangSmith API 端点
        enabled: 是否启用集成
    """
    api_key: str = ""
    project: str = "evoagent"
    endpoint: str = "https://api.smith.langchain.com"
    enabled: bool = False


class LangSmithIntegration:
    """LangSmith 集成 - 将 EvoAgent Trace 数据同步到 LangSmith

    核心功能:
        - 创建 LangSmith Run（对应 EvoAgent Trace）
        - 创建子 Run（对应 EvoAgent Span）
        - 更新 Run 结果和错误
        - 优雅处理 langsmith 包未安装的情况

    用法示例:
        integration = LangSmithIntegration()

        # 创建顶层 run
        run_id = integration.create_run(
            run_id="evo_run_001",
            name="Agent执行",
            run_type="chain",
            inputs={"query": "你好"},
        )

        # 创建子 run（LLM 调用）
        child_id = integration.create_child_run(
            parent_id="evo_run_001",
            run_id="evo_run_002",
            name="LLM调用",
            run_type="llm",
            inputs={"prompt": "你好"},
        )

        # 更新子 run 结果
        integration.update_run(
            run_id="evo_run_002",
            outputs={"response": "你好！"},
        )

        # 更新顶层 run 结果
        integration.update_run(
            run_id="evo_run_001",
            outputs={"answer": "你好！"},
        )

        # 刷新并关闭
        integration.flush()
        integration.shutdown()
    """

    def __init__(self, config: Optional[LangSmithConfig] = None):
        """初始化 LangSmith 集成

        参数:
            config: LangSmith 配置，为 None 时从环境变量读取
        """
        self.config = config or LangSmithConfig(
            api_key=os.environ.get("LANGCHAIN_API_KEY", ""),
            project=os.environ.get("LANGCHAIN_PROJECT", "evoagent"),
            enabled=bool(os.environ.get("LANGCHAIN_API_KEY")),
        )
        self._client = None
        # run_id 映射（evoagent_run_id -> langsmith_run_id）
        self._run_map: Dict[str, str] = {}

    def _get_client(self):
        """获取 LangSmith 客户端（懒加载）

        返回:
            LangSmith Client 实例，未安装或未启用时返回 None
        """
        if self._client is None and self.config.enabled:
            try:
                from langsmith import Client
                self._client = Client(
                    api_key=self.config.api_key,
                    api_url=self.config.endpoint,
                )
            except ImportError:
                logger.warning("langsmith 包未安装，LangSmith 集成已禁用。请运行: pip install langsmith")
                self.config.enabled = False
        return self._client

    def create_run(
        self,
        run_id: str,
        name: str,
        run_type: str = "chain",
        inputs: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """创建 LangSmith Run

        参数:
            run_id: EvoAgent run ID（同时用作 LangSmith run ID）
            name: run 名称
            run_type: run 类型（chain, llm, tool, retriever 等）
            inputs: 输入数据

        返回:
            LangSmith run ID，未启用时返回 None
        """
        client = self._get_client()
        if not client:
            return None

        try:
            client.create_run(
                id=run_id,
                name=name,
                run_type=run_type,
                inputs=inputs or {},
                project_name=self.config.project,
            )
            self._run_map[run_id] = run_id
            return run_id
        except Exception as e:
            logger.error(f"LangSmith 创建 run 失败: {e}")
            return None

    def update_run(
        self,
        run_id: str,
        outputs: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None,
    ) -> None:
        """更新 LangSmith Run

        参数:
            run_id: EvoAgent run ID
            outputs: 输出数据
            error: 错误信息
        """
        client = self._get_client()
        if not client:
            return

        try:
            update_kwargs = {"id": run_id}
            if outputs is not None:
                update_kwargs["outputs"] = outputs
            if error is not None:
                update_kwargs["error"] = error
            client.update_run(**update_kwargs)
        except Exception as e:
            logger.error(f"LangSmith 更新 run 失败: {e}")

    def create_child_run(
        self,
        parent_id: str,
        run_id: str,
        name: str,
        run_type: str = "llm",
        inputs: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """创建子 Run

        参数:
            parent_id: 父 run ID
            run_id: 子 run ID
            name: run 名称
            run_type: run 类型
            inputs: 输入数据

        返回:
            LangSmith run ID，未启用时返回 None
        """
        client = self._get_client()
        if not client:
            return None

        try:
            client.create_run(
                id=run_id,
                name=name,
                run_type=run_type,
                inputs=inputs or {},
                parent_run_id=parent_id,
                project_name=self.config.project,
            )
            self._run_map[run_id] = run_id
            return run_id
        except Exception as e:
            logger.error(f"LangSmith 创建子 run 失败: {e}")
            return None

    def flush(self) -> None:
        """刷新缓冲区（LangSmith Client 自动管理，此方法为接口一致性保留）"""
        pass

    def shutdown(self) -> None:
        """关闭连接，释放资源"""
        self._client = None
        self._run_map.clear()
