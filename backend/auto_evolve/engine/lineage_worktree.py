# -*- coding: utf-8 -*-
"""P1-5（2026-12-23）：父代代码状态隔离评估 —— 真分支 / git worktree。

## 为什么存在

HGM 采到父代后只把 ``parent_id`` 挂到归档条目上，候选的 ``modify_source_diff``
仍然叠在 live master 工作树上 —— `code_commit` 只记录、没被用起来，
「谱系树」还不是 **代码树**。

本模块提供隔离评估的三块砖（调用方 = ``rsi_loop._adopt_and_archive``）：

1. ``create_candidate_worktree(repo, sha)``：``git worktree add --detach`` 把
   父代 commit checkout 到 ``<repo>/.yanzhiti-data/worktrees/<短sha>-<pid>-<序号>``
   （``.yanzhiti-data/`` 是仓库 gitignore 的运行数据目录，不污染源码树 /
   ``git status``）；失败返回 ``None``，调用方回退现状 live 路径，不阻断进化；
2. ``evaluation_root_scope(...)``：把「执行器 / 验收裁判 / 回归门」的 root
   临时指到 worktree 根，退出必还原（异常也不漏）；
3. ``merge_worktree_changes_to_main(...)``：机器四件套**通过后**才把 worktree
   里真实改动的目标文件合回主树（主树已前进 / 冲突 → 拒绝合并，绝不静默覆盖）。

实测（本仓库：.git 3.4GB / 10078 tracked / 353MB 工作树）：
``git worktree add --detach`` ≈ 4.1s，``git worktree remove --force`` ≈ 0.8s —— 可用。
"""
from __future__ import annotations

import itertools
import logging
import os
import re
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

logger = logging.getLogger("yzt.engine.lineage_worktree")

#: worktree 落点（相对主仓根）：运行时数据目录，已被 .gitignore 忽略，
#: 不会让主仓 ``git status --porcelain`` 多出未跟踪条目，也不进源码树。
WORKTREE_REL_DIR = os.path.join(".yanzhiti-data", "worktrees")
#: 环境变量可覆盖 worktree 根目录（默认在主仓内，供测试/换盘用）
WORKTREE_DIR_ENV = "YZT_LINEAGE_WORKTREE_DIR"

_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_SEQ = itertools.count(1)


def _git_run(repo_root: str, args: list[str], timeout: int = 120) -> tuple[int, str, str]:
    """在 repo_root 下跑 git。返回 (rc, stdout, stderr)；异常也归到 rc=-1。"""
    try:
        proc = subprocess.run(
            ["git"] + list(args), cwd=str(repo_root),
            capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except Exception as exc:  # noqa: BLE001
        return -1, "", str(exc)


def is_usable_parent_commit(repo_root: str, commit_sha: str) -> bool:
    """父代 ``code_commit`` 是否可走 worktree 隔离：形态合法 + 对象存在 + != HEAD。"""
    sha = str(commit_sha or "").strip()
    if not _SHA_RE.match(sha):
        return False
    root = os.path.abspath(str(repo_root or "") or ".")
    rc, full, _err = _git_run(
        root, ["rev-parse", "--verify", "--quiet", sha + "^{commit}"], timeout=30,
    )
    if rc != 0 or not full:
        return False
    rc2, head, _err2 = _git_run(root, ["rev-parse", "HEAD"], timeout=30)
    if rc2 != 0 or not head:
        return False
    return full != head


def _worktree_base(repo_root: str) -> str:
    override = os.environ.get(WORKTREE_DIR_ENV, "").strip()
    if override:
        return override
    return os.path.join(repo_root, WORKTREE_REL_DIR)


def _safe_label(label: str) -> str:
    return "".join(ch for ch in str(label or "") if ch.isalnum() or ch in "_-")[:24]


def _seed_eval_data(main_root: str, wt_path: Path) -> bool:
    """把主树的 fitness **基线快照**复制进 worktree 的 ``.yanzhiti-data/fitness``。

    为什么必须复制基线：worktree 是全新 checkout，``.yanzhiti-data`` 不被 git
    跟踪 → ``FitnessJudge(wt)`` 找不到 ``baseline_*.json`` 会现场跑测试
    「改后建基线」：baseline == 改动后状态 → 新失败恒 0、无 seen 历史 →
    verdict 恒 NEUTRAL → 机器门永远拒 —— 等于把 worktree 分支做成一堵
    把一切卡死的假门。主树没有基线（新环境）时不强制（与 live 行为一致）。
    """
    src_dir = Path(main_root) / ".yanzhiti-data" / "fitness"
    dst_dir = wt_path / ".yanzhiti-data" / "fitness"
    if not src_dir.is_dir():
        return True
    try:
        baselines = sorted(src_dir.glob("baseline_*.json"))
    except OSError:
        baselines = []
    if not baselines:
        return True
    try:
        dst_dir.mkdir(parents=True, exist_ok=True)
        for p in baselines:
            shutil.copy2(str(p), str(dst_dir / p.name))
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "[P1-5 worktree] fitness 基线复制失败（worktree 评测不可靠，放弃隔离回退 live）: %s",
            exc,
        )
        return False
    logger.info("[P1-5 worktree] 已复制 %d 个 fitness 基线到 worktree", len(baselines))
    return True


def create_candidate_worktree(
    repo_root: str,
    commit_sha: str,
    label: str = "",
    timeout: int = 180,
) -> Optional[Path]:
    """把 ``commit_sha`` checkout 到隔离 worktree；任何失败返回 ``None``（不抛）。

    绝不碰主仓 HEAD / 暂存区 / 工作树：``git worktree add --detach`` 只新增
    ``.git/worktrees/<name>`` 元数据与一个 detached 工作树。
    """
    sha = str(commit_sha or "").strip()
    if not _SHA_RE.match(sha):
        logger.warning("[P1-5 worktree] 非法 commit sha: %r → 回退 live", sha[:60])
        return None
    root = os.path.abspath(str(repo_root or "") or ".")
    if not root:
        return None
    base = _worktree_base(root)
    try:
        os.makedirs(base, exist_ok=True)
    except OSError as exc:
        logger.warning("[P1-5 worktree] 无法创建 worktree 根目录 %s: %s → 回退 live", base, exc)
        return None
    tag = _safe_label(label)
    name = f"{sha[:8]}-{os.getpid()}-{next(_SEQ)}" + (f"-{tag}" if tag else "")
    dst = Path(base) / name
    t0 = time.monotonic()
    rc, _out, err = _git_run(
        root, ["worktree", "add", "--detach", str(dst), sha], timeout=timeout,
    )
    elapsed = time.monotonic() - t0
    if rc != 0:
        logger.warning(
            "[P1-5 worktree] git worktree add 失败(rc=%s, %.1fs): %s → 回退 live",
            rc, elapsed, (err or "")[:200],
        )
        # 失败可能留下半成品目录 / 元数据：清干净，别让后续 worktree list 残渣
        remove_worktree(root, str(dst))
        return None
    if not _seed_eval_data(root, dst):
        remove_worktree(root, str(dst))
        return None
    logger.info(
        "[P1-5 worktree] 父代 commit %s 已 checkout 到 %s（%.2fs）",
        sha[:12], dst, elapsed,
    )
    return dst


def remove_worktree(repo_root: str, path: Any, timeout: int = 120) -> bool:
    """清理 worktree：``git worktree remove --force`` + ``prune``；失败再 rmtree。"""
    p = str(path or "")
    if not p:
        return False
    root = os.path.abspath(str(repo_root or "") or ".")
    rc, _out, _err = _git_run(root, ["worktree", "remove", "--force", p], timeout=timeout)
    if rc != 0 and os.path.isdir(p):
        shutil.rmtree(p, ignore_errors=True)
    _git_run(root, ["worktree", "prune"], timeout=60)
    gone = not os.path.exists(p)
    if not gone:
        logger.warning("[P1-5 worktree] 清理未完成（目录仍在）: %s", p)
    return gone


@contextmanager
def candidate_worktree(
    repo_root: str, commit_sha: str, label: str = "",
) -> Iterator[Optional[Path]]:
    """with 包裹：成功 yield worktree Path，失败 yield None；退出必清理（含异常路径）。"""
    path = create_candidate_worktree(repo_root, commit_sha, label=label)
    try:
        yield path
    finally:
        if path is not None:
            remove_worktree(repo_root, str(path))


@contextmanager
def evaluation_root_scope(
    executor: Any,
    regression_gate: Any,
    wt_root: str,
    main_root: str = "",
) -> Iterator[None]:
    """把执行器 / 裁判 / 回归门的 root 临时指到 worktree 根，退出必还原。

    - ``executor.project_root``（AgentSourceEvolutionExecutor / 根感知替身）
    - ``executor._tools.root``（agent 感知工具，只读读盘）
    - ``executor.base_executor`` 的可注入 root（``EvolutionExecutor.set_evaluation_root``）
    - ``executor._fitness_judge`` → 指到 worktree 根的 FitnessJudge（非该类则原地换 ``project_root``）
    - ``regression_gate._root``（执行前快照 / 检查点 / 外科回滚的根）

    只换可变状态、不重建 executor；还原放在 ``_undo`` 栈里，任一步异常也回滚。
    """
    wt = str(wt_root or "")
    _undo: list[Any] = []

    def _set_attr(obj: Any, attr: str, new: Any) -> bool:
        if obj is None or not hasattr(obj, attr):
            return False
        try:
            old = getattr(obj, attr)
            setattr(obj, attr, new)
        except Exception:  # noqa: BLE001
            return False
        _undo.append(lambda o=obj, a=attr, v=old: setattr(o, a, v))
        return True

    try:
        if executor is not None and wt:
            # 1) 执行器自身 root + agent 感知工具 root
            _set_attr(executor, "project_root", wt)
            _set_attr(getattr(executor, "_tools", None), "root", wt)
            # 2) base_executor（EvolutionExecutor）的可注入 root（默认行为不变）
            base = getattr(executor, "base_executor", None)
            if base is not None and hasattr(base, "set_evaluation_root"):
                _old_base = getattr(base, "_eval_root_override", "")
                base.set_evaluation_root(wt)
                _undo.append(lambda b=base, v=_old_base: b.set_evaluation_root(v))
            # 3) 执行器持有的验收裁判 → 换成指到 worktree 根的裁判
            judge = getattr(executor, "_fitness_judge", None)
            if judge is not None:
                from .fitness_judge import FitnessJudge
                if isinstance(judge, FitnessJudge):
                    _new_judge = FitnessJudge(
                        wt,
                        python_exe=getattr(judge, "python_exe", None),
                        data_dir=os.path.join(wt, ".yanzhiti-data"),
                        enabled=bool(getattr(judge, "enabled", True)),
                    )
                    _set_attr(executor, "_fitness_judge", _new_judge)
                else:
                    _set_attr(judge, "project_root", wt)
        if regression_gate is not None and wt and hasattr(regression_gate, "_root"):
            _old_root = regression_gate._root
            regression_gate._root = Path(wt)
            _undo.append(lambda g=regression_gate, v=_old_root: setattr(g, "_root", v))
        yield
    finally:
        while _undo:
            fn = _undo.pop()
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[P1-5 worktree] 还原 root 失败（继续还原其余）: %s", exc)


def merge_worktree_changes_to_main(
    *,
    main_root: str,
    worktree_root: str,
    rel_files: Iterable[str],
    before_map: dict[str, str],
    after_map: dict[str, str],
) -> tuple[bool, str]:
    """机器四件套**通过后**，把 worktree 里真实改动的目标文件合回主树。

    两道保护：
      1. 只合并 ``after != before`` 且 worktree 里确实存在的 .py 目标文件
         （没改的文件一行不动，主树零扰动）；
      2. 主树目标文件的**当前内容**必须仍等于 worktree 改前内容（``before_map``）
         —— 否则说明主树在父代 commit 之后已经前进（别人的提交 / 未提交修复），
         直接覆盖会静默回退别人的更新 → 拒绝合并（冲突），候选按未采纳归档。
    写入用原始字节复制：不做换行归一，避免把 CRLF 工作树改成 LF 制造整文件 diff。
    """
    main = os.path.abspath(str(main_root or ""))
    wt = os.path.abspath(str(worktree_root or ""))
    if not main or not wt:
        return False, "worktree_merge_no_root"
    _before = before_map or {}
    _after = after_map or {}
    change: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in rel_files or []:
        rel = str(raw or "").replace("\\", "/").strip()
        while rel.startswith("./"):
            rel = rel[2:]
        if not rel or not rel.endswith(".py") or rel in seen:
            continue
        if os.path.isabs(rel) or ".." in rel.split("/"):
            continue
        seen.add(rel)
        aft = _after.get(rel)
        bef = _before.get(rel, "")
        if aft is None or aft == bef:
            continue
        if not os.path.isfile(os.path.join(wt, rel)):
            continue  # worktree 里已无此文件（删除/未落地）→ 保守不合并
        change.append((rel, bef))
    if not change:
        return False, "worktree_merge_no_net_changes"

    # ① 冲突检查（全部通过才落盘；一个冲突整批拒绝）
    for rel, bef in change:
        mp = os.path.join(main, rel)
        if not os.path.exists(mp):
            if bef != "":
                return False, "worktree_merge_conflict:main_missing:" + rel[:80]
            continue
        try:
            with open(mp, "r", encoding="utf-8", errors="replace") as fh:
                cur = fh.read()
        except OSError as exc:
            return False, ("worktree_merge_read_failed:" + rel[:60] + ":" + str(exc))[:200]
        if cur != bef:
            return False, "worktree_merge_conflict:main_diverged:" + rel[:80]

    # ② 写回主树（失败则按原字节回滚已写文件）
    written: list[tuple[str, Optional[bytes]]] = []
    try:
        for rel, _bef in change:
            src = os.path.join(wt, rel)
            dst = os.path.join(main, rel)
            with open(src, "rb") as fh:
                data = fh.read()
            orig: Optional[bytes] = None
            if os.path.exists(dst):
                with open(dst, "rb") as fh:
                    orig = fh.read()
            parent_dir = os.path.dirname(dst)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            with open(dst, "wb") as fh:
                fh.write(data)
            written.append((rel, orig))
    except Exception as exc:  # noqa: BLE001
        for rel, orig in reversed(written):
            dst = os.path.join(main, rel)
            try:
                if orig is None:
                    if os.path.exists(dst):
                        os.remove(dst)
                else:
                    with open(dst, "wb") as fh:
                        fh.write(orig)
            except Exception as rb_exc:  # noqa: BLE001
                logger.error("[P1-5 worktree] 合并失败后回滚 %s 也失败: %s", rel, rb_exc)
        return False, ("worktree_merge_write_failed:" + str(exc))[:200]

    logger.info(
        "[P1-5 worktree] 机器门通过 → 合回主树 %d 个文件: %s",
        len(written), [rel for rel, _ in written],
    )
    return True, "merged"


__all__ = [
    "WORKTREE_REL_DIR",
    "WORKTREE_DIR_ENV",
    "is_usable_parent_commit",
    "create_candidate_worktree",
    "remove_worktree",
    "candidate_worktree",
    "evaluation_root_scope",
    "merge_worktree_changes_to_main",
]