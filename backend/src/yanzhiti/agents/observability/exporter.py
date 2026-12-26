"""EvoAgent Trace Exporter - 多种导出后端支持

灵感来自 OpenTelemetry exporters，提供：
- ConsoleExporter: 控制台输出（调试用）
- FileExporter: JSONL 文件持久化
- HTTPExporter: 发送到 HTTP 端点（LangFuse/LangSmith 兼容）
- BatchExporter: 批量缓冲导出
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from datetime import datetime
from typing import Any, Optional

logger = logging.getLogger(__name__)


class TraceExporter(ABC):
    """Trace Exporter 抽象基类 - 定义导出接口
    
    子类需要实现 export、flush、close 方法。
    """
    
    @abstractmethod
    def export(self, trace_data: dict[str, Any]) -> bool:
        """导出单个 trace 数据
        
        参数:
            trace_data: trace 数据字典（由 EvoTracer.export_trace() 生成）
        
        返回:
            是否成功
        """
        pass
    
    @abstractmethod
    def flush(self) -> bool:
        """刷新缓冲区，确保所有 pending 数据已导出
        
        返回:
            是否成功
        """
        pass
    
    @abstractmethod
    def close(self) -> None:
        """关闭 exporter，释放资源"""
        pass


class ConsoleExporter(TraceExporter):
    """控制台导出器 - 将 trace 数据打印到控制台（调试用）
    
    用法示例:
        exporter = ConsoleExporter()
        exporter.export(trace_data)
    """
    
    def __init__(self, indent: int = 2):
        self._indent = indent
    
    def export(self, trace_data: dict[str, Any]) -> bool:
        """导出到控制台"""
        try:
            print("=" * 60)
            print(f"Trace: {trace_data.get('trace', {}).get('name', 'unknown')}")
            print(f"Trace ID: {trace_data.get('trace', {}).get('id', 'unknown')}")
            print(f"Duration: {trace_data.get('trace', {}).get('duration_ms', 'N/A')}ms")
            print("-" * 60)
            print("Spans:")
            for span in trace_data.get("spans", []):
                status_icon = "✓" if span.get("status") == "ok" else "✗"
                duration = span.get("duration_ms") or "N/A"
                print(f"  {status_icon} [{span.get('span_type', '?')}] {span.get('name', '?')} ({duration}ms)")
            print("-" * 60)
            print("Scores:")
            for score in trace_data.get("scores", []):
                print(f"  {score.get('name', '?')}: {score.get('value', 0)}")
            print("=" * 60)
            print()
            return True
        except Exception as e:
            logger.error(f"ConsoleExporter 导出失败: {e}")
            return False
    
    def flush(self) -> bool:
        """控制台导出器无需刷新"""
        return True
    
    def close(self) -> None:
        """控制台导出器无需关闭"""
        pass


class FileExporter(TraceExporter):
    """文件导出器 - 将 trace 数据写入 JSONL 文件
    
    类似 HeartbeatMemory 的持久化模式，每行一个 JSON 对象。
    
    用法示例:
        exporter = FileExporter(path="./traces.jsonl")
        exporter.export(trace_data)
        exporter.close()
    """
    
    def __init__(self, path: str = "traces.jsonl"):
        self._path = path
        self._file = None
        self._lock = threading.Lock()
        self._ensure_file()
    
    def _ensure_file(self):
        """确保文件存在并打开"""
        if self._file is None or self._file.closed:
            # 确保目录存在
            dir_path = os.path.dirname(self._path)
            if dir_path:
                os.makedirs(dir_path, exist_ok=True)
            self._file = open(self._path, "a", encoding="utf-8")
    
    def export(self, trace_data: dict[str, Any]) -> bool:
        """导出到 JSONL 文件"""
        try:
            with self._lock:
                self._ensure_file()
                # 添加导出时间戳
                export_record = {
                    "exported_at": datetime.now().isoformat(),
                    **trace_data,
                }
                self._file.write(json.dumps(export_record, ensure_ascii=False, default=str) + "\n")
                self._file.flush()
            return True
        except Exception as e:
            logger.error(f"FileExporter 导出失败: {e}")
            return False
    
    def flush(self) -> bool:
        """刷新文件缓冲区"""
        try:
            with self._lock:
                if self._file and not self._file.closed:
                    self._file.flush()
            return True
        except Exception as e:
            logger.error(f"FileExporter 刷新失败: {e}")
            return False
    
    def close(self) -> None:
        """关闭文件"""
        with self._lock:
            if self._file and not self._file.closed:
                self._file.close()
                self._file = None
    
    def __del__(self):
        self.close()


class HTTPExporter(TraceExporter):
    """HTTP 导出器 - 将 trace 数据发送到 HTTP 端点
    
    支持 LangFuse/LangSmith 兼容后端。
    
    用法示例:
        exporter = HTTPExporter(
            endpoint="https://api.langfuse.com/api/public/traces",
            headers={"Authorization": "Bearer xxx"}
        )
        exporter.export(trace_data)
        exporter.close()
    """
    
    def __init__(
        self,
        endpoint: str,
        headers: Optional[dict[str, str]] = None,
        timeout: float = 10.0,
    ):
        self._endpoint = endpoint
        self._headers = headers or {}
        self._timeout = timeout
        self._pending: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._http = None
    
    def _get_http(self):
        """懒加载 httpx 客户端"""
        if self._http is None:
            try:
                import httpx
                self._http = httpx.Client(
                    headers=self._headers,
                    timeout=self._timeout,
                )
            except ImportError:
                raise ImportError("HTTPExporter 需要安装 httpx: pip install httpx")
        return self._http
    
    def export(self, trace_data: dict[str, Any]) -> bool:
        """添加到待发送队列"""
        with self._lock:
            self._pending.append(trace_data)
        return True
    
    def flush(self) -> bool:
        """发送所有 pending 数据"""
        with self._lock:
            if not self._pending:
                return True
            batch = self._pending.copy()
            self._pending.clear()
        
        try:
            http_client = self._get_http()
            for trace_data in batch:
                response = http_client.post(self._endpoint, json=trace_data)
                if response.status_code not in (200, 201, 202):
                    logger.error(
                        f"HTTPExporter 发送失败: {response.status_code} - {response.text}"
                    )
                    # 失败的数据放回队列
                    with self._lock:
                        self._pending.insert(0, trace_data)
                    return False
            return True
        except Exception as e:
            logger.error(f"HTTPExporter 发送失败: {e}")
            # 异常时将数据放回队列
            with self._lock:
                self._pending.extend(batch)
            return False
    
    def close(self) -> None:
        """关闭 HTTP 客户端"""
        if self._http:
            try:
                self._http.close()
            except Exception:
                pass
            self._http = None
    
    def __del__(self):
        self.close()


class BatchExporter(TraceExporter):
    """批量导出器 - 缓冲多个 trace 数据并定期刷新
    
    配置:
        batch_size: 批量大小，达到后触发 flush
        flush_interval: 刷新间隔（秒）
        downstream: 下游 exporter（ConsoleExporter, FileExporter, HTTPExporter 等）
    
    用法示例:
        exporter = BatchExporter(
            downstream=FileExporter(path="./traces.jsonl"),
            batch_size=10,
            flush_interval=5.0
        )
        exporter.export(trace_data)
        exporter.close()  # 关闭前会自动 flush
    """
    
    def __init__(
        self,
        downstream: TraceExporter,
        batch_size: int = 10,
        flush_interval: float = 5.0,
    ):
        self._downstream = downstream
        self._batch_size = batch_size
        self._flush_interval = flush_interval
        self._buffer: deque[dict[str, Any]] = deque()
        self._lock = threading.Lock()
        self._last_flush = time.time()
        self._running = True
        self._flush_thread = threading.Thread(
            target=self._periodic_flush, daemon=True
        )
        self._flush_thread.start()
    
    def _periodic_flush(self):
        """定期刷新缓冲区的后台线程"""
        while self._running:
            time.sleep(0.5)  # 每 0.5 秒检查一次
            with self._lock:
                elapsed = time.time() - self._last_flush
                if elapsed >= self._flush_interval and self._buffer:
                    self._flush_internal()
    
    def _flush_internal(self) -> bool:
        """内部刷新逻辑（需持有锁）"""
        if not self._buffer:
            return True
        batch = list(self._buffer)
        self._buffer.clear()
        self._last_flush = time.time()
        
        for trace_data in batch:
            if not self._downstream.export(trace_data):
                logger.error(f"BatchExporter 下游导出失败")
                # 失败的数据不重新入队，避免无限增长
                return False
        return self._downstream.flush()
    
    def export(self, trace_data: dict[str, Any]) -> bool:
        """添加到缓冲区"""
        with self._lock:
            self._buffer.append(trace_data)
            if len(self._buffer) >= self._batch_size:
                return self._flush_internal()
        return True
    
    def flush(self) -> bool:
        """手动刷新缓冲区"""
        with self._lock:
            return self._flush_internal()
    
    def close(self) -> None:
        """关闭并刷新所有 pending 数据"""
        self._running = False
        self.flush()
        self._downstream.close()
    
    def __del__(self):
        self.close()
