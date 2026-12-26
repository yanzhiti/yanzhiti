# -*- coding: utf-8 -*-
"""Git检查点与回滚（GitCheckpoint）— 进化前创建检查点，失败时回滚。

参考 XINGZIERAI44 的 GitManager，为 YANZHITI 源码自进化提供：
1. 进化前检查点：git commit 创建快照
2. 进化后提交：git commit 记录变更
3. 失败回滚：git reset --hard 恢复到检查点
4. 检查点管理：列出/清理历史检查点

设计原则：
- 原子性：检查点创建失败则阻止进化
- 安全性：回滚前确认工作目录状态
- 可追溯：每次进化都有对应的git commit
- 轻量级：未提交的tracked变更直接纳入检查点commit
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("yzt.engine.git_checkpoint")


class CheckpointStatus(str, Enum):
    """检查点状态。"""
    CREATED = "created"       # 检查点已创建
    APPLIED = "applied"       # 变更已应用
    COMMITTED = "committed"   # 变更已提交
    ROLLED_BACK = "rolled_back"  # 已回滚
    FAILED = "failed"         # 操作失败


@dataclass
class CheckpointInfo:
    """检查点信息。"""
    commit_hash: str          # git commit hash
    message: str              # commit message
    timestamp: str            # 创建时间
    status: CheckpointStatus = CheckpointStatus.CREATED
    files_changed: List[str] = field(default_factory=list)


class GitCheckpoint:
    """Git检查点与回滚管理器。

    使用方法：
        gc = GitCheckpoint(project_root="/path/to/project")

        # 创建检查点
        cp = gc.create_checkpoint("evolve: fix chat handler")
        if not cp:
            print("检查点创建失败，阻止进化")

        # ... 应用代码变更 ...

        # 提交变更
        gc.commit_changes(cp, files=["src/xxx.py"])

        # 如果失败，回滚
        gc.rollback(cp)
    """

    # 检查点commit message前缀
    PREFIX = "[yzt-evolve]"

    def __init__(self, project_root: str) -> None:
        self.project_root = Path(project_root)
        self._current_checkpoint: Optional[CheckpointInfo] = None

    # ============================================================
    # 核心操作
    # ============================================================

    # ============================================================
    # ============================================================
    # 变更路径查询（**不解析 porcelain 状态列**，避开 strip 陷阱）
    # ============================================================
    # ⚠️ 坑（2026-10-07 实测）：``_git_cmd`` 返回前做了 ``stdout.strip()``。
    # porcelain 未暂存行形如 ``' M auto_evolve/x.py'``，strip 会连**行首表示
    # "未暂存"的那个空格**一起吃掉，变成 ``'M auto_evolve/x.py'``；
    # 此时再用 ``line[:2]`` / ``line[3:]`` 切片解析，会得到 ``'uto_evolve/x.py'``
    # ——丢失首字符。该 bug 曾被当作纯显示问题放过，实则会让护栏把路径判错
    # （误判"外来暂存"→无谓拒绝；或漏判→真正的边界污染反而看不见）。
    # 故本类内一律改用 ``git diff --name-only``：输出就是纯路径列表，无状态列。

    def _tracked_modified_paths(self) -> List[str]:
        """相对 HEAD 有差异（工作区或暂存区）的 tracked 路径，不含 untracked。"""
        out = self._git_cmd(["diff", "--name-only", "-z", "HEAD"])
        return [p.strip() for p in (out or "").split("\0") if p.strip()]

    def _staged_paths(self) -> List[str]:
        """已入暂存区（相对 HEAD 有暂存差异）的路径。"""
        out = self._git_cmd(["diff", "--cached", "--name-only", "-z", "HEAD"])
        return [p.strip() for p in (out or "").split("\0") if p.strip()]

    def _isolate_alien_stage(self, scope: List[str]) -> Tuple[bool, List[str]]:
        """把暂存区中不属于本次作用域的路径 unstage（只动暂存区，不动工作区）。

        根治「外部循环 git add -u 周期性把无关文件卷进暂存区」的干扰源：

        - 外来改动只 unstage（``git reset HEAD --``），工作区内容**原样保留**，
          绝不丢失用户/其它组件的在途工作；
        - 返回 ``(是否干净, 被隔离的路径)``；隔离失败（无法清空）返回 False。

        严格模式 ``YZT_EVOLVE_STRICT_ALIEN_STAGE=1`` 下改为 fail-closed：
        一经检出外来暂存即拒绝，保留给需要绝对边界的场景。旧开关
        ``YZT_EVOLVE_ALLOW_ALIEN_STAGE=1``（强制放行连坐）已废弃，勿再使用。
        """
        import os as _os

        norm = set()
        for f in scope:
            rel = str(f).replace("\\", "/")
            rel = rel[2:] if rel[:2] == "./" else rel
            norm.add(rel)

        alien = [p for p in self._staged_paths() if p not in norm]
        if not alien:
            return True, []

        if _os.environ.get("YZT_EVOLVE_STRICT_ALIEN_STAGE", "") == "1":
            logger.error(
                "[GitCheckpoint] 严格模式：暂存区存在不属于本次进化的改动，"
                "拒绝建检查点: %s", ", ".join(alien[:8]),
            )
            return False, alien

        logger.warning(
            "[GitCheckpoint] 隔离 %d 个外来暂存改动（unstage，工作区内容保留）: %s",
            len(alien), ", ".join(alien[:8]),
        )
        self._git_cmd(["reset", "HEAD", "--"] + alien)
        still = [p for p in self._staged_paths() if p not in norm]
        if still:
            logger.error(
                "[GitCheckpoint] 外来暂存隔离失败，仍残留: %s", ", ".join(still[:8]),
            )
            return False, alien
        return True, alien

    def create_checkpoint(
        self,
        description: str = "",
        files: Optional[List[str]] = None,
    ) -> Optional[CheckpointInfo]:
        """创建进化前的检查点。

        安全模型（2026-10-07 修订：**限定作用域**，不再一刀切拒绝脏树）。

        旧行为两种极端都不可接受：
        - 原实现：脏树时 ``git add -u`` 把**全仓库**未提交改动收进
          ``[yzt-evolve]`` 检查点 commit，回滚时会连同用户工作一起重置；
        - 2026-10-06 第一版护栏：脏树一律 fail-closed 拒绝 —— 安全，但把
          真进化这件事本身也否决了（尤其当脏的只是未跟踪临时文件时）。

        本实现取两者之长：**只快照本次进化真正要碰的文件**。
        逐个检查目标文件：若它本身已含未提交改动，才单独 ``git add`` 它进
        检查点 commit（如此回滚能还原到含他人未提交改动的那一版内容）；
        非目标文件哪怕脏着，也一行不动、不进暂存区、不进 commit。

        Args:
            description: 进化描述
            files: 本次进化将修改的相对路径清单（**强烈建议显式传入**，
                作用域的唯一依据；不传则退化为纯锚点 commit，仍安全，
                但对脏目标文件的回滚保真度下降）

        Returns:
            CheckpointInfo 或 None（创建失败）
        """
        # 1. 检查git仓库
        if not self._is_git_repo():
            logger.error("[GitCheckpoint] 不是git仓库: %s", self.project_root)
            return None

        # 2. 归一化作用域（Windows 路径 → 仓库相对 posix 路径）
        scope: List[str] = []
        for f in (files or []):
            rel = str(f).replace("\\", "/")
            rel = rel[2:] if rel[:2] == "./" else rel
            if rel and ".." not in rel.split("/") and rel not in scope:
                scope.append(rel)

        # 3. 脱离 master 建快照（2026-12-23 P0 改造）：
        #    旧实现在 master 上做 `git commit` / `--allow-empty`，导致近 2711 个
        #    [yzt-evolve] 提交里 86% 是 0 文件空锚点，淹没人工历史；同时为了快照
        #    脏文件去动用户的暂存区。
        #    现改为：用**临时 GIT_INDEX_FILE** + `read-tree` / `write-tree` /
        #    `commit-tree` 构造快照 commit 对象，并挂到独立命名空间
        #    `refs/yzt-evolve/checkpoints/`（防 gc 回收），**完全不碰真实暂存区、
        #    不移动 HEAD、不在 master 产生任何提交**。
        #    回滚仍用 `git checkout <commit_hash> -- <files>`，接口与语义不变。
        base_head = self._git_cmd(["rev-parse", "HEAD"])
        if not base_head:
            logger.error("[GitCheckpoint] 无法读取 HEAD，检查点失败（阻止进化）")
            return None

        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        msg = f"{self.PREFIX} checkpoint before: {description or 'evolution'}"
        commit_hash = self._build_detached_snapshot(base_head, scope, msg)

        if not commit_hash:
            logger.error("[GitCheckpoint] 快照对象创建失败，阻止进化")
            return None

        info = CheckpointInfo(
            commit_hash=commit_hash,
            message=msg,
            timestamp=timestamp,
            status=CheckpointStatus.CREATED,
            files_changed=scope,
        )
        self._current_checkpoint = info
        logger.info(
            "[GitCheckpoint] 检查点创建成功: %s (%s)",
            commit_hash[:8], description,
        )
        return info

    def _build_detached_snapshot(
        self, base_head: str, scope: List[str], msg: str,
    ) -> Optional[str]:
        """在临时索引上构造快照 commit 对象，不动真实 index 与 HEAD。

        Returns: 快照 commit SHA；任一步失败返回 None（调用方 fail-closed 阻止进化）。
        """
        import os
        import tempfile

        fd, tmp_idx = tempfile.mkstemp(prefix="yzt_ckpt_idx_")
        os.close(fd)
        try:
            os.unlink(tmp_idx)  # git 需要自行创建 index 文件
        except OSError:
            pass

        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = tmp_idx

        def _run(args: List[str], stdin_text: Optional[str] = None) -> Optional[str]:
            try:
                proc = subprocess.run(
                    ["git"] + args, cwd=str(self.project_root),
                    input=stdin_text, capture_output=True, text=True,
                    timeout=30, encoding="utf-8", errors="replace", env=env,
                )
                if proc.returncode == 0:
                    return proc.stdout.strip()
                logger.warning(
                    "[GitCheckpoint] plumbing git %s → rc=%d stderr=%r",
                    " ".join(args[:3]), proc.returncode, proc.stderr.strip()[:200],
                )
                return None
            except Exception as exc:  # noqa: BLE001
                logger.warning("[GitCheckpoint] plumbing 异常: %s", exc)
                return None

        try:
            if _run(["read-tree", base_head]) is None:
                return None
            # 过滤「进化前尚不存在」的目标（如本次要新建的文件）：
            # 它们本就不在快照里，强行 git add 会报 pathspec did not match 导致假失败。
            existing_scope = []
            for _rel in scope:
                on_disk = (self.project_root / _rel).exists()
                in_head = _run(["cat-file", "-e", f"{base_head}:{_rel}"]) is not None
                if on_disk or in_head:
                    existing_scope.append(_rel)
            if existing_scope:
                payload = "\0".join(existing_scope) + "\0"
                if _run(
                    ["add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul"],
                    stdin_text=payload,
                ) is None:
                    return None
            tree_sha = _run(["write-tree"])
            if not tree_sha:
                return None
            snap_sha = _run([
                "commit-tree", tree_sha, "-p", base_head, "-m", msg,
            ])
            if not snap_sha:
                return None
            # 挂到独立 ref 命名空间防垃圾回收（失败不致命：commit 对象已在对象库中）
            ref_name = (
                f"refs/yzt-evolve/checkpoints/"
                f"{int(time.time())}-{snap_sha[:10]}"
            )
            _run(["update-ref", ref_name, snap_sha])
            return snap_sha
        finally:
            for _p in (tmp_idx, tmp_idx + ".lock"):
                try:
                    if os.path.exists(_p):
                        os.unlink(_p)
                except OSError:
                    pass

    def _assert_commit_boundary(self, commit_hash: str, allow: set) -> None:
        """提交事后绊线：确认该 commit 只碰了允许清单内的路径。

        越界只告警不回滚（回滚半径更难控），但会在日志留下可检索证据。
        """
        if not allow:
            return
        out = self._git_cmd([
            "show", "--pretty=format:", "--name-only", commit_hash,
        ])
        touched = {ln.strip() for ln in (out or "").splitlines() if ln.strip()}
        if not touched:
            return
        extra = touched - allow
        if extra:
            logger.warning(
                "[GitCheckpoint] 检查点commit越界：超出作用域的路径 %s",
                ", ".join(sorted(extra)[:8]),
            )

    def commit_changes(
        self,
        checkpoint: CheckpointInfo,
        files: Optional[List[str]] = None,
        description: str = "",
    ) -> bool:
        """提交进化后的变更。

        Args:
            checkpoint: 检查点信息
            files: 变更文件列表（None=全部）
            description: 变更描述

        Returns:
            是否提交成功
        """
        # 添加文件到暂存区
        # 护栏（2026-10-06）：禁止 `git add -A`。
        # 旧行为在 files 为空时 `git add -A`，会把本轮之外的一切新增/变更
        # （包括用户正在写的未跟踪文件）一并提交进 [yzt-evolve] applied commit，
        # 既污染提交边界，也让回滚半径不可控。改为 fail-closed：
        # 必须显式给出待提交文件清单，否则拒绝提交。
        if not files:
            logger.error(
                "[GitCheckpoint] commit_changes 未指定 files，拒绝执行 "
                "`git add -A`（避免吞掉用户未跟踪/无关改动）"
            )
            checkpoint.status = CheckpointStatus.FAILED
            return False

        # 提交前再隔离一次：堵住 checkpoint 之后、本次 commit 之前的窗口期
        # 被外部循环 git add -u 卷入的无关文件；否则 `_commit_staged` 的
        # `git commit -m` 会把整个暂存区连坐进 applied commit。
        clean, _isolated = self._isolate_alien_stage(files)
        if not clean:
            logger.error("[GitCheckpoint] commit 前外来暂存隔离失败，拒绝提交")
            checkpoint.status = CheckpointStatus.FAILED
            return False

        for f in files:
            self._git_cmd(["add", f])

        # 创建commit
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        msg = f"{self.PREFIX} applied: {description or 'evolution change'}"
        commit_hash = self._commit_staged(msg)

        if commit_hash:
            checkpoint.status = CheckpointStatus.COMMITTED
            checkpoint.files_changed = files or []
            logger.info(
                "[GitCheckpoint] 变更已提交: %s", commit_hash[:8],
            )
            return True

        if not self._staged_paths():
            # 暂存区为空：add 的文件与 HEAD 无实际差异
            # （进化被门拒绝/变更已存在），正常跳过，不算失败
            logger.info(
                "[GitCheckpoint] 无实际变更可提交（暂存区为空），跳过 commit"
            )
            return True

        logger.warning("[GitCheckpoint] 变更提交失败")
        checkpoint.status = CheckpointStatus.FAILED
        return False

    def rollback(
        self,
        checkpoint: CheckpointInfo,
        files: Optional[List[str]] = None,
    ) -> bool:
        """回滚到检查点。

        安全策略（2026-10-06 护栏）：
        1. 指定 files（首选）→ 外科式还原：仅执行
           `git checkout <checkpoint> -- <files>`，其余文件分毫不动，
           用户在本轮并行写入的改动不会被波及。
        2. 未指定 files → 只允许在工作区**干净**时执行 `git reset --hard`
           （干净即无物可失，只有 untracked 而 reset 本就不碰它们）；
           一旦工作区存在未提交变更，一律**拒绝**：这些变更可能是用户
           在本轮期间写入的，硬重置会把它们抹掉。
           宁可让这一次回滚失败并留下告警，也不能以用户工作为代价。

        Args:
            checkpoint: 检查点信息
            files: 仅还原这些相对路径（强烈建议显式传入）

        Returns:
            是否回滚成功
        """
        logger.warning(
            "[GitCheckpoint] 回滚到检查点: %s", checkpoint.commit_hash[:8],
        )

        # 1) 首选：外科式按文件还原（未显式传 files 时用检查点登记的作用域）
        targets: List[str] = [str(f) for f in (files or [])]
        if not targets and checkpoint.files_changed:
            targets = [str(f) for f in checkpoint.files_changed]
            logger.info(
                "[GitCheckpoint] 未显式传 files，改用检查点登记的作用域: %s",
                ", ".join(targets[:8]),
            )
        if targets:
            restored: List[str] = []
            for rel in targets:
                if (self._git_cmd(["checkout", checkpoint.commit_hash, "--", rel])
                        is not None):
                    restored.append(rel)
                    continue
                # checkout 失败 ≠ 文件是进化新建的。三种可能：
                #   (a) 文件在 HEAD 里存在，只是 checkout 失败（锚点 commit 不含它 /
                #       git 异常 / PATH 损坏）—— 必须回退到 HEAD 版本，**绝不能删**；
                #   (b) 文件确实是本次进化新建的（HEAD 里没有）—— 才允许删除；
                #   (c) 文件本来就不存在 —— 什么都不做。
                # 2026-12-21 事故：(a) 被误当成 (b)，unlink 删掉了生产源码
                # llamacpp.py 和验收测试 test_llamacpp_backend.py，导致 acceptance
                # pytest 收集不到 node（returncode=5）全线误判 not_reproducible。
                full = self.project_root / rel
                # 铁律：rollback 永不删除工作区文件。
                # 2026-12-21 事故根因：checkout 失败 → 旧逻辑判定"进化新建文件"
                # → unlink 删掉预存的 llamacpp.py + 验收测试。第一次修复改用
                # `git cat-file -e HEAD:<rel>` 判定，但 daemon 运行中 git 会间歇性
                # 失败（"不是git仓库"），cat-file 返回 None 被当成"HEAD 无此文件"
                # → 仍走删除分支。git 不可靠时任何"该文件是否该删"的判断都不可信。
                # 进化新建文件留着只是垃圾（可被后续清理），删掉预存文件是灾难——
                # 不对称代价下，保守保留是唯一正确选择。
                head_check = self._git_cmd(["cat-file", "-e", f"HEAD:{rel}"])
                if head_check is not None:
                    # git 明确成功：HEAD 里有该文件 → 回退到 HEAD 版本
                    if self._git_cmd(["checkout", "HEAD", "--", rel]) is not None:
                        restored.append(rel)
                        logger.warning(
                            "[GitCheckpoint] checkpoint checkout 失败但 HEAD 存在该文件，"
                            "已回退到 HEAD 版本（未删除）: %s", rel,
                        )
                    else:
                        logger.error("[GitCheckpoint] HEAD 回退失败，保留文件: %s", rel)
                else:
                    # git 判定失败（文件不存在 OR git 命令坏）—— 无法区分，一律保留。
                    # 计入 restored：工作区文件已被"处理"（保留即本轮安全结果），
                    # 让 rollback 返回 True 反映"已达成安全状态"。
                    restored.append(rel)
                    logger.warning(
                        "[GitCheckpoint] 无法确认文件是否进化新建，保守保留不删除: %s", rel,
                    )
            if restored:
                checkpoint.status = CheckpointStatus.ROLLED_BACK
                checkpoint.files_changed = restored
                logger.info(
                    "[GitCheckpoint] 外科式还原 %d 个文件到 %s（未触碰其它文件）",
                    len(restored), checkpoint.commit_hash[:8],
                )
                return True
            checkpoint.status = CheckpointStatus.FAILED
            return False

        # 2) 兜底：整棵硬重置，仅在干净工作区允许
        _paths = self._tracked_modified_paths()
        if _paths:
            logger.error(
                "[GitCheckpoint] 拒绝 `git reset --hard`：工作区有 %d 个未提交变更，"
                "硬重置会抹掉它们（可能含用户本轮期间写入的改动）。"
                "如需回滚请显式传入待还原文件列表。示例: %s",
                len(_paths), ", ".join(_paths[:8]),
            )
            checkpoint.status = CheckpointStatus.FAILED
            return False

        ok = self._reset_hard(checkpoint.commit_hash)
        if not ok:
            logger.error("[GitCheckpoint] reset --hard 失败")
            checkpoint.status = CheckpointStatus.FAILED
            return False

        checkpoint.status = CheckpointStatus.ROLLED_BACK
        logger.info("[GitCheckpoint] 回滚成功: %s", checkpoint.commit_hash[:8])
        return True

    # ============================================================
    # 查询操作
    # ============================================================

    def list_checkpoints(self, limit: int = 20) -> List[CheckpointInfo]:
        """列出最近的检查点（优先读脱离 master 的 checkpoints ref 命名空间）。"""
        out = self._git_cmd([
            "for-each-ref", "--sort=-committerdate",
            f"--count={max(1, int(limit))}",
            "--format=%(objectname)\t%(subject)\t%(committerdate:iso-strict)",
            "refs/yzt-evolve/checkpoints/",
        ])
        checkpoints: List[CheckpointInfo] = []
        seen: set[str] = set()
        if out:
            for line in out.splitlines():
                parts = line.split("\t")
                if len(parts) >= 3 and parts[0]:
                    checkpoints.append(CheckpointInfo(
                        commit_hash=parts[0].strip(),
                        message=parts[1],
                        timestamp=parts[2],
                        status=CheckpointStatus.CREATED,
                    ))
                    seen.add(parts[0].strip())

        # 兼容历史遗留：若 refs 下不足 limit，再从旧分支历史补齐
        if len(checkpoints) < limit:
            legacy = self._git_cmd([
                "log", f"--max-count={limit}",
                f"--grep={self.PREFIX}",
                "--format=%H|%s|%ai",
            ]) or ""
            for line in legacy.strip().split("\n"):
                parts = line.split("|", 2)
                if len(parts) >= 3 and parts[0] not in seen:
                    checkpoints.append(CheckpointInfo(
                        commit_hash=parts[0],
                        message=parts[1],
                        timestamp=parts[2],
                        status=CheckpointStatus.COMMITTED,
                    ))
                    seen.add(parts[0])
                    if len(checkpoints) >= limit:
                        break
        return checkpoints[:max(1, int(limit))]

    def get_current_checkpoint(self) -> Optional[CheckpointInfo]:
        """获取当前检查点。"""
        return self._current_checkpoint

    def get_diff(self, checkpoint: CheckpointInfo) -> str:
        """获取检查点以来的变更差异。"""
        return self._git_cmd([
            "diff", checkpoint.commit_hash, "HEAD",
        ]) or ""

    # ============================================================
    # 底层Git操作
    # ============================================================

    def _git_cmd(self, args: List[str]) -> Optional[str]:
        """执行git命令，返回stdout。

        2026-12-22：**失败原因必须可见**。旧实现把 rc!=0 的 stderr 降级到
        DEBUG，导致「不是git仓库」这类报错丢失根因——实战中 daemon 连续
        20+ 分钟报该错，真实原因（子进程秒退 rc!=0 / 输出全空的环境层瞬时
        拒绝）从未进入日志，只能靠外部探针反推。
        → 现在 rc!=0 一律 WARNING，并附 rc / stderr 片段 / git 可执行路径。
        """
        try:
            result = subprocess.run(
                ["git"] + args,
                cwd=str(self.project_root),
                capture_output=True, text=True, timeout=30,
                encoding="utf-8", errors="replace",
            )
            if result.returncode == 0:
                return result.stdout.strip()
            logger.warning(
                "[GitCheckpoint] git %s → rc=%d | stderr=%r | git=%r",
                " ".join(args), result.returncode,
                result.stderr.strip()[:200], shutil.which("git"),
            )
            return None
        except subprocess.TimeoutExpired:
            logger.warning("[GitCheckpoint] git命令超时: %s", " ".join(args))
            return None
        except Exception as e:
            logger.error("[GitCheckpoint] git命令异常: %s", e)
            return None

    def _is_git_repo(self, attempts: int = 3, retry_delay: float = 3.0) -> bool:
        """检查是否是git仓库。

        2026-12-22：环境层存在**瞬时拒绝进程创建**的窗口（实测同一进程内
        300 次 git 调用零失败，前后端却各自整段失败；窗口会自行恢复）。
        仓库探测做有界重试把瞬时窗口吸收掉，仍失败才判定为「非 git 仓库」。
        """
        for attempt in range(1, max(1, attempts) + 1):
            result = self._git_cmd(["rev-parse", "--is-inside-work-tree"])
            if result == "true":
                return True
            if attempt < attempts:
                logger.warning(
                    "[GitCheckpoint] git 仓库探测失败，%.0fs 后重试（%d/%d）"
                    "——环境瞬时拒绝进程创建时重试即可恢复",
                    retry_delay, attempt, attempts,
                )
                time.sleep(retry_delay)
        return False

    def _is_dirty(self) -> bool:
        """检查是否有未提交的 tracked 变更。

        不含 untracked：untracked 文件不参与检查点与回滚
        （reset --hard 本就不影响它们），避免误判。"""
        result = self._git_cmd(["status", "--porcelain", "-uno"])
        return bool(result and result.strip())

    def _commit_staged(self, message: str) -> Optional[str]:
        """提交暂存区变更，返回新commit hash（无变更/失败返回 None）。

        空暂存区（进化被门拒绝/文件无实际变更）是正常流程，
        打 DEBUG 跳过；仅暂存区非空但 commit 未生效才打 WARNING。
        """
        if not self._staged_paths():
            logger.debug("[GitCheckpoint] 暂存区为空，跳过 staged commit（正常跳过）")
            return None
        self._git_cmd(["commit", "-m", message])
        # 校验 commit 确实创建（commit 失败时 HEAD 仍是旧提交）
        log = self._git_cmd(["log", "-1", "--format=%s"])
        if log == message:
            return self._git_cmd(["rev-parse", "HEAD"])
        logger.warning("[GitCheckpoint] staged commit 未生效（commit 失败）")
        return None

    def _create_empty_commit(self, message: str) -> Optional[str]:
        """创建空commit（标记用）。"""
        self._git_cmd(["commit", "--allow-empty", "-m", message])
        return self._git_cmd(["rev-parse", "HEAD"])

    def _reset_hard(self, commit_hash: str) -> bool:
        """硬重置到指定commit。"""
        result = self._git_cmd(["reset", "--hard", commit_hash])
        return result is not None