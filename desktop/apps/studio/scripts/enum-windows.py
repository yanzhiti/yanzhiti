"""
ctypes 版顶层窗口枚举（不依赖 uiautomation）：打印所有顶层窗口的
title / class / pid / exe / visible，找出标题含 Bun 或类名像控制台的窗口。

用法: python scripts/enum-windows.py
"""
import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

EnumWindowsProc = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
)

user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]


def title_of(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def class_of(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetClassNameW(hwnd, buf, 512)
    return buf.value


_pid_cache = {}


def exe_of(pid):
    if pid in _pid_cache:
        return _pid_cache[pid]
    import subprocess
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True, timeout=10,
        ).stdout.decode("gbk", errors="replace").strip()
        name = out.split(",")[0].strip('"')
    except Exception:
        name = ""
    _pid_cache[pid] = name
    return name


rows = []


def cb(hwnd, lparam):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    rows.append(
        (
            hwnd,
            title_of(hwnd),
            class_of(hwnd),
            pid.value,
            bool(user32.IsWindowVisible(hwnd)),
        )
    )
    return True


user32.EnumWindows(EnumWindowsProc(cb), 0)

print(f"共 {len(rows)} 个顶层窗口\n")
print("--- 标题或类名像 Bun / 控制台 / 应用的 ---")
for hwnd, title, cls, pid, vis in rows:
    low = (title + " " + cls).lower()
    if "bun" in low or "console" in low or "cascadia" in low or "terminal" in low:
        print(f"  hwnd={hwnd} title={title!r} cls={cls!r} pid={pid} exe={exe_of(pid)} vis={vis}")

print("\n--- 属于 bun/launcher/electrobun/conhost 的窗口 ---")
for hwnd, title, cls, pid, vis in rows:
    ex = exe_of(pid)
    if ex.lower() in ("bun.exe", "launcher.exe", "electrobun.exe", "conhost.exe", "windowsterminal.exe"):
        print(f"  hwnd={hwnd} title={title!r} cls={cls!r} pid={pid} exe={ex} vis={vis}")

print("\n--- 所有可见且有标题的窗口（人类可见的那些）---")
for hwnd, title, cls, pid, vis in rows:
    if vis and title:
        print(f"  hwnd={hwnd} title={title!r} cls={cls!r} pid={pid} exe={exe_of(pid)}")
