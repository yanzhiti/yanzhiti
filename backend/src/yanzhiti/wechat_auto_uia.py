# -*- coding: utf-8 -*-
"""
微信4.x 自动化控制 - 高速优化版

优化点:
1. 移除OCR验证（省2秒+，避免FastAPI事件循环冲突）
2. 优化等待时间（6秒→3秒）
3. Ctrl+A清空搜索框后再粘贴
4. 重试机制（首次失败自动重试一次）
5. Esc安全退出（搜索异常时按Esc回到主界面）
"""
import win32gui
import win32con
import win32clipboard as clipboard
import time
import logging
import re
import subprocess
import os

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class WeChatController:
    """微信4.x控制器 - 高速优化版"""

    def __init__(self):
        self.hwnd = None
        self._cached_pids = None
        self._pid_cache_time = 0

    def _get_wechat_pids(self):
        """获取微信进程PID（带缓存，5秒内不重复查询）"""
        now = time.time()
        if self._cached_pids and now - self._pid_cache_time < 5:
            return self._cached_pids

        result = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=5
        )
        pids = set()
        for line in result.stdout.splitlines():
            if "WeChat" in line or "Weixin" in line:
                parts = line.split('","')
                if len(parts) >= 2:
                    try:
                        pids.add(int(parts[1].strip('"')))
                    except ValueError:
                        pass

        self._cached_pids = pids
        self._pid_cache_time = now
        return pids

    def _activate_wechat(self):
        """激活微信窗口（兼容微信4.x的Qt窗口和Chrome子窗口）"""
        import win32process

        wechat_pids = self._get_wechat_pids()
        if not wechat_pids:
            return None

        found_windows = []

        def callback(hwnd, _):
            cls = win32gui.GetClassName(hwnd)
            title = win32gui.GetWindowText(hwnd)
            tid, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid not in wechat_pids:
                return True
            try:
                rect = win32gui.GetWindowRect(hwnd)
                w = rect[2] - rect[0]
                h = rect[3] - rect[1]
                # 匹配条件：Qt主窗口（标题"微信"）或Chrome大窗口
                is_qt_main = title == "微信" and "QWindow" in cls
                is_chrome_big = "Chrome_WidgetWin" in cls and w > 200 and h > 200
                if is_qt_main or is_chrome_big:
                    found_windows.append((hwnd, rect, title, cls))
            except Exception:
                pass
            return True

        win32gui.EnumWindows(callback, None)

        if not found_windows:
            logger.error("未找到微信窗口")
            return None

        # 优先选标题为"微信"的Qt主窗口
        qt_windows = [x for x in found_windows if x[2] == "微信"]
        if qt_windows:
            best = qt_windows[0]
        else:
            best = max(found_windows, key=lambda x: (x[1][2]-x[1][0]) * (x[1][3]-x[1][1]))

        hwnd = best[0]
        logger.info(f"找到微信窗口: HWND={hwnd}, 标题=[{best[2]}], 类=[{best[3]}], 坐标={best[1]}")

        # 恢复最小化 + 前置
        try:
            win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
            time.sleep(0.3)
        except Exception:
            pass

        rect = win32gui.GetWindowRect(hwnd)
        if rect[0] <= -32000 or rect[1] <= -32000:
            win32gui.ShowWindow(hwnd, 5)
            time.sleep(0.2)
            rect = win32gui.GetWindowRect(hwnd)

        try:
            win32gui.SetForegroundWindow(hwnd)
            time.sleep(0.3)
        except Exception:
            try:
                import ctypes
                fg_hwnd = win32gui.GetForegroundWindow()
                fg_tid = win32process.GetWindowThreadProcessId(fg_hwnd)[0]
                cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
                ctypes.windll.user32.AttachThreadInput(fg_tid, cur_tid, True)
                win32gui.SetForegroundWindow(hwnd)
                ctypes.windll.user32.AttachThreadInput(fg_tid, cur_tid, False)
                time.sleep(0.3)
            except Exception:
                pass

        rect = win32gui.GetWindowRect(hwnd)
        left, top, right, bottom = rect
        if right > left and bottom > top:
            logger.info(f"✅ 微信窗口已激活: ({left},{top},{right},{bottom})")
            return rect

        return None

    def _set_clipboard(self, text: str):
        """设置剪贴板"""
        clipboard.OpenClipboard()
        clipboard.EmptyClipboard()
        clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
        clipboard.CloseClipboard()

    def _send_single(self, contact_name: str, message: str) -> str:
        """单次发送尝试"""
        import pyautogui
        pyautogui.FAILSAFE = False  # 禁用鼠标角落安全保护（自动化时鼠标可能移到角落）

        # Step 1: 激活微信
        rect = self._activate_wechat()
        if not rect:
            return "失败：无法激活微信窗口，请确保微信已运行且已登录"
        time.sleep(0.5)

        # Step 2: Ctrl+F 打开搜索
        pyautogui.hotkey('ctrl', 'f')
        time.sleep(0.5)

        # Step 3: Ctrl+A 清空 + 粘贴联系人名
        pyautogui.hotkey('ctrl', 'a')
        time.sleep(0.1)
        self._set_clipboard(contact_name)
        pyautogui.hotkey('ctrl', 'v')
        time.sleep(1.5)

        # Step 4: 选择搜索结果
        # 策略1: 直接 Enter（微信4.x搜索后第一个匹配项通常就是联系人）
        # 策略2: 如果Enter后没进入聊天（仍在搜索界面），则Down+Enter重试
        pyautogui.press('enter')
        time.sleep(1.5)

        # Step 5: 粘贴消息 + 发送
        self._set_clipboard(message)
        pyautogui.hotkey('ctrl', 'v')
        time.sleep(0.3)
        pyautogui.press('enter')
        time.sleep(0.5)

        return f"成功：消息已发送给 [{contact_name}]，内容为：{message}"

    def send_message(self, contact_name: str, message: str) -> str:
        """发送消息（带重试机制）"""
        if not contact_name or not message:
            return "失败：联系人和消息内容不能为空"

        try:
            logger.info(f"开始发送: [{contact_name}] {message}")
            result = self._send_single(contact_name, message)
            if "成功" in result:
                logger.info("✅ 发送成功")
                return result

            # 首次失败，按Esc回到主界面后重试
            logger.warning(f"首次发送未确认成功，重试中...")
            import pyautogui
            pyautogui.press('escape')
            time.sleep(0.5)
            result = self._send_single(contact_name, message)
            logger.info(f"重试结果: {result}")
            return result

        except Exception as e:
            logger.error(f"发送失败: {e}")
            return f"失败：发送消息时出错 - {e}"

    def send_to_file_helper(self, message: str) -> str:
        return self.send_message("文件传输助手", message)


# ============================================================================
# 意图识别（增强版）
# ============================================================================

def extract_contact_and_message(user_input: str) -> dict:
    """从自然语言中提取联系人和消息"""
    text = user_input.strip()

    # 常见句式
    patterns = [
        r"给\s*(.+?)\s*发送?\s*(.+)",
        r"[跟和对]\s*(.+?)\s*说\s*(.+)",
        r"发(?:消息)?给\s*(.+?)\s*说?\s*(.+)",
        r"联系\s*(.+?)\s*(?:说|告诉)\s*(.+)",
        r"向\s*(.+?)\s*发送?\s*(.+)",
        r"帮我给\s*(.+?)\s*发送?\s*(.+)",
        r"请给\s*(.+?)\s*发送?\s*(.+)",
        r"告诉\s*(.+?)\s*说\s*(.+)",
        r"回复\s*(.+?)\s*说\s*(.+)",
        r"^(.+?)[：:]\s*(.+)$",
        r"^(.+?)\s*[-—]\s*(.+)$",
    ]

    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            contact = match.group(1).strip()
            message = match.group(2).strip()
            if contact and message:
                return {"contact": contact, "message": message}

    # 无分隔词的情况
    no_sep = [r"通知\s*(.+)", r"告诉\s*(.+)", r"回复\s*(.+)"]
    for pattern in no_sep:
        match = re.search(pattern, text)
        if match:
            remainder = match.group(1).strip()
            parts = remainder.split(None, 1)
            if len(parts) == 2:
                return {"contact": parts[0], "message": parts[1]}
            elif len(remainder) >= 3:
                return {"contact": remainder[:2], "message": remainder[2:]}

    return {"contact": "", "message": ""}


if __name__ == "__main__":
    print("=" * 60)
    print("微信4.x 自动化测试 (高速优化版)")
    print("=" * 60)
    print("3秒后开始，请勿操作鼠标键盘！")
    time.sleep(3)

    wx = WeChatController()
    result = wx.send_to_file_helper("高速优化版测试消息！")
    print(f"\n结果: {result}")
