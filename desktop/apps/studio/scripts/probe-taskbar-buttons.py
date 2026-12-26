"""
列出任务栏上所有按钮（TaskListButtonAutomationPeer），打印 Name / Appid / 位置。

用法: python scripts/probe-taskbar-buttons.py
"""
import subprocess

import uiautomation as auto


def exe_of(pid):
    if not pid:
        return ""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True, timeout=10,
        ).stdout.decode("gbk", errors="replace").strip()
        return out.split(",")[0].strip('"')
    except Exception:
        return ""


auto.SetGlobalSearchTimeout(2)
root = auto.GetRootControl()

tray = None
for w in root.GetChildren():
    try:
        if w.ClassName == "Shell_TrayWnd":
            tray = w
    except Exception:
        pass

rows = []
if tray:
    stack = [(tray, 0)]
    while stack:
        ctrl, depth = stack.pop()
        try:
            name = ctrl.Name or ""
            cls = ctrl.ClassName or ""
            aid = ctrl.AutomationId or ""
        except Exception:
            continue
        if cls == "Taskbar.TaskListButtonAutomationPeer":
            rows.append((name, aid, str(ctrl.BoundingRectangle)))
        if depth < 12:
            try:
                for c in ctrl.GetChildren():
                    stack.append((c, depth + 1))
            except Exception:
                pass

print(f"任务栏按钮 {len(rows)} 个：\n")
for name, aid, rect in sorted(rows, key=lambda r: r[2]):
    print(f"  {name:<40} Appid={aid}")
