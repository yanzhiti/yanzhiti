"""测试用例: wechat_mcp_backend_v2.py - 验证失败时不允许落入下一步

.. warning::

   **本文件当前被整体跳过（模块级 skip），被测目标已不存在。**

   历史：本文件写于 2026-08-22，验证 ``WeChatMCPAutomation`` 的
   「桌面 UI 自动化 17 步流程」中失败不得落入下一步的行为。

   现状：``src/yanzhiti/wechat_mcp_backend_v2.py`` 已于 2026-09-11
   被**整体重写**为无关实现（89 行的「归档质量评分」模块：
   ``ArchiveEntry`` / ``ArchiveState`` / ``ArchiveAnalyzer``），
   全文再无 ``WeChatMCPAutomation`` / ``WindowsMCPClient``，
   全仓也搜不到这两个符号的任何实现。

   因此这不是「函数被误删、调用方待迁移」，而是**文件名被另一实现
   复用**、测试停留在旧契约上。补函数是错的（会把归档模块污染成
   自动化模块）；直接删除会静默丢失「曾经要求过 no-fallthrough
   语义」这条信息。故保留文件 + 模块级 skip，并在此记录原因。

   处置建议：若该 17 步自动化仍是产品需求，应在新模块名下重建实现
   与测试；否则可安全删除本文件。

   —— 同类缺陷的守卫见 tests/unit/test_import_contracts.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# 将项目 src/yanzhiti 加入路径
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src", "yanzhiti"))

# mock掉wechat_vision_agent的依赖
if "wechat_vision_agent" not in sys.modules:
    mock_wv = MagicMock()
    mock_wv.parse_intent = MagicMock(return_value={"contact": "", "message": ""})
    sys.modules["wechat_vision_agent"] = mock_wv

# 模块级 import 发生在收集阶段，pytestmark 来不及生效 —— 必须在
# import 前显式 skip(allow_module_level=True)，否则整个目录连坐失败。
try:
    from wechat_mcp_backend_v2 import WeChatMCPAutomation, WindowsMCPClient
except ImportError as _exc:  # pragma: no cover - 见 docstring
    pytest.skip(
        f"被测实现已不存在（{_exc}）——详见文件 docstring。",
        allow_module_level=True,
    )



# ---------------------------------------------------------------------------
# Fixtures & Helpers
# ---------------------------------------------------------------------------

MCP_TOOLS = {
    "App", "PowerShell", "FileSystem", "Snapshot", "Screenshot",
    "Click", "Type", "Scroll", "Move", "Shortcut",
    "Wait", "WaitFor", "Scrape", "MultiSelect", "MultiEdit",
    "Clipboard", "Process", "Notification", "Registry",
}


def _make_text_result(text: str):
    """构造包含文本内容的 mock 结果"""
    content = MagicMock()
    content.text = text
    content.data = None
    result = MagicMock()
    result.content = [content]
    return result


# Snapshot 样本数据
SNAPSHOT_WECHAT_NORMAL = """
    Focused Window:
    Name      Depth  Status      Width    Height    Handle
------  -------  --------  -------  --------  --------
微信           21  Normal        896       648    393956

    UI Tree:
    ├── (190,141) 列表项目 "微信"  [action: click]
"""

SNAPSHOT_WECHAT_SEARCH_OPEN = """
    Focused Window:
    Name      Depth  Status      Width    Height    Handle
------  -------  --------  -------  --------  --------
微信           21  Normal        896       648    393956

    UI Tree:
    ├── (100,50) 编辑框 "搜索"  [action: click]
    └── (190,141) 列表项目 "微信"  [action: click]
"""

SNAPSHOT_WECHAT_SEARCH_RESULT = """
    Focused Window:
    Name      Depth  Status      Width    Height    Handle
------  -------  --------  -------  --------  --------
微信           21  Normal        896       648    393956

    UI Tree:
    ├── (100,50) 编辑框 "搜索"  [action: click]
    ├── (200,120) 列表项目 "文件传输助手"  [action: click]
    ├── (200,180) 列表项目 "联系人"  [action: click]
    └── (200,240) 列表项目 "聊天记录"  [action: click]
"""

SNAPSHOT_WECHAT_STILL_SEARCHING = """
    Focused Window:
    Name      Depth  Status      Width    Height    Handle
------  -------  --------  -------  --------  --------
微信           21  Normal        896       648    393956

    UI Tree:
    ├── (100,50) 编辑框 "搜索"  [action: click]
    ├── (200,180) 列表项目 "搜一搜"  [action: click]
    └── (200,240) 列表项目 "搜索更多内容"  [action: click]
"""

SNAPSHOT_WECHAT_CHAT = """
    Focused Window:
    Name      Depth  Status      Width    Height    Handle
------  -------  --------  -------  --------  --------
微信           21  Normal        896       648    393956

    UI Tree:
    ├── (100,50) 按钮 "文件传输助手"  [action: click]
    ├── (500,500) 按钮 "发送"  [action: click]
    ├── (450,500) 按钮 "表情"  [action: click]
    └── (400,500) 按钮 "文件"  [action: click]
"""

SNAPSHOT_WECHAT_NO_RESULT = """
    Focused Window:
    Name      Depth  Status      Width    Height    Handle
------  -------  --------  -------  --------  --------
微信           21  Normal        896       648    393956

    UI Tree:
    ├── (100,50) 编辑框 "搜索"  [action: click]
    └── (190,141) 列表项目 "微信"  [action: click]
"""

SNAPSHOT_OTHER_FOCUSED = """
    Focused Window:
    Name      Depth  Status      Width    Height    Handle
------  -------  --------  -------  --------  --------
其他窗口        10  Normal        800       600    123456

    UI Tree:
    └── (100,100) 按钮 "确定"  [action: click]
"""


def _ps1_ok_response():
    """show_wechat.ps1 的正常输出"""
    return _make_text_result("FOUND: 微信\n100,100,996,748")


@pytest.fixture
def mock_mcp_client():
    """创建 mock 的 WindowsMCPClient"""
    client = MagicMock(spec=WindowsMCPClient)
    client._connected = True
    client._tools = {name: MagicMock() for name in MCP_TOOLS}
    return client


# ---------------------------------------------------------------------------
# Bug 1 测试: Step 7 搜索结果未找到时，不应落入 Step 8
# ---------------------------------------------------------------------------

class TestStep7NoFallthrough:
    """Step 7: 搜索结果验证失败时，必须立即返回失败"""

    @pytest.mark.asyncio
    async def test_search_no_result_in_ui_tree_must_fail(self, mock_mcp_client):
        """UI Tree中无联系人名且无搜索分类标签 → 必须返回失败"""
        async def mock_call_tool(name, arguments=None):
            if name == "PowerShell":
                cmd = arguments.get("command", "")
                if "Get-Process" in cmd and "Weixin" in cmd:
                    return _make_text_result("Weixin")
                if "show_wechat" in cmd:
                    return _ps1_ok_response()
                return _make_text_result("")

            if name == "Snapshot":
                # Step 3/5: 微信获焦点
                # Step 7: 微信获焦点但无搜索结果
                return _make_text_result(SNAPSHOT_WECHAT_NO_RESULT)

            if name == "Clipboard":
                return _make_text_result("OK")

            return MagicMock()

        mock_mcp_client.call_tool = AsyncMock(side_effect=mock_call_tool)

        automation = WeChatMCPAutomation(mock_mcp_client)
        result = await automation.send_message("不存在的联系人", "你好")

        assert result["success"] is False, (
            f"搜索无结果时应返回失败。步骤:\n" + "\n".join(result.get("steps", []))
        )
        step_names = [s for s in result.get("steps", []) if "Step 8" in s]
        assert len(step_names) == 0, "搜索无结果时不应执行 Step 8"
        error_msg = result.get("error", "")
        assert "无结果" in error_msg or "未找到" in error_msg, f"错误信息应提到搜索无结果，实际: {error_msg}"


# ---------------------------------------------------------------------------
# Bug 2 测试: Step 9 仍在搜索界面时，不应落入 Step 10
# ---------------------------------------------------------------------------

class TestStep9NoFallthrough:
    """Step 9: 验证聊天窗口时，如果仍在搜索界面，必须立即返回失败"""

    @pytest.mark.asyncio
    async def test_still_in_search_after_enter_must_fail(self, mock_mcp_client):
        """Enter后UI Tree仍显示"搜一搜" → 必须失败"""
        snapshot_call_count = 0

        async def mock_call_tool(name, arguments=None):
            nonlocal snapshot_call_count

            if name == "PowerShell":
                cmd = arguments.get("command", "")
                if "Get-Process" in cmd and "Weixin" in cmd:
                    return _make_text_result("Weixin")
                if "show_wechat" in cmd:
                    return _ps1_ok_response()
                return _make_text_result("")

            if name == "Snapshot":
                snapshot_call_count += 1
                if snapshot_call_count <= 2:
                    return _make_text_result(SNAPSHOT_WECHAT_SEARCH_OPEN)
                elif snapshot_call_count == 3:
                    return _make_text_result(SNAPSHOT_WECHAT_SEARCH_RESULT)
                else:
                    return _make_text_result(SNAPSHOT_WECHAT_STILL_SEARCHING)

            if name == "Clipboard":
                return _make_text_result("OK")

            return MagicMock()

        mock_mcp_client.call_tool = AsyncMock(side_effect=mock_call_tool)

        automation = WeChatMCPAutomation(mock_mcp_client)
        result = await automation.send_message("文件传输助手", "你好")

        assert result["success"] is False, (
            f"Enter后仍在搜索界面时应返回失败。步骤:\n" + "\n".join(result.get("steps", []))
        )

    @pytest.mark.asyncio
    async def test_wechat_loses_focus_after_enter_must_fail(self, mock_mcp_client):
        """Enter后微信失去焦点 → 必须失败"""
        snapshot_call_count = 0

        async def mock_call_tool(name, arguments=None):
            nonlocal snapshot_call_count

            if name == "PowerShell":
                cmd = arguments.get("command", "")
                if "Get-Process" in cmd and "Weixin" in cmd:
                    return _make_text_result("Weixin")
                if "show_wechat" in cmd:
                    return _ps1_ok_response()
                return _make_text_result("")

            if name == "Snapshot":
                snapshot_call_count += 1
                if snapshot_call_count <= 3:
                    return _make_text_result(SNAPSHOT_WECHAT_SEARCH_RESULT)
                else:
                    return _make_text_result(SNAPSHOT_OTHER_FOCUSED)

            if name == "Clipboard":
                return _make_text_result("OK")

            return MagicMock()

        mock_mcp_client.call_tool = AsyncMock(side_effect=mock_call_tool)

        automation = WeChatMCPAutomation(mock_mcp_client)
        result = await automation.send_message("文件传输助手", "你好")

        assert result["success"] is False, "微信失焦时应返回失败"


# ---------------------------------------------------------------------------
# Bug 3 测试: Step 12 最终验证异常时，不应返回 success=True
# ---------------------------------------------------------------------------

class TestStep12NoFalseSuccess:
    """Step 12: 最终验证微信异常时，必须返回 success=False"""

    @pytest.mark.asyncio
    async def test_final_verify_wechat_not_focused_returns_failure(self, mock_mcp_client):
        """最终验证微信未获焦点 → 必须返回失败"""
        enter_count = 0
        past_send = False

        async def mock_call_tool(name, arguments=None):
            nonlocal enter_count, past_send

            if name == "PowerShell":
                cmd = arguments.get("command", "")
                if "Get-Process" in cmd and "Weixin" in cmd:
                    return _make_text_result("Weixin")
                if "show_wechat" in cmd:
                    return _ps1_ok_response()
                return _make_text_result("")

            if name == "Shortcut" and arguments and arguments.get("shortcut") == "enter":
                enter_count += 1
                if enter_count >= 2:
                    past_send = True
                return MagicMock()

            if name == "Snapshot":
                if past_send:
                    return _make_text_result(SNAPSHOT_OTHER_FOCUSED)
                # 依次: Step3微信获焦点, Step5搜索框, Step7搜索结果, Step9聊天窗口
                if enter_count == 0:
                    return _make_text_result(SNAPSHOT_WECHAT_SEARCH_OPEN)
                elif enter_count == 1:
                    return _make_text_result(SNAPSHOT_WECHAT_CHAT)
                return _make_text_result(SNAPSHOT_WECHAT_CHAT)

            if name == "Clipboard":
                return _make_text_result("OK")

            return MagicMock()

        mock_mcp_client.call_tool = AsyncMock(side_effect=mock_call_tool)

        automation = WeChatMCPAutomation(mock_mcp_client)
        result = await automation.send_message("文件传输助手", "你好")

        assert result["success"] is False, (
            f"最终验证微信失焦时应返回失败。步骤:\n" + "\n".join(result.get("steps", []))
        )


# ---------------------------------------------------------------------------
# Snapshot 解析测试
# ---------------------------------------------------------------------------

class TestParseSnapshot:
    """测试 _parse_snapshot 方法的正确性"""

    def test_parse_wechat_normal(self):
        """正常解析微信Normal状态"""
        automation = WeChatMCPAutomation(MagicMock())
        info = automation._parse_snapshot(SNAPSHOT_WECHAT_NORMAL)
        assert info["focused_window"] == "微信"
        assert info["focused_status"] == "Normal"
        assert info["focused_width"] == 896
        assert info["focused_height"] == 648
        assert info["focused_handle"] == 393956

    def test_parse_ui_elements(self):
        """UI Tree元素应正确解析"""
        automation = WeChatMCPAutomation(MagicMock())
        info = automation._parse_snapshot(SNAPSHOT_WECHAT_SEARCH_RESULT)
        assert len(info["ui_elements"]) == 4
        assert info["ui_elements"][1]["name"] == "文件传输助手"
        assert info["ui_elements"][1]["x"] == 200
        assert info["ui_elements"][1]["y"] == 120

    def test_parse_tray_window(self):
        """解析WxTrayIconMessageWindow"""
        snapshot = """
    Focused Window:
    Name      Depth  Status      Width    Height    Handle
------  -------  --------  -------  --------  --------
WxTrayIconMessageWindow    0  Normal        0         0    789012

    UI Tree:
    └── (500,700) 图标 "微信"  [action: click]
"""
        automation = WeChatMCPAutomation(MagicMock())
        info = automation._parse_snapshot(snapshot)
        assert info["focused_window"] is not None
        assert "WxTrayIcon" in info["focused_window"]


# ---------------------------------------------------------------------------
# _snapshot JSON数组格式解析测试
# ---------------------------------------------------------------------------

class TestSnapshotJsonArray:
    @pytest.mark.asyncio
    async def test_snapshot_json_array_parsed(self, mock_mcp_client):
        """MCP返回JSON数组格式时，_snapshot应正确解析"""
        raw_snapshot = SNAPSHOT_WECHAT_NORMAL
        json_array_text = json.dumps([raw_snapshot])
        mock_mcp_client.call_tool = AsyncMock(return_value=_make_text_result(json_array_text))

        automation = WeChatMCPAutomation(mock_mcp_client)
        text = await automation._snapshot()
        assert not text.startswith('["'), f"结果不应以 [\" 开头"
        assert "Focused Window" in text


# ---------------------------------------------------------------------------
# 回归测试: 确保正常流程仍然成功
# ---------------------------------------------------------------------------

class TestNormalFlowStillWorks:
    """回归测试: 修复bug后，正常流程仍然应该成功"""

    @pytest.mark.asyncio
    async def test_full_success_flow(self, mock_mcp_client):
        """完整成功流程应返回 success=True"""
        snapshot_sequence = [
            SNAPSHOT_WECHAT_NORMAL,       # Step 3
            SNAPSHOT_WECHAT_SEARCH_OPEN,  # Step 5
            SNAPSHOT_WECHAT_SEARCH_RESULT,# Step 7
            SNAPSHOT_WECHAT_CHAT,         # Step 9
            SNAPSHOT_WECHAT_CHAT,         # Step 12
        ]
        snapshot_idx = 0

        async def mock_call_tool(name, arguments=None):
            nonlocal snapshot_idx

            if name == "PowerShell":
                cmd = arguments.get("command", "")
                if "Get-Process" in cmd and "Weixin" in cmd:
                    return _make_text_result("Weixin")
                if "show_wechat" in cmd:
                    return _ps1_ok_response()
                return _make_text_result("")

            if name == "Snapshot":
                if snapshot_idx < len(snapshot_sequence):
                    snap = snapshot_sequence[snapshot_idx]
                    snapshot_idx += 1
                    return _make_text_result(snap)
                return _make_text_result(SNAPSHOT_WECHAT_CHAT)

            if name == "Clipboard":
                return _make_text_result("OK")

            return MagicMock()

        mock_mcp_client.call_tool = AsyncMock(side_effect=mock_call_tool)

        automation = WeChatMCPAutomation(mock_mcp_client)
        result = await automation.send_message("文件传输助手", "你好")

        assert result["success"] is True, (
            f"正常流程应返回成功。错误: {result.get('error', '')}\n"
            + "\n".join(result.get("steps", []))
        )
