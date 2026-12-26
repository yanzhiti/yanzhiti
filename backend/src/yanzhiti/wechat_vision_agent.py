# -*- coding: utf-8 -*-
"""
微信视觉Agent - AI参与的微信自动化发送
核心思路：截图 → 多模态LLM分析 → 精准操作 → 再截图验证
不再盲操作，每一步都有AI视觉反馈
"""
import base64
import io
import time
import json
import logging
import re
import threading
from typing import Optional, Tuple

import mss
import pyautogui
import win32gui
import win32process
from PIL import Image

pyautogui.FAILSAFE = False
logger = logging.getLogger(__name__)


class VisionLLM:
    """多模态LLM客户端，支持OpenAI兼容API"""

    def __init__(self, base_url: str, api_key: str, model: str):
        self.base_url = base_url.rstrip('/')
        self.api_key = api_key
        self.model = model

    def analyze(self, screenshot: Image.Image, prompt: str) -> str:
        """发送截图+提示词给视觉LLM，返回分析结果"""
        import urllib.request

        # 缩小图片以加速传输
        max_size = 1280
        w, h = screenshot.size
        if max(w, h) > max_size:
            ratio = max_size / max(w, h)
            screenshot = screenshot.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)

        # 转base64
        buf = io.BytesIO()
        screenshot.save(buf, format='JPEG', quality=85)
        img_b64 = base64.b64encode(buf.getvalue()).decode()

        # 构造请求
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}}
                    ]
                }
            ],
            "max_tokens": 500,
            "temperature": 0.1
        }

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}"
        }

        req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read().decode())
                return result['choices'][0]['message']['content']
        except Exception as e:
            logger.error(f"视觉LLM请求失败: {e}")
            raise


class ScreenCapture:
    """截图工具，使用mss（RDP环境下可靠）"""

    def __init__(self):
        self.sct = mss.mss()

    def capture(self, region: Optional[Tuple[int, int, int, int]] = None) -> Image.Image:
        """截取屏幕或指定区域"""
        if region:
            monitor = {"left": region[0], "top": region[1], "width": region[2] - region[0], "height": region[3] - region[1]}
        else:
            monitor = self.sct.monitors[1]
        img = self.sct.grab(monitor)
        return Image.frombytes('RGB', img.size, img.bgra, 'raw', 'BGRX')


class WeChatVisionAgent:
    """微信视觉Agent - AI参与的自动化"""

    def __init__(self, vision_llm: VisionLLM):
        self.llm = vision_llm
        self.screen = ScreenCapture()
        self._wechat_rect = None

    def _set_clipboard(self, text: str):
        """设置剪贴板内容"""
        import subprocess
        subprocess.run(['clip'], input=text.encode('gbk'), check=False)

    def _find_wechat_window(self) -> Optional[Tuple[int, int, int, int]]:
        """查找微信主窗口"""
        wechat_pids = set()
        result = subprocess_run(['tasklist', '/FO', 'CSV', '/NH'])
        for line in result.splitlines():
            if 'WeChat' in line or 'Weixin' in line:
                parts = line.split('","')
                if len(parts) >= 2:
                    try:
                        wechat_pids.add(int(parts[1].strip('"')))
                    except ValueError:
                        pass

        if not wechat_pids:
            return None

        found = []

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
                is_qt = title == "微信" and "QWindow" in cls
                is_chrome = "Chrome_WidgetWin" in cls and w > 200 and h > 200
                if is_qt or is_chrome:
                    found.append((hwnd, rect, title, cls))
            except Exception:
                pass
            return True

        win32gui.EnumWindows(callback, None)

        if not found:
            return None

        # 优先Qt主窗口
        qt = [x for x in found if x[2] == "微信"]
        best = qt[0] if qt else max(found, key=lambda x: (x[1][2]-x[1][0]) * (x[1][3]-x[1][1]))
        return best[1]

    def _activate_wechat(self) -> Optional[Tuple[int, int, int, int]]:
        """激活微信窗口并返回坐标"""
        rect = self._find_wechat_window()
        if not rect:
            return None

        hwnd = None
        wechat_pids = set()
        result = subprocess_run(['tasklist', '/FO', 'CSV', '/NH'])
        for line in result.splitlines():
            if 'WeChat' in line or 'Weixin' in line:
                parts = line.split('","')
                if len(parts) >= 2:
                    try:
                        wechat_pids.add(int(parts[1].strip('"')))
                    except ValueError:
                        pass

        def cb(h, _):
            cls = win32gui.GetClassName(h)
            title = win32gui.GetWindowText(h)
            _, pid = win32process.GetWindowThreadProcessId(h)
            if pid in wechat_pids and (title == "微信" or "Chrome_WidgetWin" in cls):
                r = win32gui.GetWindowRect(h)
                if r == rect:
                    nonlocal hwnd
                    hwnd = h
            return True
        win32gui.EnumWindows(cb, None)

        if hwnd:
            try:
                win32gui.ShowWindow(hwnd, 9)
                time.sleep(0.3)
            except Exception:
                pass
            try:
                win32gui.SetForegroundWindow(hwnd)
                time.sleep(0.5)
            except Exception:
                import ctypes
                try:
                    fg = win32gui.GetForegroundWindow()
                    fg_tid = win32process.GetWindowThreadProcessId(fg)[0]
                    cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
                    ctypes.windll.user32.AttachThreadInput(fg_tid, cur_tid, True)
                    win32gui.SetForegroundWindow(hwnd)
                    ctypes.windll.user32.AttachThreadInput(fg_tid, cur_tid, False)
                    time.sleep(0.5)
                except Exception:
                    pass

        self._wechat_rect = rect
        return rect

    def _ask_vision(self, screenshot: Image.Image, prompt: str) -> str:
        """询问视觉LLM，带重试"""
        for attempt in range(3):
            try:
                return self.llm.analyze(screenshot, prompt)
            except Exception as e:
                logger.warning(f"视觉LLM第{attempt+1}次失败: {e}")
                if attempt < 2:
                    time.sleep(2)
        raise RuntimeError(f"视觉LLM连续3次失败")

    def _find_contact_in_search(self, contact_name: str) -> Optional[dict]:
        """搜索联系人后，用AI视觉找到正确的搜索结果"""
        screenshot = self.screen.capture(self._wechat_rect)
        prompt = f"""你正在看微信的搜索结果界面。用户搜索了联系人"{contact_name}"。

请仔细观察屏幕，找到搜索结果中包含"{contact_name}"的联系人条目。

返回JSON格式：
- 如果找到了联系人，返回: {{"found": true, "index": 从上往下第几个结果(不含搜索框和搜一搜), "y_ratio": 该条目中心Y坐标占屏幕高度的比例(0-1)}}
- 如果没找到，返回: {{"found": false, "reason": "原因"}}

只返回JSON，不要其他文字。"""

        response = self._ask_vision(screenshot, prompt)
        logger.info(f"AI分析搜索结果: {response}")

        try:
            # 提取JSON
            json_match = re.search(r'\{[^}]+\}', response, re.DOTALL)
            if json_match:
                result = json.loads(json_match.group())
                return result
        except json.JSONDecodeError:
            pass

        return {"found": False, "reason": "AI返回格式错误"}

    def _verify_chat_window(self, contact_name: str) -> bool:
        """用AI视觉验证是否已进入与联系人的聊天窗口"""
        screenshot = self.screen.capture(self._wechat_rect)
        prompt = f"""你正在看微信界面。用户想给"{contact_name}"发消息。

请判断当前是否已经进入了与"{contact_name}"的聊天窗口。

返回JSON格式：
- 如果已在聊天窗口: {{"in_chat": true, "contact_name": "聊天窗口显示的联系人名称"}}
- 如果不在聊天窗口: {{"in_chat": false, "current_state": "当前状态描述"}}

只返回JSON，不要其他文字。"""

        response = self._ask_vision(screenshot, prompt)
        logger.info(f"AI验证聊天窗口: {response}")

        try:
            json_match = re.search(r'\{[^}]+\}', response, re.DOTALL)
            if json_match:
                result = json.loads(json_match.group())
                return result.get('in_chat', False)
        except json.JSONDecodeError:
            pass
        return False

    def _verify_message_sent(self, contact_name: str, message: str) -> bool:
        """用AI视觉验证消息是否已成功发送"""
        screenshot = self.screen.capture(self._wechat_rect)
        # 只截取右半部分（聊天区域）
        w, h = screenshot.size
        chat_area = screenshot.crop((w // 3, 0, w, h))

        prompt = f"""你正在看微信聊天窗口。用户刚才发送了消息"{message}"给"{contact_name}"。

请判断消息"{message}"是否已出现在聊天记录中（应该是绿色的发送气泡）。

返回JSON格式：
- 如果消息已发送: {{"sent": true}}
- 如果消息未出现: {{"sent": false, "reason": "原因"}}

只返回JSON，不要其他文字。"""

        response = self._ask_vision(chat_area, prompt)
        logger.info(f"AI验证消息发送: {response}")

        try:
            json_match = re.search(r'\{[^}]+\}', response, re.DOTALL)
            if json_match:
                result = json.loads(json_match.group())
                return result.get('sent', False)
        except json.JSONDecodeError:
            pass
        return False

    def send_message(self, contact_name: str, message: str, max_retries: int = 2) -> dict:
        """AI视觉闭环发送消息"""
        steps_log = []

        for attempt in range(max_retries + 1):
            try:
                logger.info(f"=== 第{attempt+1}次尝试: 给[{contact_name}]发送[{message}] ===")

                # Step 1: 激活微信
                rect = self._activate_wechat()
                if not rect:
                    return {"success": False, "error": "无法找到微信窗口", "steps": steps_log}
                steps_log.append(f"✅ 微信窗口已激活: {rect}")

                time.sleep(0.5)

                # Step 2: AI验证微信界面状态
                screenshot = self.screen.capture(rect)
                state_prompt = """你正在看微信界面。请判断当前微信处于什么状态。

返回JSON: {"state": "聊天列表"/"聊天窗口"/"搜索结果"/"其他", "description": "简要描述"}"""
                state_resp = self._ask_vision(screenshot, state_prompt)
                logger.info(f"当前微信状态: {state_resp}")
                steps_log.append(f"📱 当前状态: {state_resp[:100]}")

                # 如果不在聊天列表，按Esc回到聊天列表
                try:
                    json_match = re.search(r'\{[^}]+\}', state_resp, re.DOTALL)
                    if json_match:
                        state_result = json.loads(json_match.group())
                        if state_result.get('state') != '聊天列表':
                            pyautogui.press('escape')
                            time.sleep(0.5)
                            pyautogui.press('escape')
                            time.sleep(0.3)
                except Exception:
                    pass

                # Step 3: Ctrl+F 搜索联系人
                pyautogui.hotkey('ctrl', 'f')
                time.sleep(0.5)
                pyautogui.hotkey('ctrl', 'a')
                time.sleep(0.1)
                self._set_clipboard(contact_name)
                pyautogui.hotkey('ctrl', 'v')
                time.sleep(2)  # 等待搜索结果
                steps_log.append(f"🔍 已搜索: {contact_name}")

                # Step 4: AI分析搜索结果
                search_result = self._find_contact_in_search(contact_name)
                logger.info(f"搜索结果分析: {search_result}")

                if search_result.get('found'):
                    steps_log.append(f"✅ AI找到联系人: 第{search_result.get('index', '?')}项")

                    # 计算点击位置
                    y_ratio = search_result.get('y_ratio', 0.3)
                    left, top, right, bottom = rect
                    click_x = left + (right - left) * 0.15  # 搜索结果在左侧
                    click_y = top + (bottom - top) * y_ratio
                    pyautogui.click(click_x, click_y)
                    time.sleep(1.5)
                    steps_log.append(f"🖱️ AI点击联系人: ({int(click_x)}, {int(click_y)})")
                else:
                    # AI没找到，尝试Enter键兜底
                    steps_log.append(f"⚠️ AI未精确定位，尝试Enter键")
                    pyautogui.press('enter')
                    time.sleep(1.5)

                # Step 5: AI验证是否进入了聊天窗口
                in_chat = self._verify_chat_window(contact_name)
                if not in_chat:
                    steps_log.append(f"❌ AI判断未进入聊天窗口，尝试Esc+重试")
                    pyautogui.press('escape')
                    time.sleep(0.5)
                    if attempt < max_retries:
                        continue
                    return {"success": False, "error": "无法进入聊天窗口", "steps": steps_log}
                steps_log.append(f"✅ AI确认已进入聊天窗口")

                # Step 6: 输入消息
                # 点击消息输入框（右下区域）
                left, top, right, bottom = rect
                msg_box_x = left + (right - left) * 0.65
                msg_box_y = top + (bottom - top) * 0.85
                pyautogui.click(msg_box_x, msg_box_y)
                time.sleep(0.3)

                self._set_clipboard(message)
                pyautogui.hotkey('ctrl', 'a')
                time.sleep(0.1)
                pyautogui.hotkey('ctrl', 'v')
                time.sleep(0.5)
                steps_log.append(f"⌨️ 已输入消息: {message}")

                # Step 7: 发送
                pyautogui.press('enter')
                time.sleep(1.0)
                steps_log.append(f"📤 已按Enter发送")

                # Step 8: AI验证消息是否真的发出去了
                sent = self._verify_message_sent(contact_name, message)
                if sent:
                    steps_log.append(f"✅ AI确认消息已成功发送")
                    return {"success": True, "steps": steps_log}
                else:
                    steps_log.append(f"❌ AI判断消息未发送成功")
                    if attempt < max_retries:
                        pyautogui.press('escape')
                        time.sleep(0.5)
                        continue
                    return {"success": False, "error": "AI验证消息未发送成功", "steps": steps_log}

            except Exception as e:
                logger.error(f"发送过程异常: {e}")
                steps_log.append(f"❌ 异常: {str(e)}")
                if attempt < max_retries:
                    time.sleep(1)
                    continue
                return {"success": False, "error": str(e), "steps": steps_log}

        return {"success": False, "error": "超过最大重试次数", "steps": steps_log}


def subprocess_run(cmd, **kwargs):
    import subprocess
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    return result.stdout


def parse_intent(user_input: str) -> dict:
    """从自然语言中提取联系人和消息"""
    # 常见消息动词，用于分割联系人和消息
    msg_verbs = '下班|上班|吃饭|睡觉|开会|回来|出发|到了|好了|谢谢|再见|你好|晚安|早安'

    patterns = [
        r'给\s*(.+?)\s*发\s*(.+)',
        r'跟\s*(.+?)\s*[说发]\s*(.+)',
        r'向\s*(.+?)\s*发送?\s*(.+)',
        r'告诉\s*(\S+)\s*(.+)',
        r'通知\s*(\S+)\s*(.+)',
        r'回复\s*(\S+)\s*(.+)',
        r'对\s*(.+?)\s*说\s*(.+)',
        r'和\s*(.+?)\s*说\s*(.+)',
        r'请?帮?我?给\s*(.+?)\s*发\s*(.+)',
        # 新增：微信叫/微信通知格式 - 使用消息动词作为边界
        rf'微信\s*叫\s*(\S+?)({msg_verbs}.*)',  # 非贪婪匹配联系人，在消息动词前停止
        rf'微信\s*通知\s*(\S+?)({msg_verbs}.*)',
        rf'微信\s*告诉\s*(\S+?)({msg_verbs}.*)',
        rf'微信\s*发\s*(\S+?)({msg_verbs}.*)',
        rf'微信\s*给\s*(\S+?)({msg_verbs}.*)',
        # 兜底：有空格分隔的情况
        r'微信\s*叫\s*(\S+)\s+(.+)',
        r'微信\s*通知\s*(\S+)\s+(.+)',
        r'微信\s*告诉\s*(\S+)\s+(.+)',
        r'微信\s*发\s*(\S+)\s+(.+)',
        r'微信\s*给\s*(\S+)\s+(.+)',
        # 新增：叫/通知格式
        rf'叫\s*(\S+?)({msg_verbs}.*)',
        r'叫\s*(\S+)\s+(.+)',
    ]

    for pattern in patterns:
        m = re.match(pattern, user_input.strip())
        if m:
            contact = m.group(1).strip()
            message = m.group(2).strip()
            # 清理联系人名中的特殊符号（如°）
            contact = re.sub(r'[°\s]+', '', contact)
            return {"contact": contact, "message": message}

    # 无分隔词时用空格分割
    parts = user_input.strip().split(None, 2)
    if len(parts) >= 3:
        return {"contact": parts[1], "message": parts[2]}

    return {"contact": None, "message": None}
