"""文件系统环境 - 提供文件系统操作的环境接口

从 Autogenesis FileSystemEnvironment 移植，简化为同步接口。

安全机制:
1. 沙箱目录限制 - 所有操作必须在沙箱目录内
2. 扩展名白名单 - 只允许写入指定扩展名的文件
3. 状态跟踪 - 记录文件读写和命令执行历史
"""
import os
import tempfile
from typing import Any, Dict, List, Optional

from .base import BaseEnvironment, EnvironmentState


class FilesystemEnvironment(BaseEnvironment):
    """文件系统环境

    支持动作:
    - read_file: 读取文件
    - write_file: 写入文件
    - list_dir: 列出目录
    - execute_code: 执行代码

    属性:
        name: 环境名称
        sandbox_dir: 沙箱根目录
        allowed_extensions: 允许的文件扩展名白名单（空列表表示不限制）
    """

    def __init__(
        self,
        sandbox_dir: Optional[str] = None,
        allowed_extensions: Optional[List[str]] = None,
    ):
        self.name = "filesystem"
        self.sandbox_dir = sandbox_dir or tempfile.mkdtemp()
        # 确保沙箱目录存在
        os.makedirs(self.sandbox_dir, exist_ok=True)
        self.allowed_extensions = allowed_extensions or []
        # 状态跟踪
        self._files_read: List[str] = []
        self._files_written: List[str] = []
        self._commands_executed: List[str] = []

    def _is_in_sandbox(self, path: str) -> bool:
        """检查路径是否在沙箱内"""
        abs_path = os.path.abspath(path)
        abs_sandbox = os.path.abspath(self.sandbox_dir)
        return abs_path.startswith(abs_sandbox)

    def _is_extension_allowed(self, path: str) -> bool:
        """检查文件扩展名是否在白名单中"""
        if not self.allowed_extensions:
            return True
        _, ext = os.path.splitext(path)
        return ext in self.allowed_extensions

    def get_state(self) -> EnvironmentState:
        """获取当前环境状态"""
        return EnvironmentState(
            name=self.name,
            state={
                "sandbox_dir": self.sandbox_dir,
                "files_read": list(self._files_read),
                "files_written": list(self._files_written),
                "commands_executed": list(self._commands_executed),
                "write_count": len(self._files_written),
                "read_count": len(self._files_read),
            },
            available_actions=["read_file", "write_file", "list_dir", "execute_code"],
            metadata={"allowed_extensions": self.allowed_extensions},
        )

    def step(self, action: str, **kwargs) -> Dict[str, Any]:
        """执行动作"""
        action_map = {
            "read_file": self._read_file,
            "write_file": self._write_file,
            "list_dir": self._list_dir,
            "execute_code": self._execute_code,
        }
        handler = action_map.get(action)
        if handler is None:
            return {"success": False, "error": f"未知动作: {action}"}
        return handler(**kwargs)

    def reset(self) -> EnvironmentState:
        """重置环境"""
        self._files_read.clear()
        self._files_written.clear()
        self._commands_executed.clear()
        return self.get_state()

    def _read_file(self, path: str, **kwargs) -> Dict[str, Any]:
        """读取文件"""
        if not self._is_in_sandbox(path):
            return {"success": False, "error": "路径不在沙箱目录内"}

        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
            self._files_read.append(path)
            return {"success": True, "content": content}
        except FileNotFoundError:
            return {"success": False, "error": f"文件不存在: {path}"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _write_file(self, path: str, content: str, **kwargs) -> Dict[str, Any]:
        """写入文件"""
        if not self._is_in_sandbox(path):
            return {"success": False, "error": "路径不在沙箱目录内"}

        if not self._is_extension_allowed(path):
            return {"success": False, "error": f"文件扩展名不在白名单中: {path}"}

        try:
            # 自动创建父目录
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)

            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            self._files_written.append(path)
            return {"success": True, "path": path}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _list_dir(self, path: str, **kwargs) -> Dict[str, Any]:
        """列出目录内容"""
        if not self._is_in_sandbox(path):
            return {"success": False, "error": "路径不在沙箱目录内"}

        try:
            entries = os.listdir(path)
            self._files_read.append(path)
            return {"success": True, "content": entries}
        except FileNotFoundError:
            return {"success": False, "error": f"目录不存在: {path}"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _execute_code(self, code: str, **kwargs) -> Dict[str, Any]:
        """执行 Python 代码"""
        self._commands_executed.append(code[:100])  # 只记录前100字符
        try:
            local_vars: Dict[str, Any] = {}
            exec(code, {"__builtins__": __builtins__}, local_vars)
            return {"success": True, "result": local_vars.get("result")}
        except Exception as e:
            return {"success": False, "error": str(e)}
