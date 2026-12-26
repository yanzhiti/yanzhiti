# -*- coding: utf-8 -*-
"""轻量级 JSONL 存储。

借鉴早期 EDA 原型项目 negentropy/store.py 的 JsonlStore 设计，但去掉对 yanzhiticore
的依赖，仅用标准库实现。所有写操作遵循 no_raise 约定：异常只打日志，
绝不中断调用方主流程。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Iterator

logger = logging.getLogger("yzt.engine.store")

# 读取护栏：防止失控的超大文件拖垮调用方。
# 背景（2026-09-07 真实事故）：evolution_state.jsonl 被 RSI 进化循环写到 16GB，
# JsonlStore.load() 在 FastAPI 的 async 端点里被**同步**调用，解析它时长时间占用 GIL，
# 直接阻塞 uvicorn 事件循环 —— 后端所有接口全部超时、前端无限转圈，且因为
# 构造失败不会被缓存，前端每次轮询都会重新解析一遍，服务器被永久打死。
# 因此这里设两道闸：
#   1) 文件超过 _MAX_FILE_BYTES 视为失控，直接跳过加载（只告警）；
#   2) 单行超过 _MAX_LINE_BYTES 视为损坏数据跳过，避免 json.loads 吃爆 CPU/内存。
_MAX_FILE_BYTES = 64 * 1024 * 1024  # 64MB
_MAX_LINE_BYTES = 4 * 1024 * 1024  # 4MB

# 滚动清理阈值：文件超过此大小时自动保留最新 N 条记录、归档旧记录。
# 防止只增不删的 jsonl 文件无限膨胀导致 _too_large() 触发后丢失全部数据。
_ROLLING_SIZE_THRESHOLD = 16 * 1024 * 1024  # 16MB — 超过则触发滚动
_ROLLING_KEEP_LINES = 50  # 滚动后保留的最近记录条数
# P2 修复：从 200 降至 50。checkpoint 每条记录平均 250KB（含 last_cycle_summary
# 摘要），200 条 × 250KB ≈ 50MB 接近 64MB 阈值；50 条 × 250KB ≈ 12.5MB，安全。


def utc_now_iso() -> str:
    """返回当前 UTC 时间的 ISO-8601 字符串。"""
    return datetime.now(timezone.utc).isoformat()


class JsonlStore:
    """按"追加写 + 全量读"模型工作的 JSONL 存储。

    适用场景：反馈、错误、提炼候选等只增不删的观测数据。每个实例对应
    一个 .jsonl 文件，写入加锁保证多写者安全。
    """

    def __init__(self, path: str) -> None:
        self._path = path
        self._lock = threading.Lock()
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)

    @property
    def path(self) -> str:
        return self._path

    def append(self, record: dict[str, Any]) -> bool:
        """追加一条记录。失败返回 False（不抛异常）。

        写入后检查文件大小，超过 ``_ROLLING_SIZE_THRESHOLD`` 时自动触发滚动清理：
        保留最近 ``_ROLLING_KEEP_LINES`` 条记录，其余归档到 ``<path>.archive``。
        这防止了只增不删的 jsonl 文件无限膨胀到 ``_MAX_FILE_BYTES`` 后被
        ``load()`` 整体跳过、导致数据全部丢失的问题。

        写入完整性校验（2026-11-18 事故防御）：
        json.dumps 后做 round-trip 验证（json.loads 还原）并确认行内无原始
        换行符。校验失败拒绝写入——宁可丢一条记录也不污染文件结构。
        背景：evolution_archive.jsonl 曾被外部 GBK 转码产生 500 条断裂行。
        """
        try:
            line = json.dumps(record, ensure_ascii=False)
            # 写入完整性校验：round-trip + 禁止原始换行
            if "\n" in line or "\r" in line:
                # json.dumps 正常会转义换行；走到这里说明 record 含特殊构造
                logger.warning("JsonlStore.append 拒绝含原始换行的行 %s", self._path)
                return False
            json.loads(line)  # round-trip 校验
            with self._lock:
                with open(self._path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            self._maybe_rolling_compact()
            return True
        except Exception as exc:  # noqa: BLE001 - 观测层吞异常
            logger.warning("JsonlStore.append 失败 %s: %s", self._path, exc)
            return False

    def _maybe_rolling_compact(self) -> None:
        """文件超过滚动阈值时保留最新 N 条，旧记录追加到归档文件。

        设计原则：
        - 只在 ``append`` 之后触发，不影响读路径；
        - 归档而非删除，保留完整审计链路；
        - 失败只告警不中断主流程（no_raise 约定）。
        - 即使文件已超过 _MAX_FILE_BYTES 也会尝试滚动（紧急恢复场景）。
        """
        try:
            if not os.path.isfile(self._path):
                return
            size = os.path.getsize(self._path)
            if size <= _ROLLING_SIZE_THRESHOLD:
                return
            # 读取全部行。
            # 注意：即使文件超过 _MAX_FILE_BYTES（64MB）也必须尝试读取，
            # 因为这正是需要滚动的场景——不读就无法归档旧记录、无法缩文件。
            # 对于 72MB 级别的文件，readlines() 仍可在秒级完成。
            with open(self._path, "r", encoding="utf-8") as f:
                lines = f.readlines()
            if len(lines) <= _ROLLING_KEEP_LINES:
                return  # 行数不多，可能单行过大，不滚动
            keep_lines = lines[-_ROLLING_KEEP_LINES:]
            archive_lines = lines[:-_ROLLING_KEEP_LINES]
            # 归档旧记录
            archive_path = self._path + ".archive"
            with open(archive_path, "a", encoding="utf-8") as fa:
                fa.writelines(archive_lines)
            # 原子写入保留的最新记录
            dir_name = os.path.dirname(self._path) or "."
            fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".jsonl")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.writelines(keep_lines)
                os.replace(tmp_path, self._path)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            logger.info(
                "JsonlStore 滚动清理 %s: 归档 %d 行 → %s, 保留 %d 行 ( %.1f MB → %.1f MB)",
                self._path,
                len(archive_lines),
                archive_path,
                len(keep_lines),
                size / (1024 * 1024),
                os.path.getsize(self._path) / (1024 * 1024),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("JsonlStore 滚动清理失败 %s: %s", self._path, exc)

    def force_compact(self, keep_lines: int = _ROLLING_KEEP_LINES) -> bool:
        """强制滚动清理，无论文件大小——用于超限文件的紧急恢复。

        当文件已超过 _MAX_FILE_BYTES（64MB）导致 load() 跳过加载时，
        调用此方法可将文件压缩到可加载状态，恢复数据可读性。

        与 _maybe_rolling_compact 的区别：
        - 不检查 _ROLLING_SIZE_THRESHOLD，无条件执行；
        - 支持自定义保留行数；
        - 返回 bool 表示是否成功，供调用方判断恢复结果。

        Returns:
            True 表示清理成功（文件已缩小），False 表示失败或无需清理。
        """
        try:
            if not os.path.isfile(self._path):
                return False
            size = os.path.getsize(self._path)
            if size == 0:
                return False
            with open(self._path, "r", encoding="utf-8") as f:
                lines = f.readlines()
            if len(lines) <= keep_lines:
                return False  # 行数已足够少，无需清理
            keep = lines[-keep_lines:]
            archive = lines[:-keep_lines]
            # 归档旧记录
            archive_path = self._path + ".archive"
            with open(archive_path, "a", encoding="utf-8") as fa:
                fa.writelines(archive)
            # 原子写入
            dir_name = os.path.dirname(self._path) or "."
            fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".jsonl")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.writelines(keep)
                os.replace(tmp_path, self._path)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            new_size = os.path.getsize(self._path)
            logger.info(
                "JsonlStore 强制清理 %s: 归档 %d 行 → %s, 保留 %d 行 ( %.1f MB → %.1f MB)",
                self._path,
                len(archive),
                archive_path,
                len(keep),
                size / (1024 * 1024),
                new_size / (1024 * 1024),
            )
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("JsonlStore 强制清理失败 %s: %s", self._path, exc)
            return False

    def file_size_mb(self) -> float:
        """返回当前文件大小（MB），供前端监控展示。"""
        try:
            return round(os.path.getsize(self._path) / (1024 * 1024), 2)
        except OSError:
            return 0.0

    def _too_large(self) -> bool:
        """文件体积是否超过护栏阈值（超过则视为失控，放弃加载）。"""
        try:
            return os.path.getsize(self._path) > _MAX_FILE_BYTES
        except OSError:
            return False

    def load(self) -> Iterator[dict[str, Any]]:
        """逐行读取全部记录，损坏行/超长行跳过。

        严格遵循模块级 no_raise 约定：任何读取异常都只记 warning 并安静返回，
        **绝不向外抛**——调用方（如 EvolutionStateStore._load）常处在 FastAPI
        的 async 端点调用链上，在这里抛异常或长时间阻塞都会拖垮整个服务。
        """
        if not os.path.isfile(self._path):
            return
        if self._too_large():
            logger.warning(
                "JsonlStore.load 跳过失控文件 %s（超过 %d MB），请检查写入方是否失控",
                self._path,
                _MAX_FILE_BYTES // (1024 * 1024),
            )
            return
        try:
            with open(self._path, "r", encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    if len(line) > _MAX_LINE_BYTES:
                        logger.warning("JsonlStore.load 跳过超长行 %s", self._path)
                        continue
                    try:
                        yield json.loads(line)
                    except (json.JSONDecodeError, ValueError):
                        pass
        except Exception as exc:
            logger.warning("JsonlStore.load 失败 %s: %s", self._path, exc)

    # iter 是 load 的别名，供 architecture_search 等调用方使用
    def iter(self) -> Iterator[dict[str, Any]]:
        """load() 的别名。"""
        return self.load()

    def all(self) -> list[dict[str, Any]]:
        """返回全部记录列表。"""
        return list(self.load())

    def count(self) -> int:
        """返回记录条数（高效计数，不反序列化）。

        与 load() 一样遵循 no_raise 约定，并对失控大文件直接返回 0。
        """
        if not os.path.isfile(self._path) or self._too_large():
            return 0
        try:
            with open(self._path, "r", encoding="utf-8-sig") as f:
                return sum(1 for _ in f if _.strip())
        except OSError as exc:
            logger.warning("JsonlStore.count 失败 %s: %s", self._path, exc)
            return 0

    def count_corrupt(self) -> int:
        """返回无法解析的坏行数（供运维诊断）。

        与 count() 的区别：count() 统计所有非空行（含坏行），
        count_corrupt() 只统计 json.loads 失败的行。
        两者之差即为有效记录数。
        """
        if not os.path.isfile(self._path) or self._too_large():
            return 0
        bad = 0
        try:
            with open(self._path, "r", encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    if len(line) > _MAX_LINE_BYTES:
                        bad += 1
                        continue
                    try:
                        json.loads(line)
                    except (json.JSONDecodeError, ValueError):
                        bad += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("JsonlStore.count_corrupt 失败 %s: %s", self._path, exc)
        return bad

    def filter(self, predicate: "Callable[[dict[str, Any]], bool]") -> list[dict[str, Any]]:
        """按谓词过滤记录。"""
        return [r for r in self.load() if predicate(r)]

    def overwrite(self, records: list[dict[str, Any]]) -> bool:
        """全量重写存储文件（用于条目状态更新等场景）。

        原子写入：先写临时文件，再替换原文件，避免半截写入损坏。
        """
        try:
            dir_name = os.path.dirname(self._path) or "."
            with self._lock:
                fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".jsonl")
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as f:
                        for rec in records:
                            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    # 原子替换
                    os.replace(tmp_path, self._path)
                except Exception:
                    # 清理临时文件
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                    raise
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("JsonlStore.overwrite 失败 %s: %s", self._path, exc)
            return False
