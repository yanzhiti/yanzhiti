"""Windows 控制台策略工具。

⚠️ 2026-12-22 实测教训（本文件曾是一个**有害**的实现）
------------------------------------------------------
旧版实现：给 ``subprocess.Popen.__init__`` 打全局补丁，默认给所有子进程加
``CREATE_NO_WINDOW``（0x08000000），理由是「无控制台的父进程拉起控制台
程序时会新建 conhost.exe → 泄漏」。

那个**理由是对的**（实测：脱离进程里连续 30 次 git → conhost +60，历史峰值
801 个孤儿 conhost ≈ 6.37 GB 物理内存）。但**那个解法是错的**：

实测矩阵（每组 10~30 次 ``git rev-parse HEAD``，全在本机跑）——

    P1 前台 + 无补丁                    → git 30/30 全绿
    P2 前台 + 有补丁                    → git 30/30 全绿
    P3 DETACHED + 无补丁                → git 30/30 全绿（但 conhost 泄漏）
    P4 DETACHED + 启动时带 NO_WINDOW     → git 30/30 全绿（但 conhost 泄漏）
    P5 DETACHED + 运行时全局 NO_WINDOW  → **前 4~7 次成功后连续全 rc=5**  ← 元凶
    C  CREATE_NEW_CONSOLE               → git 30/30 全绿，**conhost 增量 0**
    D  CREATE_NEW_CONSOLE | NEW_PGROUP  → git 30/30 全绿，**conhost 增量 0**

「rc=5 / stderr 全空 / 耗时 0.02s」= 子进程被立刻拒绝（ERROR_ACCESS_DENIED
语义），不是 git 自己的错误风格（git 报错必带 stderr）。它同时打掉了：

  * 导入检查 → 「编译检查失败: 导入检查失败: 」(错误信息为空) → 源码进化
    **全部失败** → 归档 12-21 零采纳
  * fitness 裁判 → 判「裁判进程劣化」→ daemon 自愈退出 → watchdog 再拉 →
    死循环
  * git checkout → 检查点回滚/还原失败

**正解**：让 daemon **自己拥有控制台** —— 以
``CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP`` 启动（见
``rsi_detached_launch.py::FLAGS`` 与 ``rsi_watchdog.py``）。其子进程默认继承
该控制台 → 既不新建 conhost（增量 0），又不会被拒绝（git 全绿）。
子进程不会弹窗：CPython 默认 ``startupinfo`` 用 ``SW_HIDE``。

因此本模块现在**只提供诊断**，不再提供全局补丁安装；``install_no_window()``
保留但默认拒绝执行，必须显式 ``force=True`` 才会安装（避免有人误用重现
rc=5）。
"""
from __future__ import annotations

import sys

_FLAG_NAME = "_yzt_no_window"


def install_no_window(force: bool = False) -> bool:
    """给本进程内后续创建的子进程默认加 CREATE_NO_WINDOW。

    **默认拒绝**：实测该全局补丁在「脱离进程」下会让所有子进程在若干次成功
    后连续 rc=5 空输出（见模块 docstring 的 P5 行），是自进化跑不起来的
    直接元因。真正的解法是让 daemon 以 CREATE_NEW_CONSOLE 启动。

    返回 True 表示已安装；False 表示未安装（非 Windows / 已装过 / 未 force）。
    """
    if not force:
        return False
    if sys.platform != "win32":
        return False
    import subprocess

    if getattr(subprocess.Popen, _FLAG_NAME, False):
        return False

    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    original_init = subprocess.Popen.__init__

    def _init(self, args=None, *rest, **kwargs):  # type: ignore[no-untyped-def]
        flags = kwargs.get("creationflags") or 0
        kwargs["creationflags"] = flags | flag
        return original_init(self, args, *rest, **kwargs)

    subprocess.Popen.__init__ = _init  # type: ignore[method-assign]
    setattr(subprocess.Popen, _FLAG_NAME, True)
    return True


def console_host_count() -> int:
    """当前系统里 conhost.exe / OpenConsole.exe 的数量（诊断用）。"""
    total = 0
    try:
        import psutil

        for p in psutil.process_iter(["name"]):
            try:
                if (p.info["name"] or "").lower() in ("conhost.exe", "openconsole.exe"):
                    total += 1
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    return total
