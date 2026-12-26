"""清理孤儿控制台宿主（conhost.exe / OpenConsole.exe），回收被吃掉的内存。

背景（2026-12-21 实测）：本机有 ~200 个 conhost.exe + ~40 个 OpenConsole.exe，
其中大量父进程已死（进程被 taskkill 后 conhost 残留），合计占用
10.86GB + 7.68GB = 18.5GB → 物理内存只剩 0.6GB 可用 → daemon 拉起的
子进程（pytest/git/python）分配不到内存 → **秒退 rc=5 且无输出**，
fitness 裁判被判「进程劣化」→ daemon 自愈退出 → 自进化永远跑不起来。

只杀**父进程已死**的孤儿宿主；父进程还活着的控制台一律不动
（那是 WorkBuddy 自己的终端/后端，杀了会打断用户界面）。
"""
from __future__ import annotations

import subprocess
import sys
import time

import psutil

TARGETS = ("conhost.exe", "openconsole.exe")


def main() -> int:
    victims = []
    freed = 0.0
    for p in psutil.process_iter(["pid", "name", "ppid", "memory_info"]):
        try:
            name = (p.info["name"] or "").lower()
            if name not in TARGETS:
                continue
            rss = p.info["memory_info"].rss / 2 ** 30
            ppid = p.info["ppid"]
            parent_alive = False
            try:
                parent_alive = psutil.pid_exists(ppid)
            except Exception:
                parent_alive = False
            if parent_alive:
                continue  # 活控制台：不动
            victims.append((p.info["pid"], name, rss))
            freed += rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    print(f"孤儿控制台宿主 {len(victims)} 个，合计 RSS {freed:.2f} GB")
    killed = 0
    for pid, name, rss in victims:
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, timeout=20)
            killed += 1
        except Exception as exc:  # noqa: BLE001
            print(f"  杀 {name} pid={pid} 失败: {exc}")
    print(f"已尝试清理 {killed} 个")
    time.sleep(3)

    vm = psutil.virtual_memory()
    print(f"清理后：物理可用 {vm.available / 2 ** 30:.2f} GB，使用率 {vm.percent:.0f}%")
    left = 0
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            if (p.info["name"] or "").lower() in TARGETS:
                left += 1
        except Exception:
            pass
    print(f"剩余控制台宿主进程 {left} 个")
    return 0


if __name__ == "__main__":
    sys.exit(main())
