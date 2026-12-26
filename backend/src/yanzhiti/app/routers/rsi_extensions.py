# -*- coding: utf-8 -*-
"""RSI 扩展 API — 数据文件健康度监控、Genome 世代谱系、进化决策日志。

从 rsi.py 拆出以避免主路由文件过长。
"""
from __future__ import annotations

import os
import re
import json
import glob
from typing import Any

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/rsi", tags=["rsi-extensions"])

_DATA_FILES = [
    "rsi_checkpoints.jsonl",
    "evolution_state.jsonl",
    "evolution_archive.jsonl",
    "evolution_actions.jsonl",
    "evolution_dashboard.jsonl",
    "evolution_governance_log.jsonl",
    "failure_traces.jsonl",
    "success_traces.jsonl",
    "weakness_cooldown.jsonl",
    "rsi_heartbeat.json",
    "cost_tracker.jsonl",
    "errors.jsonl",
    "hotfix_candidates.jsonl",
]


def _data_dir() -> str:
    """定位 auto_evolve/engine/data 目录。"""
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__))
        ))),
        "auto_evolve", "engine", "data"
    )


@router.get("/data-health", summary="Data file health monitoring")
async def rsi_data_health() -> dict[str, Any]:
    """数据文件健康度：各 jsonl 文件大小、行数、是否超阈值。"""
    _MAX_MB = 64
    _WARN_MB = 16
    try:
        data_dir = _data_dir()
        if not os.path.isdir(data_dir):
            return {"files": [], "archives": [], "total_size_mb": 0,
                    "max_mb": _MAX_MB, "warn_mb": _WARN_MB, "error": "data dir not found"}

        files_info = []
        total_size_mb = 0.0
        for fname in _DATA_FILES:
            fpath = os.path.join(data_dir, fname)
            exists = os.path.isfile(fpath)
            size_bytes = os.path.getsize(fpath) if exists else 0
            size_mb = round(size_bytes / (1024 * 1024), 2)
            total_size_mb += size_mb

            line_count = 0
            if exists:
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        line_count = sum(1 for _ in f if _.strip())
                except Exception:
                    pass

            level = "ok"
            if size_mb >= _MAX_MB:
                level = "critical"
            elif size_mb >= _WARN_MB:
                level = "warning"

            files_info.append({
                "file": fname, "exists": exists, "size_mb": size_mb,
                "lines": line_count, "level": level,
                "max_mb": _MAX_MB, "warn_mb": _WARN_MB,
            })

        archive_files = []
        for fname in os.listdir(data_dir):
            if fname.endswith(".archive"):
                fpath = os.path.join(data_dir, fname)
                archive_files.append({
                    "file": fname,
                    "size_mb": round(os.path.getsize(fpath) / (1024 * 1024), 2),
                })

        return {
            "files": files_info, "archives": archive_files,
            "total_size_mb": round(total_size_mb, 2),
            "max_mb": _MAX_MB, "warn_mb": _WARN_MB,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/genomes", summary="Genome genealogy list")
async def rsi_genomes() -> dict[str, Any]:
    """返回所有 genome 快照的元数据，供前端展示进化谱系树。"""
    try:
        genomes_dir = os.path.join(_data_dir(), "genomes")
        if not os.path.isdir(genomes_dir):
            return {"genomes": [], "total": 0}

        genomes = []
        for fname in sorted(os.listdir(genomes_dir)):
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(genomes_dir, fname)
            match = re.match(r"gen_(\d+)_(.+)\.py$", fname)
            if not match:
                continue
            generation = int(match.group(1))
            source_file = match.group(2)

            meta = {}
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    for line in f:
                        if not line.startswith("#"):
                            break
                        if "GENOME META START" in line:
                            continue
                        m = re.match(r"#\s*(\w+):\s*(.+)", line)
                        if m:
                            meta[m.group(1).lower()] = m.group(2).strip()
                        if "GENOME META END" in line:
                            break
            except Exception:
                pass

            genomes.append({
                "file": fname, "generation": generation,
                "source_file": source_file,
                "entry_id": meta.get("entry_id", ""),
                "size_kb": round(os.path.getsize(fpath) / 1024, 1),
                "source_path": meta.get("source_file", ""),
            })

        return {"genomes": genomes, "total": len(genomes)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/genomes/{generation}", summary="Get genome source by generation")
async def rsi_genome_detail(generation: int) -> dict[str, Any]:
    """返回指定 generation 的 genome 快照源码内容。"""
    try:
        genomes_dir = os.path.join(_data_dir(), "genomes")
        pattern = os.path.join(genomes_dir, f"gen_{generation:03d}_*.py")
        matches = glob.glob(pattern)
        if not matches:
            raise HTTPException(
                status_code=404,
                detail=f"Genome generation {generation} not found"
            )

        fpath = matches[0]
        with open(fpath, "r", encoding="utf-8") as f:
            code = f.read()

        return {
            "generation": generation,
            "file": os.path.basename(fpath),
            "code": code,
            "size_kb": round(os.path.getsize(fpath) / 1024, 1),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/evolution-log", summary="Recent evolution log tail")
async def rsi_evolution_log(limit: int = 50) -> dict[str, Any]:
    """返回最近 N 条进化治理日志，供前端展示进化决策时间线。"""
    try:
        log_path = os.path.join(_data_dir(), "evolution_governance_log.jsonl")
        entries = []
        if os.path.isfile(log_path):
            with open(log_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
            for line in lines[-limit:]:
                try:
                    entries.append(json.loads(line.strip()))
                except Exception:
                    pass
        return {"entries": entries, "total": len(entries)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/self-modify-policy", summary="Self-modify blocklist and allowed files")
async def rsi_self_modify_policy() -> dict[str, Any]:
    """返回自进化文件修改策略：黑名单（禁止修改的红线文件）和可修改文件清单。"""
    import os
    import glob

    try:
        # 定位 engine 目录
        engine_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.dirname(os.path.abspath(__file__))
            ))),
            "auto_evolve", "engine"
        )
        if not os.path.isdir(engine_dir):
            return {"blocklist": [], "allowed": [], "error": "engine dir not found"}

        # 读取黑名单（从源码中解析，保持单一真源）
        blocklist = []
        llm_rsi_path = os.path.join(engine_dir, "llm_rsi.py")
        if os.path.isfile(llm_rsi_path):
            with open(llm_rsi_path, "r", encoding="utf-8") as f:
                content = f.read()
            # 解析 _SELF_MODIFY_BLOCKLIST = ( ... )
            import re
            match = re.search(
                r"_SELF_MODIFY_BLOCKLIST\s*=\s*\(([^)]+)\)",
                content,
            )
            if match:
                for line in match.group(1).split("\n"):
                    m = re.search(r'"([^"]+)"', line)
                    if m:
                        blocklist.append(m.group(1))

        # 列出可修改文件
        allowed = []
        for path in sorted(glob.glob(os.path.join(engine_dir, "*.py"))):
            name = os.path.basename(path)
            if name in blocklist or name.startswith("test_"):
                continue
            size_kb = round(os.path.getsize(path) / 1024, 1)
            allowed.append({"file": name, "size_kb": size_kb})

        return {
            "blocklist": blocklist,
            "allowed": allowed,
            "blocklist_count": len(blocklist),
            "allowed_count": len(allowed),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
