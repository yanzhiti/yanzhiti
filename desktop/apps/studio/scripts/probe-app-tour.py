"""从前端逐个点击 rail 入口并截图：智能体/创作/知识/系统/设置。

用法: python apps/studio/scripts/probe-app-tour.py <outdir>
每个入口: 点击 -> 等待渲染 -> 截图 tour-<name>.png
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

TOUR = [
    ("agent", "智能体", (5, 68)),
    ("chat", "创作", (5, 154)),
    ("kb", "知识", (5, 240)),
    ("system", "系统", (5, 326)),
    ("settings", "设置", (5, 921)),
    ("agent-back", "智能体", (5, 68)),
]

for slug, name, (x, y) in TOUR:
    auto.Click(x + 40, y + 40)  # 89x81 大按钮，取中心
    time.sleep(2.5)
    img = ImageGrab.grab()
    path = f"{outdir}/tour-{slug}.png"
    img.save(path)
    print(f"saved {path} after clicking {name}")

print("done")