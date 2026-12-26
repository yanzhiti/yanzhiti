#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Mano-P GUI Automation Tool for YANZHITI
架构：LLM <-> Tool <-> mano-cua CLI

功能：纯视觉驱动的 GUI 自动化
- 截图当前屏幕
- 模型分析画面（本地/云端推理）
- 生成下一步操作指令
- 执行操作（点击、输入、滚动等）

安装 mano-cua:
  brew tap HanningWang/tap
  brew install mano-cua
"""

import asyncio
import logging
import os
import subprocess
from typing import Any

from yanzhiticore.message import TextBlock
from yanzhiticore.tool import ToolChunk
from yanzhiticore.message import ToolResultState

from ...runtime.tool_registry import tool_descriptor

logger = logging.getLogger(__name__)

MANO_CUA_COMMAND = "mano-cua"


async def run_mano_cua(args: list[str], timeout: int = 300) -> dict:
    """运行 mano-cua 命令并返回结果。

    Args:
        args: mano-cua 命令参数列表
        timeout: 超时时间（秒）

    Returns:
        dict: 包含 success、stdout、stderr、returncode 或 error 的结果字典
    """
    try:
        # Run subprocess in a thread to avoid blocking async execution
        result = await asyncio.to_thread(
            subprocess.run,
            [MANO_CUA_COMMAND] + args,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=os.path.expanduser("~"),
        )
        return {
            "success": result.returncode == 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "returncode": result.returncode,
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": f"Command timeout after {timeout} seconds",
        }
    except FileNotFoundError:
        return {
            "success": False,
            "error": (
                f"Command '{MANO_CUA_COMMAND}' not found. "
                f"Please install: brew tap HanningWang/tap && brew install mano-cua"
            ),
        }
    except Exception as e:
        logger.exception("Unexpected error running mano-cua")
        return {
            "success": False,
            "error": str(e),
        }


@tool_descriptor(
    name="mano_run_task",
    async_execution=True,
    description=(
        "执行 GUI 自动化任务。Mano-P 通过纯视觉理解屏幕内容，"
        "自主规划并执行多步骤 GUI 任务。支持：打开应用、搜索内容、"
        "填写表单、点击按钮等。注意：此任务会实际操作用户界面，请谨慎使用。"
    ),
)
async def mano_run_task(
    task: str,
    mode: str = "auto",
    timeout: int = 300,
) -> ToolChunk:
    """执行 GUI 自动化任务。

    Mano-P 通过纯视觉理解屏幕内容，自主规划并执行多步骤 GUI 任务。
    支持本地推理和云端推理两种模式。

    Args:
        task: 要执行的任务描述，如 '打开微信'、'在小红书搜索AI新闻'
        mode: 运行模式: auto(自动选择), local(本地推理), cloud(云端推理)
        timeout: 任务超时时间(秒)，默认300秒

    Returns:
        ToolChunk: 包含任务执行结果的工具响应
    """
    cmd_args = ["run"]
    if mode == "local":
        cmd_args.append("--local")
    elif mode == "cloud":
        cmd_args.append("--cloud")
    cmd_args.append(task)

    logger.info(f"Executing Mano-P task: {task} (mode={mode})")

    result = await run_mano_cua(cmd_args, timeout=timeout)

    if result["success"]:
        output = result["stdout"].strip() if result["stdout"] else "任务执行完成"
        return ToolChunk(
            is_last=True,
            state=ToolResultState.SUCCESS,
            content=[
                TextBlock(
                    type="text",
                    text=f"✅ 任务执行成功\n\n{output}",
                ),
            ],
        )
    else:
        error = result.get("error", result.get("stderr", "Unknown error"))
        return ToolChunk(
            is_last=True,
            state=ToolResultState.ERROR,
            content=[
                TextBlock(
                    type="text",
                    text=f"❌ 任务执行失败\n\n{error}",
                ),
            ],
        )


@tool_descriptor(
    name="mano_stop_task",
    async_execution=True,
    description="停止当前正在运行的 Mano-P 任务",
)
async def mano_stop_task() -> ToolChunk:
    """停止当前正在运行的 Mano-P 任务。

    Returns:
        ToolChunk: 包含停止操作结果的工具响应
    """
    result = await run_mano_cua(["stop"], timeout=10)

    if result["success"]:
        return ToolChunk(
            is_last=True,
            state=ToolResultState.SUCCESS,
            content=[
                TextBlock(
                    type="text",
                    text="✅ 已停止当前任务",
                ),
            ],
        )
    else:
        error = result.get("error", "Unknown error")
        return ToolChunk(
            is_last=True,
            state=ToolResultState.ERROR,
            content=[
                TextBlock(
                    type="text",
                    text=f"❌ 停止失败: {error}",
                ),
            ],
        )


@tool_descriptor(
    name="mano_status",
    async_execution=True,
    description="检查 Mano-P 服务状态和配置",
)
async def mano_status() -> ToolChunk:
    """检查 Mano-P 服务状态和配置。

    Returns:
        ToolChunk: 包含服务状态信息的工具响应
    """
    # Test mano-cua availability by checking if the command exists
    result = await run_mano_cua(["--help"], timeout=10)

    if result["success"]:
        status_text = (
            "✅ Mano-P 状态正常\n\n"
            "命令可用，支持以下操作:\n"
            "- run: 执行 GUI 自动化任务\n"
            "- stop: 停止当前任务\n"
            "- vision: 视觉处理\n\n"
            "模式说明:\n"
            "- auto: 自动选择(本地优先)\n"
            "- local: 本地推理(数据不出设备)\n"
            "- cloud: 云端推理(需要网络)"
        )
        return ToolChunk(
            is_last=True,
            state=ToolResultState.SUCCESS,
            content=[
                TextBlock(
                    type="text",
                    text=status_text,
                ),
            ],
        )
    else:
        error = result.get("error", "Unknown error")
        install_guide = (
            "⚠️ Mano-P 未安装或不可用\n\n"
            "安装方法:\n"
            "brew tap HanningWang/tap\n"
            "brew install mano-cua\n\n"
            f"错误: {error}"
        )
        return ToolChunk(
            is_last=True,
            state=ToolResultState.SUCCESS,
            content=[
                TextBlock(
                    type="text",
                    text=install_guide,
                ),
            ],
        )


__all__ = [
    "run_mano_cua",
    "mano_run_task",
    "mano_stop_task",
    "mano_status",
]