# -*- coding: utf-8 -*-
"""ProgramVersionStore — git-like versioning + rollback for PseudoPrograms.

**战略归属**：本模块是「溯源可信的记忆（Traceable & Trustworthy Memory）」的工程落地
（对齐华为《智能世界2035》命题3）。记忆的每个版本都带内容哈希指纹、可审计、可回滚，
使「刚产生的坏修订能被确定性地退回上一好状态」成为可能——这是演进力闭环(practice.py)
的安全底座。

当前 PAW 记忆只有衰减(decay)/修复(repair)，没有快照。本模块给每个
PseudoProgram 增加**版本化 checkpoint**：每次内容变更落盘时写入
``<program_id>.v<n>.json`` 快照，并维护 ``versions_index.json`` 索引。提供
``list_versions`` / ``rollback`` / ``get``，使「失败回退」与「主动练习」
(practice.py) 有确定性的可回滚基线。

设计对照：
- AIRSIAgent 的 ``memory_hash`` + commit journal 回滚（多智能体、带评分旁路）；
- 本实现保持**轻量、零依赖、单进程文件存储**，不引入多智能体开销与首字延迟。

版本语义（与 git commit 一致，索引只追加、不覆盖）：
- 每次内容变更 → 一个新的递增版本（快照文件）。
- ``rollback()`` 默认回退到**紧邻的上一个**快照（一步之遥），并把其内
  容作为新的实时文件写回（版本号继续递增）。对「刚产生一个坏修订即失败」的
  练习闭环而言，这正是「上一个好状态」。
- 内容完全相同的 save 不会重复 checkpoint（幂等），避免版本号被刷爆。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from typing import Optional

from .pseudo_program import PseudoProgram


@dataclass
class VersionEntry:
    """One committed version of a PseudoProgram."""

    version: int
    path: str
    content_hash: str
    created_at: float
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "path": self.path,
            "content_hash": self.content_hash,
            "created_at": self.created_at,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "VersionEntry":
        return cls(
            version=d.get("version", 0),
            path=d.get("path", ""),
            content_hash=d.get("content_hash", ""),
            created_at=d.get("created_at", 0.0),
            note=d.get("note", ""),
        )


# 计算内容指纹时**忽略**的易变字段：版本号、统计、时间戳、修复历史、来源。
# 这些字段变化时不应产生「新版本」——只有*指令内容*变化才算演进。
_VOLATILE_KEYS = {
    "version",
    "created_at",
    "updated_at",
    "last_used",
    "uses",
    "successes",
    "failures",
    "priority",
    "status",
    "repair_attempts",
    "repair_history",
    "compiled_from",
}


def _content_hash(program: PseudoProgram) -> str:
    """Stable hash over the *instructional* content of a program."""
    d = program.to_dict()
    d = {k: v for k, v in d.items() if k not in _VOLATILE_KEYS}
    blob = json.dumps(d, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


class ProgramVersionStore:
    """Append-only version history for PseudoPrograms, one dir per store."""

    def __init__(self, root_dir: str):
        self.root = root_dir
        os.makedirs(self.root, exist_ok=True)
        self._index_path = os.path.join(self.root, "versions_index.json")

    # ── index I/O ──────────────────────────────────────────────────

    def _index(self) -> dict:
        try:
            with open(self._index_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _write_index(self, idx: dict) -> None:
        tmp = self._index_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(idx, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self._index_path)

    # ── public API ─────────────────────────────────────────────────

    def checkpoint(self, program: PseudoProgram, note: str = "save") -> VersionEntry:
        """Snapshot the program's current content.

        Returns the VersionEntry for the (possibly newly written) snapshot.
        Idempotent on identical content: if the latest version already has the
        same content_hash, the existing entry is returned and nothing is written.
        """
        idx = self._index()
        lst = idx.get(program.program_id, [])
        h = _content_hash(program)

        if lst:
            last = lst[-1]
            if last.get("content_hash") == h:
                return VersionEntry.from_dict(last)

        version = (lst[-1]["version"] if lst else 0) + 1
        fname = f"{program.program_id}.v{version}.json"
        path = os.path.join(self.root, fname)
        # ③-A 原子写：先写临时文件再 os.replace。
        # 对账 auto_evolve/engine/git_checkpoint.py 得出：它把原子性整个委托给 git；
        # 我们这里若直接 open(w) 写快照，进程在写入中途被杀会留下**半个 JSON**，
        # 而 get() 用 try/except 吞异常返回 None —— 结果是「回滚静默失败」：
        # 索引里有这条版本，内容却读不出来，且没有任何报错。原子写消除这一窗口。
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(program.to_dict(), ensure_ascii=False, indent=2))
        os.replace(tmp, path)

        entry = VersionEntry(
            version=version,
            path=path,
            content_hash=h,
            created_at=time.time(),
            note=note,
        )
        lst.append(entry.to_dict())
        idx[program.program_id] = lst
        self._write_index(idx)
        return entry

    def has_baseline(self, program_id: str) -> bool:
        """该程序是否已有**可回滚基线**（至少一个快照）。

        对账 auto_evolve/engine/git_checkpoint.py 的设计原则「原子性：检查点创建
        失败则阻止进化」。记忆层没有这层前检：一个程序可能处于「实时文件已存在、
        但索引里零快照」的状态（首次 save 在写实时文件之后、checkpoint 之前崩溃
        就是这种），此时 ``rollback()`` 只能返回 None —— 演进变成了**不可回退**
        的单向操作。本查询让调用方能在**改写之前**把这条不变式显式化。
        """
        return bool(self._index().get(program_id))

    def ensure_baseline(
        self, program: PseudoProgram, note: str = "baseline"
    ) -> Optional[VersionEntry]:
        """保证 ``program`` 至少有一个快照；已有则原样返回最新那条（不新增版本）。

        **必须在改写实时文件之前调用**——这是对 git_checkpoint
        「检查点创建失败则阻止进化」在记忆层的对应实现：拿不到基线，
        调用方应当**拒绝**这次演进，而不是带着「无法回退」的风险继续。

        返回 None 表示基线无法建立（磁盘故障等），调用方必须据此中止。
        """
        try:
            lst = self._index().get(program.program_id, [])
            if lst:
                return VersionEntry.from_dict(lst[-1])
            return self.checkpoint(program, note=note)
        except Exception:
            return None

    def list_versions(self, program_id: str) -> list[VersionEntry]:
        """All versions of a program, oldest → newest."""
        return [VersionEntry.from_dict(d) for d in self._index().get(program_id, [])]

    def get(self, program_id: str, version: int) -> Optional[PseudoProgram]:
        """Load a specific historical version back into a PseudoProgram."""
        for d in self._index().get(program_id, []):
            if d["version"] == version:
                try:
                    with open(d["path"], "r", encoding="utf-8") as f:
                        return PseudoProgram.from_dict(json.load(f))
                except Exception:
                    return None
        return None

    def rollback(
        self, program_id: str, to_version: Optional[int] = None
    ) -> Optional[PseudoProgram]:
        """Restore a program to a previous snapshot.

        Returns the restored ``PseudoProgram`` (NOT yet written to the live
        store — ``PseudoProgramStore.rollback_program`` does that and bumps a
        fresh version).

        ``to_version=None`` → the immediately-previous snapshot (one step back).
        A specific ``to_version`` must exist in the index.
        """
        lst = self._index().get(program_id, [])
        if not lst:
            return None
        versions = [d["version"] for d in lst]
        if to_version is None:
            if len(lst) < 2:
                return None
            to_version = lst[-2]["version"]
        elif to_version not in versions:
            return None
        return self.get(program_id, to_version)

    # ── 借鉴④ 在线/离线解耦：版本历史 GC（离线执行，绝不在请求路径内联）──
    def prune(self, program_id: str = "", keep: int = 20) -> int:
        """删除每个程序**最旧**的、超出 ``keep`` 的版本快照（离线 GC）。

        动机（来自 10000 轮 soak 实测）：relearn 在工具离线期会造成版本 churn
        （峰值一度到 101–361）。版本历史是**只追加**的审计资产，但不该无限增长；
        把"裁剪旧快照"做成**离线批处理**，即可在不动在线首字延迟的前提下给版本数封顶。

        - ``program_id`` 为空 → 处理索引里的**全部**程序。
        - 始终保留**最新** ``keep`` 个快照（回滚只需"上一个好版本"，留足余量）。
        - 返回被删除的快照文件数。
        """
        try:
            keep = max(1, int(keep))
        except Exception:
            keep = 20
        idx = self._index()
        if not idx:
            return 0
        targets = [program_id] if program_id else list(idx.keys())
        removed = 0
        for pid in targets:
            lst = idx.get(pid, [])
            if len(lst) <= keep:
                continue
            doomed = lst[:-keep]
            for entry in doomed:
                try:
                    p = entry.get("path", "")
                    if p and os.path.exists(p):
                        os.remove(p)
                        removed += 1
                except Exception:
                    pass
            idx[pid] = lst[-keep:]
        if removed:
            self._write_index(idx)
        return removed
