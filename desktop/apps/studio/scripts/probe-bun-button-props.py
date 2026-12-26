"""
UI Automation 取证 v5：定位任务栏上名为 "Bun" 的按钮，读取它的全部 UIA 属性
（Name / HelpText / AutomationId / ItemStatus / LegacyIAccessible 等），
并把它的位置打印出来，供截图脚本精确放大。

用法: python scripts/probe-bun-button-props.py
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

if not tray:
    print("找不到任务栏")
    raise SystemExit(1)

target = None
stack = [(tray, 0)]
while stack:
    ctrl, depth = stack.pop()
    try:
        name = ctrl.Name or ""
        cls = ctrl.ClassName or ""
    except Exception:
        continue
    if cls == "Taskbar.TaskListButtonAutomationPeer" and name.lower().startswith("bun"):
        target = ctrl
        break
    if depth < 12:
        try:
            for c in ctrl.GetChildren():
                stack.append((c, depth + 1))
        except Exception:
            pass

if not target:
    print("任务栏上没有名为 Bun 的按钮")
    raise SystemExit(0)

print("按钮 Name:", target.Name)
print("位置:", target.BoundingRectangle)
print()
for prop in dir(target):
    if prop.startswith("_") or prop in ("GetChildren", "Click", "DoubleClick"):
        continue
    try:
        v = getattr(target, prop)
    except Exception:
        continue
    if callable(v):
        continue
    s = str(v)
    if not s or s.startswith("<"):
        continue
    if len(s) > 300:
        s = s[:300] + "…"
    print(f"  {prop} = {s}")

print("\n--- 尝试 LegacyIAccessible ---")
try:
    legacy = target.GetLegacyIAccessiblePattern()
    if legacy:
        for attr in ("Name", "Value", "Description", "Help", "DefaultAction", "Role"):
            try:
                print(f"  {attr} = {getattr(legacy, attr)!r}")
            except Exception as e:
                print(f"  {attr} -> {e}")
except Exception as e:
    print("  失败:", e)
