# -*- coding: utf-8 -*-
"""EconomyCheckpoint - 经济状态持久化.

每N次交易checkpoint一次，启动时恢复.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DEFAULT_CHECKPOINT_DIR = os.path.join(
    os.path.expanduser("~"), ".xingzierai", "decision_bus"
)


class EconomyCheckpoint:
    """经济状态检查点 — 持久化到JSON文件.

    频率：每100次交易
    存储：JSON文件
    恢复：启动时自动加载
    """

    def __init__(
        self,
        checkpoint_dir: Optional[str] = None,
        checkpoint_interval: int = 100,
    ):
        self._checkpoint_dir = Path(checkpoint_dir or _DEFAULT_CHECKPOINT_DIR)
        self._checkpoint_interval = checkpoint_interval
        self._transaction_count = 0
        self._checkpoint_dir.mkdir(parents=True, exist_ok=True)

    @property
    def checkpoint_path(self) -> Path:
        return self._checkpoint_dir / "economy_state.json"

    def should_checkpoint(self) -> bool:
        """是否应该执行checkpoint."""
        self._transaction_count += 1
        return self._transaction_count % self._checkpoint_interval == 0

    def save(self, state: dict) -> None:
        """保存经济状态到磁盘."""
        state["saved_at"] = time.time()
        state["transaction_count"] = self._transaction_count
        tmp_path = self.checkpoint_path.with_suffix(".tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
            # 原子重命名
            tmp_path.replace(self.checkpoint_path)
            logger.info("EconomyCheckpoint: saved to %s", self.checkpoint_path)
        except Exception as e:
            logger.error("EconomyCheckpoint: save failed: %s", e)
            if tmp_path.exists():
                tmp_path.unlink()

    def load(self) -> Optional[dict]:
        """从磁盘加载经济状态."""
        if not self.checkpoint_path.exists():
            return None
        try:
            with open(self.checkpoint_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            self._transaction_count = state.get("transaction_count", 0)
            logger.info("EconomyCheckpoint: loaded from %s", self.checkpoint_path)
            return state
        except Exception as e:
            logger.error("EconomyCheckpoint: load failed: %s", e)
            return None
