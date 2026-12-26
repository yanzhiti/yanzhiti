"""深挖 YANZHITI webview 内的按钮控件：找出 app-rail 侧栏按钮及坐标。"""
import uiautomation as auto

auto.SetGlobalSearchTimeout(5)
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

web = None
stack = [(win, 0)]
while stack:
    ctrl, depth = stack.pop()
    try:
        if (ctrl.Name or "") == "YANZHITI DESK":
            web = ctrl
            break
        if depth < 4:
            for c in ctrl.GetChildren():
                stack.append((c, depth + 1))
    except Exception:
        pass

print("webview root:", bool(web))
if not web:
    raise SystemExit(1)

rect = web.BoundingRectangle
print(f"webview rect: l={rect.left} t={rect.top} w={rect.right-rect.left} h={rect.bottom-rect.top}")

buttons = []
stack = [(web, 0)]
seen = 0
while stack:
    ctrl, depth = stack.pop()
    seen += 1
    try:
        if depth > 18 or seen > 4000:
            continue
        if ctrl.ControlTypeName == "ButtonControl":
            r = ctrl.BoundingRectangle
            buttons.append((ctrl.Name or "(no-name)", r.left, r.top, r.right - r.left, r.bottom - r.top))
        for c in ctrl.GetChildren():
            stack.append((c, depth + 1))
    except Exception:
        pass

print(f"scanned={seen} buttons={len(buttons)}")
for name, l, t, w_, h_ in buttons:
    print(f"  [{w_:.0f}x{h_:.0f}] ({l},{t}) {name!r}")