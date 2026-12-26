"""TDD测试: Windows防休眠 SetThreadExecutionState。

后台模式daemon反复被杀无traceback，根因是Windows系统休眠终止进程。
修复: daemon启动时调用 SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED)
阻止系统休眠(允许显示器关闭)，非Windows平台为no-op。
"""
import inspect
import sys
import pytest
from unittest import mock


class TestPreventWindowsSleep:
    """测试 _prevent_windows_sleep() 函数。"""

    def test_windows_calls_setthreadexecutionstate(self):
        """Windows平台应调用 SetThreadExecutionState 并传入正确标志。"""
        with mock.patch.object(sys, "platform", "win32"):
            # 重新导入模块以获取平台相关行为
            with mock.patch("ctypes.windll") as mock_windll:
                # 重新加载模块
                import importlib
                import auto_evolve.engine.rsi_daemon as daemon_mod
                importlib.reload(daemon_mod)

                result = daemon_mod._prevent_windows_sleep()

                assert result is True
                mock_windll.kernel32.SetThreadExecutionState.assert_called_once()
                # 验证标志: ES_CONTINUOUS(0x80000000) | ES_SYSTEM_REQUIRED(0x00000001)
                call_args = mock_windll.kernel32.SetThreadExecutionState.call_args[0][0]
                assert call_args & 0x80000000  # ES_CONTINUOUS
                assert call_args & 0x00000001  # ES_SYSTEM_REQUIRED

    def test_non_windows_noop(self):
        """非Windows平台应跳过调用并返回False。"""
        with mock.patch.object(sys, "platform", "linux"):
            import importlib
            import auto_evolve.engine.rsi_daemon as daemon_mod
            importlib.reload(daemon_mod)

            with mock.patch("ctypes.windll", create=True) as mock_windll:
                result = daemon_mod._prevent_windows_sleep()
                assert result is False
                mock_windll.kernel32.SetThreadExecutionState.assert_not_called()

    def test_ctypes_failure_returns_false(self):
        """ctypes调用失败时应捕获异常并返回False，不crash daemon。"""
        with mock.patch.object(sys, "platform", "win32"):
            import importlib
            import auto_evolve.engine.rsi_daemon as daemon_mod
            importlib.reload(daemon_mod)

            with mock.patch("ctypes.windll") as mock_windll:
                mock_windll.kernel32.SetThreadExecutionState.side_effect = OSError("no perms")
                result = daemon_mod._prevent_windows_sleep()
                assert result is False

    def test_no_attribute_windll_returns_false(self):
        """非Windows无ctypes.windll属性时应返回False不crash。"""
        with mock.patch.object(sys, "platform", "win32"):
            import importlib
            import auto_evolve.engine.rsi_daemon as daemon_mod
            importlib.reload(daemon_mod)

            # 模拟 ctypes 无 windll 属性 (如 Linux 上的 Python)
            with mock.patch("ctypes.windll", create=True, new=None):
                # windll=None 时 hasattr 检查会失败
                result = daemon_mod._prevent_windows_sleep()
                assert result is False


class TestWatchdogSleepPrevention:
    """测试 rsi_watchdog.py 的防休眠。"""

    def test_watchdog_has_prevent_sleep(self):
        """watchdog 应有 _prevent_windows_sleep 函数。"""
        import rsi_watchdog
        assert hasattr(rsi_watchdog, "_prevent_windows_sleep")
        assert callable(rsi_watchdog._prevent_windows_sleep)

    def test_watchdog_calls_prevent_sleep_in_main(self):
        """watchdog main() 应在启动时调用防休眠。"""
        import rsi_watchdog
        source = inspect.getsource(rsi_watchdog.main)
        assert "_prevent_windows_sleep" in source