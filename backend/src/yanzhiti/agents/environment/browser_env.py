"""浏览器环境 - 提供 Web 浏览器操作的环境接口

从 Autogenesis BrowserEnvironment 移植，简化为模拟接口。

安全机制:
1. URL 白名单 - 只允许访问白名单中的 URL
2. 速率限制 - 限制单位时间内的请求数
3. 状态跟踪 - 记录导航和操作历史
"""
from typing import Any, Dict, List, Optional

from .base import BaseEnvironment, EnvironmentState


class BrowserEnvironment(BaseEnvironment):
    """浏览器环境

    支持动作:
    - navigate: 导航到 URL
    - click: 点击元素
    - type_text: 输入文本
    - screenshot: 截图
    - extract: 提取内容

    属性:
        name: 环境名称
        url_whitelist: URL 白名单（空列表表示不限制）
        rate_limit: 速率限制（最大请求数，0 表示不限制）
    """

    def __init__(
        self,
        url_whitelist: Optional[List[str]] = None,
        rate_limit: int = 0,
    ):
        self.name = "browser"
        self.url_whitelist = url_whitelist or []
        self.rate_limit = rate_limit
        # 内部状态
        self._current_url: str = ""
        self._request_count: int = 0
        self._history: List[str] = []

    def _is_url_allowed(self, url: str) -> bool:
        """检查 URL 是否在白名单中"""
        if not self.url_whitelist:
            return True
        return any(url.startswith(allowed) for allowed in self.url_whitelist)

    def _check_rate_limit(self) -> bool:
        """检查是否超过速率限制"""
        if self.rate_limit <= 0:
            return True
        return self._request_count < self.rate_limit

    def get_state(self) -> EnvironmentState:
        """获取当前环境状态"""
        return EnvironmentState(
            name=self.name,
            state={
                "current_url": self._current_url,
                "request_count": self._request_count,
                "history": list(self._history),
            },
            available_actions=["navigate", "click", "type_text", "screenshot", "extract"],
            metadata={
                "url_whitelist": self.url_whitelist,
                "rate_limit": self.rate_limit,
            },
        )

    def step(self, action: str, **kwargs) -> Dict[str, Any]:
        """执行动作"""
        action_map = {
            "navigate": self._navigate,
            "click": self._click,
            "type_text": self._type_text,
            "screenshot": self._screenshot,
            "extract": self._extract,
        }
        handler = action_map.get(action)
        if handler is None:
            return {"success": False, "error": f"未知动作: {action}"}
        return handler(**kwargs)

    def reset(self) -> EnvironmentState:
        """重置浏览器环境"""
        self._current_url = ""
        self._request_count = 0
        self._history.clear()
        return self.get_state()

    def _navigate(self, url: str, **kwargs) -> Dict[str, Any]:
        """导航到 URL"""
        if not self._check_rate_limit():
            return {"success": False, "error": "已超过速率限制"}

        if not self._is_url_allowed(url):
            return {"success": False, "error": f"URL 不在白名单中: {url}"}

        self._current_url = url
        self._request_count += 1
        self._history.append(f"navigate:{url}")
        return {"success": True, "url": url}

    def _click(self, selector: str, **kwargs) -> Dict[str, Any]:
        """点击元素"""
        if not self._check_rate_limit():
            return {"success": False, "error": "已超过速率限制"}

        self._request_count += 1
        self._history.append(f"click:{selector}")
        return {"success": True, "selector": selector}

    def _type_text(self, selector: str, text: str, **kwargs) -> Dict[str, Any]:
        """输入文本"""
        if not self._check_rate_limit():
            return {"success": False, "error": "已超过速率限制"}

        self._request_count += 1
        self._history.append(f"type:{selector}:{text}")
        return {"success": True, "selector": selector, "text": text}

    def _screenshot(self, **kwargs) -> Dict[str, Any]:
        """截图"""
        if not self._check_rate_limit():
            return {"success": False, "error": "已超过速率限制"}

        self._request_count += 1
        self._history.append("screenshot")
        return {"success": True, "format": "png"}

    def _extract(self, selector: str, **kwargs) -> Dict[str, Any]:
        """提取内容"""
        if not self._check_rate_limit():
            return {"success": False, "error": "已超过速率限制"}

        self._request_count += 1
        self._history.append(f"extract:{selector}")
        return {"success": True, "selector": selector}
