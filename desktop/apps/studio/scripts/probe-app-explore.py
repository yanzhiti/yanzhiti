"""探索 YANZHITI 主窗口 UIA 结构：窗口标题、顶层控件、可点击元素列表。"""
import uiautomation as auto

auto.SetGlobalSearchTimeout(3)
root = auto.GetRootControl()

win = None
for w in root.GetChildren():
    try:
        name = w.Name or ""
        cls = w.ClassName or ""
        if cls == "BasicWindowClass" or "衍智体" in name:
            print(f"FOUND window: Name={name!r} Class={cls!r} Pid={w.ProcessId}")
            win = w
    except Exception as e:
        print("scan-err", e)

if not win:
    print("NOT FOUND. top-level windows:")
    for w in root.GetChildren():
        try:
            print(f"  Name={w.Name!r} Class={w.ClassName!r}")
        except Exception:
            pass
    raise SystemExit(1)

print("--- children (depth<=3, buttons/texts) ---")
stack = [(win, 0)]
count = 0
while stack and count < 120:
    ctrl, depth = stack.pop()
    try:
        ctype = ctrl.ControlTypeName
        name = (ctrl.Name or "")[:60]
        cls = (ctrl.ClassName or "")[:40]
        if depth > 0 and (name or ctype != "CustomControl"):
            print(f"d{depth} [{ctype}] name={name!r} cls={cls!r}")
            count += 1
        if depth < 3:
            for c in ctrl.GetChildren():
                stack.append((c, depth + 1))
    except Exception:
        pass