"""端到端 Agent 任务测试：聚焦输入框 -> 发送「1+1」任务 -> 等待回复 -> 截图。

用法: python apps/studio/scripts/probe-agent-task.py <outdir>
"""
import sys
import time

import uiautomation as auto
from PIL import ImageGrab

auto.SetGlobalSearchTimeout(5)
outdir = sys.argv[1] if len(sys.argv) > 1 else "."

root = auto.GetRootControl()
win = None
for w in root.GetChildren():
    try:
        if w.ClassName == "BasicWindowClass":
            win = w
    except Exception:
        pass
if not win:
    print("window not found")
    raise SystemExit(1)
win.SetActive()
time.sleep(1)

# 当前已回到智能体页（tour 最后一步）。聚焦底部任务输入框并键入。
auto.Click(900, 855)   # 输入框区域
time.sleep(1)
auto.SendKeys("回答一句话即可：1+1等于几", interval=0.02)
time.sleep(0.5)
auto.SendKeys("{Enter}")
print("task submitted")
time.sleep(1)
ImageGrab.grab().save(f"{outdir}/task-0-sent.png")

# 等待 Agent 完成：轮询截图，共 60s
for i in range(1, 7):
    time.sleep(10)
    ImageGrab.grab().save(f"{outdir}/task-{i}.png")
    print(f"snapshot task-{i}.png")
print("done")