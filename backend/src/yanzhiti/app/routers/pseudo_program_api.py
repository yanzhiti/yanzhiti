# -*- coding: utf-8 -*-
"""PAW Pseudo-Program API — 伪程序蒸馏闭环的前端可视化后端。

伪程序（PseudoProgram）是 PAW (Program-as-Weights) 提示词级实现的核心产物。
当大模型成功完成一项任务后，其工具调用轨迹会被自动编译为结构化 JSON 指令，
小模型加载该指令即可按步骤执行，无需理解复杂推理。

这些端点让用户在前端直观看到「大模型成功 → 蒸馏 → 小模型复用」闭环：
  GET  /experience/pseudo-programs           — 列出所有已编译伪程序
  GET  /experience/pseudo-programs/stats     — 蒸馏统计（编译数/使用数/成功率）
  POST /experience/pseudo-programs/compile   — 手动触发蒸馏编译
  POST /experience/pseudo-programs/record-use— 记录小模型使用伪程序的成败
  DELETE /experience/pseudo-programs         — 清空所有伪程序
"""

from __future__ import annotations

import logging
import os
import shutil
from typing import Optional

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/config/experience/pseudo-programs", tags=["experience"])


@router.get("", response_model=dict, summary="List all compiled pseudo-programs (PAW)")
async def list_pseudo_programs() -> dict:
    """列出所有已编译的伪程序（PAW 蒸馏产物）。

    返回每个伪程序的元信息：spec、task_type、指令步骤数、
    使用/成功/失败次数、优先级等，供前端展示蒸馏成果。
    """
    try:
        from ...agents.experience.distiller import PlaybookDistiller

        distiller = PlaybookDistiller()
        programs = distiller.list_pseudo_programs()
        return {"programs": programs, "total": len(programs)}
    except Exception as e:
        logger.warning("Failed to list pseudo-programs: %s", e)
        return {"programs": [], "total": 0}


@router.get("/stats", response_model=dict, summary="Get pseudo-program statistics")
async def get_pseudo_program_stats() -> dict:
    """获取伪程序蒸馏统计：编译总数、使用总数、成功总数、失败总数。

    让用户一眼看到「大模型成功 → 蒸馏 → 小模型复用」闭环的整体效果。
    """
    try:
        from ...agents.experience.distiller import PlaybookDistiller

        distiller = PlaybookDistiller()
        programs = distiller.list_pseudo_programs()
        total_uses = sum(p.get("uses", 0) for p in programs)
        total_successes = sum(p.get("successes", 0) for p in programs)
        total_failures = sum(p.get("failures", 0) for p in programs)
        total_instructions = sum(len(p.get("instructions", [])) for p in programs)
        task_types = sorted(set(p.get("task_type", "") for p in programs))

        return {
            "total_programs": len(programs),
            "total_uses": total_uses,
            "total_successes": total_successes,
            "total_failures": total_failures,
            "total_instructions": total_instructions,
            "task_types": task_types,
            "reuse_rate": round(total_successes / total_uses, 3) if total_uses > 0 else 0.0,
        }
    except Exception as e:
        logger.warning("Failed to get pseudo-program stats: %s", e)
        return {
            "total_programs": 0,
            "total_uses": 0,
            "total_successes": 0,
            "total_failures": 0,
            "total_instructions": 0,
            "task_types": [],
            "reuse_rate": 0.0,
        }


class CompilePseudoProgramRequest(BaseModel):
    """Request body for manually triggering pseudo-program compilation."""
    task_type: Optional[str] = Field(
        default=None,
        description="Filter by task type when searching records to compile",
    )
    min_success_count: int = Field(
        default=1,
        ge=1,
        le=20,
        description="Minimum success count for a record to be eligible",
    )


@router.post("/compile", response_model=dict, summary="Manually trigger compilation")
async def compile_pseudo_programs(
    body: CompilePseudoProgramRequest = Body(default=CompilePseudoProgramRequest()),
) -> dict:
    """手动触发伪程序编译。

    扫描所有大模型成功的经验记录，将尚未编译的成功轨迹
    编译为伪程序。返回新编译的程序数量和列表。

    这让用户可以在前端主动触发「蒸馏」操作，而不需要等待
    自动触发，增强可感知性。
    """
    try:
        from ...agents.experience.distiller import PlaybookDistiller
        from ...agents.experience.store import get_experience_store
        from ...agents.experience.schema import TaskOutcome

        store = get_experience_store()
        distiller = PlaybookDistiller()
        all_records = store.all_records()

        eligible = [
            r for r in all_records
            if r.outcome == TaskOutcome.SUCCESS
            and r.successful_tool_sequence
            and r.successes >= body.min_success_count
        ]

        if body.task_type:
            eligible = [r for r in eligible if r.task_type == body.task_type]

        compiled = []
        for record in eligible:
            try:
                path = distiller.maybe_compile_pseudo_program(record)
                if path:
                    compiled.append({
                        "record_id": record.id,
                        "task_type": record.task_type,
                        "intent": record.intent_summary[:80],
                        "path": path,
                    })
            except Exception:
                continue

        return {
            "ok": True,
            "scanned": len(eligible),
            "compiled": len(compiled),
            "programs": compiled,
        }
    except Exception as e:
        logger.warning("Failed to compile pseudo-programs: %s", e)
        return {"ok": False, "error": str(e), "scanned": 0, "compiled": 0, "programs": []}


class RecordPseudoProgramUseRequest(BaseModel):
    """Request body for recording a pseudo-program usage event."""
    program_id: str = Field(..., description="Pseudo-program ID")
    success: bool = Field(..., description="Whether the small model succeeded")


@router.post("/record-use", response_model=dict, summary="Record a usage event")
async def record_pseudo_program_use(
    body: RecordPseudoProgramUseRequest = Body(...),
) -> dict:
    """记录伪程序的一次使用事件（成功/失败）。

    小模型使用伪程序执行任务后，调用此端点更新统计，
    让前端可以实时展示伪程序的有效性。
    """
    try:
        from ...agents.experience.pseudo_program import (
            PseudoProgram,
            get_pseudo_program_store,
        )

        store = get_pseudo_program_store()
        programs = store.list_all()

        for p in programs:
            if p.get("program_id") == body.program_id:
                program = PseudoProgram.from_dict(p)
                program.record_use(body.success)
                store.save(program)
                return {
                    "ok": True,
                    "program_id": body.program_id,
                    "uses": program.uses,
                    "successes": program.successes,
                    "failures": program.failures,
                    "priority": round(program.priority, 2),
                }

        raise HTTPException(
            status_code=404,
            detail=f"Pseudo-program {body.program_id} not found",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Failed to record pseudo-program use: %s", e)
        return {"ok": False, "error": str(e)}


@router.delete("", response_model=dict, summary="Clear all pseudo-programs")
async def clear_pseudo_programs() -> dict:
    """清空所有已编译的伪程序文件。

    保留经验记录本身，只清除蒸馏出的伪程序文件。
    让用户可以在需要时重新蒸馏。
    """
    try:
        from ...agents.experience.pseudo_program import get_pseudo_program_store

        store = get_pseudo_program_store()
        removed = 0
        if os.path.isdir(store.data_dir):
            for entry in os.listdir(store.data_dir):
                entry_path = os.path.join(store.data_dir, entry)
                if os.path.isdir(entry_path):
                    shutil.rmtree(entry_path)
                    removed += 1
        return {"removed": removed, "ok": True}
    except Exception as e:
        logger.warning("Failed to clear pseudo-programs: %s", e)
        return {"removed": 0, "ok": False, "error": str(e)}


# ── P3-2: Causal Analysis ──────────────────────────────────────────

@router.get("/causal-analysis/{program_id}", response_model=dict, summary="Analyze a failing program")
async def analyze_program_failures(program_id: str) -> dict:
    """P3-2: 对低成功率的伪程序做因果分析，返回根因和修复建议。"""
    try:
        from ...agents.experience.pseudo_program import get_pseudo_program_store
        from ...agents.experience.causal_analyzer import get_causal_analyzer

        store = get_pseudo_program_store()
        programs = store.list_all()
        target_data = None
        for p in programs:
            if p.get("program_id") == program_id:
                target_data = p
                break
        if target_data is None:
            raise HTTPException(status_code=404, detail=f"Program {program_id} not found")

        from ...agents.experience.pseudo_program import PseudoProgram
        program = PseudoProgram.from_dict(target_data)
        analyzer = get_causal_analyzer()
        result = analyzer.analyze(program)

        return {
            "ok": True,
            "program_id": program_id,
            "root_cause": result.root_cause.value,
            "confidence": round(result.confidence, 2),
            "evidence": result.evidence,
            "recommended_fix": result.recommended_fix,
            "causal_graph": result.causal_graph,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Failed to analyze program: %s", e)
        return {"ok": False, "error": str(e)}


# ── P3-3: Meta Pattern Mining ──────────────────────────────────────

@router.post("/mine-meta-patterns", response_model=dict, summary="Mine meta-patterns from programs")
async def mine_meta_patterns() -> dict:
    """P3-3: 从现有伪程序中挖掘元模式（抽象工具序列模式）。"""
    try:
        from ...agents.experience.meta_pattern import get_meta_pattern_miner

        miner = get_meta_pattern_miner()
        patterns = miner.mine()

        return {
            "ok": True,
            "patterns": [p.to_dict() for p in patterns],
            "total": len(patterns),
        }
    except Exception as e:
        logger.warning("Failed to mine meta-patterns: %s", e)
        return {"ok": False, "error": str(e), "patterns": [], "total": 0}


@router.get("/meta-patterns", response_model=dict, summary="List all meta-patterns")
async def list_meta_patterns() -> dict:
    """列出所有已挖掘的元模式。"""
    try:
        from ...agents.experience.meta_pattern import get_meta_pattern_miner

        miner = get_meta_pattern_miner()
        patterns = miner.load_patterns()

        return {
            "ok": True,
            "patterns": [p.to_dict() for p in patterns],
            "total": len(patterns),
        }
    except Exception as e:
        logger.warning("Failed to list meta-patterns: %s", e)
        return {"ok": False, "error": str(e), "patterns": [], "total": 0}


# ── P5-1: Preference Pairs ─────────────────────────────────────────

@router.get("/preference-pairs", response_model=dict, summary="List preference pairs")
async def list_preference_pairs(task_type: str = "") -> dict:
    """P5-1: 列出从经验库中挖掘的偏好对（成功 vs 失败轨迹）。"""
    try:
        from ...agents.experience.preference_pair import get_preference_pair_collector

        collector = get_preference_pair_collector()
        pairs = collector.collect(task_type=task_type, top_k=20)

        return {
            "ok": True,
            "pairs": [
                {
                    "task_type": p.task_type,
                    "intent": p.intent,
                    "chosen_tools": p.chosen_tools,
                    "rejected_tools": p.rejected_tools,
                    "reason": p.reason,
                }
                for p in pairs
            ],
            "total": len(pairs),
        }
    except Exception as e:
        logger.warning("Failed to list preference pairs: %s", e)
        return {"ok": False, "error": str(e), "pairs": [], "total": 0}


# ── P5-2: Task Transfer ────────────────────────────────────────────

@router.post("/transfer", response_model=dict, summary="Transfer a program from a similar task")
async def transfer_program(task_type: str = "") -> dict:
    """P5-2: 为没有伪程序的任务类型迁移相似任务的程序。"""
    try:
        from ...agents.experience.task_transfer import get_task_transfer_miner

        miner = get_task_transfer_miner()
        program = miner.find_transfer(task_type)

        if program is None:
            return {"ok": False, "error": "No transferable program found"}

        # Save the transferred program
        from ...agents.experience.pseudo_program import get_pseudo_program_store
        store = get_pseudo_program_store()
        store.save(program)

        return {
            "ok": True,
            "program_id": program.program_id,
            "task_type": program.task_type,
            "spec": program.spec,
            "status": program.status,
        }
    except Exception as e:
        logger.warning("Failed to transfer program: %s", e)
        return {"ok": False, "error": str(e)}


# ── P4-2: Pseudo-Program Editor ────────────────────────────────────

class EditProgramRequest(BaseModel):
    """Request body for editing a pseudo-program."""
    program_id: str = Field(..., description="Program ID to edit")
    spec: Optional[str] = None
    instructions: Optional[list] = None
    preconditions: Optional[list] = None
    fallback: Optional[str] = None
    avoid_tools: Optional[list] = None
    priority: Optional[float] = None
    status: Optional[str] = None


@router.put("/edit", response_model=dict, summary="Edit a pseudo-program")
async def edit_pseudo_program(body: EditProgramRequest = Body(...)) -> dict:
    """P4-2: 手动编辑伪程序的属性（spec、指令、前置条件等）。"""
    try:
        from ...agents.experience.pseudo_program import (
            PseudoProgram,
            ProgramInstruction,
            get_pseudo_program_store,
        )

        store = get_pseudo_program_store()
        programs = store.list_all()
        target_data = None
        for p in programs:
            if p.get("program_id") == body.program_id:
                target_data = p
                break
        if target_data is None:
            raise HTTPException(status_code=404, detail=f"Program {body.program_id} not found")

        program = PseudoProgram.from_dict(target_data)

        # Apply edits
        if body.spec is not None:
            program.spec = body.spec[:256]
        if body.instructions is not None:
            program.instructions = [ProgramInstruction.from_dict(i) for i in body.instructions]
        if body.preconditions is not None:
            program.preconditions = body.preconditions
        if body.fallback is not None:
            program.fallback = body.fallback[:200]
        if body.avoid_tools is not None:
            program.avoid_tools = body.avoid_tools
        if body.priority is not None:
            program.priority = body.priority
        if body.status is not None:
            program.status = body.status

        store.save(program)

        return {
            "ok": True,
            "program_id": program.program_id,
            "spec": program.spec,
            "version": program.version,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Failed to edit program: %s", e)
        return {"ok": False, "error": str(e)}


# ── P4-1: Enhanced Stats ───────────────────────────────────────────

@router.get("/enhanced-stats", response_model=dict, summary="Get enhanced distillation stats")
async def get_enhanced_stats() -> dict:
    """P4-1: 增强版蒸馏统计，包含推理链质量、聚合信息、注入决策统计。"""
    try:
        from ...agents.experience.distiller import PlaybookDistiller

        distiller = PlaybookDistiller()
        programs = distiller.list_pseudo_programs()

        total_uses = sum(p.get("uses", 0) for p in programs)
        total_successes = sum(p.get("successes", 0) for p in programs)
        total_failures = sum(p.get("failures", 0) for p in programs)
        total_instructions = sum(len(p.get("instructions", [])) for p in programs)

        # P1-1: reasoning quality
        programs_with_rationale = sum(
            1 for p in programs
            if any(
                len(i.get("rationale", "")) > 10
                for i in p.get("instructions", [])
            )
        )
        avg_rationale_len = 0
        total_rationale = 0
        total_steps = 0
        for p in programs:
            for i in p.get("instructions", []):
                total_rationale += len(i.get("rationale", ""))
                total_steps += 1
        avg_rationale_len = round(total_rationale / max(1, total_steps), 1)

        # P1-2: aggregation stats
        aggregated_programs = sum(
            1 for p in programs
            if p.get("source_count", 1) > 1
        )
        total_source_count = sum(p.get("source_count", 1) for p in programs)

        # P1-3: param constraints
        programs_with_constraints = sum(
            1 for p in programs
            if any(
                i.get("param_constraints")
                for i in p.get("instructions", [])
            )
        )

        # Confidence distribution
        confidence_buckets = {"1.0": 0, "0.5-0.99": 0, "<0.5": 0}
        for p in programs:
            for i in p.get("instructions", []):
                conf = i.get("confidence", 1.0)
                if conf >= 1.0:
                    confidence_buckets["1.0"] += 1
                elif conf >= 0.5:
                    confidence_buckets["0.5-0.99"] += 1
                else:
                    confidence_buckets["<0.5"] += 1

        return {
            "total_programs": len(programs),
            "total_uses": total_uses,
            "total_successes": total_successes,
            "total_failures": total_failures,
            "total_instructions": total_instructions,
            "reuse_rate": round(total_successes / total_uses, 3) if total_uses > 0 else 0.0,
            # P1-1
            "programs_with_rationale": programs_with_rationale,
            "avg_rationale_length": avg_rationale_len,
            # P1-2
            "aggregated_programs": aggregated_programs,
            "total_source_count": total_source_count,
            # P1-3
            "programs_with_param_constraints": programs_with_constraints,
            # P2-2
            "confidence_distribution": confidence_buckets,
        }
    except Exception as e:
        logger.warning("Failed to get enhanced stats: %s", e)
        return {"error": str(e)}
