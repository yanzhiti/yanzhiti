"""子进程自检：区分「代码/环境真错误」与「环境层拒绝进程创建」。

2026-12-22 实测取证（本机多组对照矩阵 + daemon 日志）：
daemon 长跑后会进入一种**不可逆**状态——所有 spawn 出来的子进程立即退出
（returncode=5 / stdout+stderr **全空** / 耗时 <0.05s），连 `python -c print()`
都失效；只有全新进程能恢复。该状态下：

  - 导入检查（py_compile）报「导入检查失败: 」（**错误信息为空**）
  - fitness 裁判判「进程劣化」→ 自愈退出
  - git 还原失败 → 检查点回滚不生效
  - 源码进化 100% 失败 → 归档零采纳

症状与「代码有错」截然不同：真实语法错误**必带 stderr 文本**，耗时也不会是
0.02 秒。本模块提供统一判定，供 compilation_guard / rsi_daemon / fitness_judge
复用，避免把环境故障误记成代码缺陷（那会污染失败签名并制造假失败记录）。

判定签名：rc != 0 且 stdout/stderr 全空 且 耗时 < 2s。
"""
from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# 环境层拒绝的签名阈值
ENV_REJECT_MAX_DUR = 2.0  # 秒：真编译错误至少要解析源码，不会是 0.02s


@dataclass
class SpawnCheck:
    """一次子进程探针的结果。"""

    ok: bool
    label: str = ""
    rc: Optional[int] = None
    dur: float = 0.0
    stdout: str = ""
    stderr: str = ""
    env_rejected: bool = False

    @property
    def detail(self) -> str:
        if self.ok:
            return f"{self.label} ok ({self.dur:.2f}s)"
        if self.env_rejected:
            return (f"{self.label} 被环境拒绝(rc={self.rc} 空输出 "
                    f"耗时{self.dur:.2f}s)")
        return f"{self.label} 失败(rc={self.rc} {self.stderr.strip()[:120]})"

    @property
    def summary(self) -> str:
        """写进心跳/日志的短摘要。"""
        if self.ok:
            return f"{self.label}:ok"
        if self.env_rejected:
            return f"{self.label}:env_rejected(rc={self.rc})"
        return f"{self.label}:fail(rc={self.rc})"


def looks_env_rejected(
    rc: Optional[int],
    stdout: str = "",
    stderr: str = "",
    dur: float = 0.0,
) -> bool:
    """判定一次子进程失败是否属于「环境层拒绝进程创建」。

    签名：非零返回码 + 输出全空 + 耗时极短。
    真实错误（语法错误、git 冲突、pytest 失败）一定会往 stderr 写文本。
    """
    if rc is None or rc == 0:
        return False
    if (stdout or "").strip() or (stderr or "").strip():
        return False
    return dur < ENV_REJECT_MAX_DUR


def _run(cmd: list[str], label: str, cwd: Optional[str], timeout: float) -> SpawnCheck:
    t0 = time.monotonic()
    try:
        r = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except Exception as exc:  # noqa: BLE001
        dur = time.monotonic() - t0
        return SpawnCheck(ok=False, label=label, rc=None, dur=dur,
                          stderr=f"{type(exc).__name__}: {exc}")
    dur = time.monotonic() - t0
    rejected = looks_env_rejected(r.returncode, r.stdout, r.stderr, dur)
    return SpawnCheck(
        ok=(r.returncode == 0),
        label=label,
        rc=r.returncode,
        dur=dur,
        stdout=(r.stdout or "")[:400],
        stderr=(r.stderr or "")[:400],
        env_rejected=rejected,
    )


def probe_python(timeout: float = 10.0, cwd: Optional[str] = None) -> SpawnCheck:
    """探测「能否创建子进程」——解释器自举，不依赖外部可执行文件。"""
    return _run(
        [sys.executable, "-c", "import sys; sys.stdout.write('ok')"],
        "python", cwd, timeout,
    )


def probe_git(project_root: str, timeout: float = 15.0) -> SpawnCheck:
    """探测外部可执行文件（git）能否被创建——daemon 依赖它做检查点/回滚。"""
    return _run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        "git", project_root, timeout,
    )


def run_spawn_selfcheck(
    project_root: str,
    with_git: bool = True,
    timeout: float = 15.0,
) -> SpawnCheck:
    """综合自检：先 python 再 git，任一失败即失败。

    返回的 SpawnCheck.env_rejected 表示「环境层拒绝」，调用方应据此重启
    守护进程而不是把失败归因到代码。
    """
    py = probe_python(timeout=timeout, cwd=project_root)
    if not py.ok:
        return py
    if not with_git:
        return py
    git = probe_git(project_root, timeout=timeout)
    if not git.ok:
        return git
    return py
