# -*- coding: utf-8 -*-
"""技能自动提炼（SkillFactory 自包含版）。

把自进化技术参考文档「成功轨迹 → 抽象为可复用 Skill」落地：

1. 采集成功轨迹：feedback 中 rating>=4 的 A1 轮次 + 对应工具调用序列。
2. 去噪与抽象：对相同「意图标签」的成功模式做聚类，剔除偶发噪声。
3. 提炼：当某模式出现次数 >= skill_min_support 且置信度达标，生成一条
   Skill（名称 / 触发条件 / 步骤 / 反模式），写入 skills.jsonl。
4. 与 auto_evolve 对接：提炼出的 Skill 可作为器官热替换的候选。

设计借鉴早期 EDA 原型项目 skill_recorder/analyzer（去噪）+ denoise（信噪比过滤）
+ selector（置信度选择），但去掉对 yanzhiticore 的依赖。
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional, TYPE_CHECKING

from .config import engine_config
from .store import JsonlStore, utc_now_iso

if TYPE_CHECKING:
    from .apex_layer import ProgramAsset, ProgramLibrary

logger = logging.getLogger("yzt.engine.skill_extract")


@dataclass
class Skill:
    """一条提炼出的可复用技能。"""

    name: str
    intent: str          # 触发意图（抽象后的标签）
    steps: list[str]     # 推荐执行步骤
    anti_patterns: list[str] = field(default_factory=list)
    failure_examples: list[dict[str, Any]] = field(default_factory=list)
    support: int = 0     # 支撑该 Skill 的成功轨迹数
    confidence: float = 0.0
    adopted: bool = False
    ts: str = field(default_factory=utc_now_iso)


# 意图归一化：把用户措辞映射为稳定标签
_INTENT_PATTERNS = [
    (r"检索|搜索|查找|查一下", "search"),
    (r"总结|归纳|摘要|提炼", "summarize"),
    (r"写|生成|创作|起草", "generate"),
    (r"分析|诊断|排查|定位", "diagnose"),
    (r"修改|修复|调整|改", "modify"),
    (r"翻译|转换", "translate"),
]


def normalize_intent(text: str) -> str:
    """把自然语言意图归一化为稳定标签（未命中则返回哈希短码）。"""
    for pat, label in _INTENT_PATTERNS:
        if re.search(pat, text):
            return label
    return "intent_" + str(abs(hash(text)) % 10000)


def extract_anti_patterns(trajectory: dict[str, Any]) -> list[str]:
    """从一条失败轨迹中提炼反模式（已踩过的坑）。

    反模式用于写进 Skill.anti_patterns，让后续同类任务主动规避。提炼规则：

    * 若轨迹带有显式错误文本，提取其核心原因作为一条反模式。
    * 把"导致失败的末步动作"概括为一句"不要先做 X"的避坑提示。
    * 过滤空文本与纯空白，去重由调用方负责。

    Args:
        trajectory: 失败轨迹记录（含 intent / steps / error 等字段）。

    Returns:
        提炼出的反模式列表（可能为空）。
    """
    patterns: list[str] = []
    steps = trajectory.get("steps") or []
    error = (trajectory.get("error") or "").strip()
    if error:
        # 取错误首句（去掉换行与多余空白），作为成因反模式
        first_line = error.splitlines()[0].strip()
        if first_line:
            patterns.append(f"失败成因：{first_line}")
    if steps:
        last_step = steps[-1].strip()
        if last_step:
            patterns.append(f"避免首先执行：{last_step}")
    return patterns


class SkillFactory:
    """技能提炼工厂。"""

    def __init__(self, data_dir: Optional[str] = None) -> None:
        cfg = engine_config()
        base = data_dir or cfg.data_dir
        self._traj = JsonlStore(os.path.join(base, "success_traces.jsonl"))
        self._skill = JsonlStore(os.path.join(base, "skills.jsonl"))
        # 失败轨迹库：rating 低于阈值的轨迹在此沉淀，用于反模式提炼。
        self._fail = JsonlStore(os.path.join(base, "failure_traces.jsonl"))

    def record_success(
        self,
        intent_text: str,
        steps: list[str],
        session_id: str = "",
        turn_id: str = "",
        rating: float = 5.0,
    ) -> Optional[Skill]:
        """记录一条成功轨迹；若达到提炼阈值则产出 Skill 并返回。"""
        if rating < 4.0:
            return None
        intent = normalize_intent(intent_text)
        rec = {
            "intent": intent,
            "intent_text": intent_text,
            "steps": steps,
            "session_id": session_id,
            "turn_id": turn_id,
            "rating": rating,
            "ts": utc_now_iso(),
        }
        self._traj.append(rec)
        # 统计该意图支撑数
        support = sum(1 for r in self._traj.load() if r.get("intent") == intent)
        if support >= engine_config().skill_min_support:
            return self._distill(intent)
        return None

    def record_failure(
        self,
        intent_text: str,
        steps: list[str],
        session_id: str = "",
        turn_id: str = "",
        rating: float = 1.0,
        error: str = "",
    ) -> Optional[Skill]:
        """记录一条失败轨迹，并由此提炼/回填反模式（anti_patterns）。

        借鉴 EnvHarness 框架中"失败样本同样参与强化"的思路：失败轨迹不直接
        丢弃，而是沉淀为反模式，回填到同名 Skill（若存在），供后续避坑。

        Args:
            intent_text: 原始意图文本（与成功轨迹同一归一化口径）。
            steps: 导致失败的执行步骤序列。
            rating: 评分，应当低于成功阈值（< cfg.min_rating）。
            error: 失败原因/异常文本。

        Returns:
            若命中已存在 Skill 并成功回填反模式，返回该 Skill；否则 None。
        """
        if rating >= 4.0:
            # 评分达标视为成功，不应走失败分支
            return None
        intent = normalize_intent(intent_text)
        rec = {
            "intent": intent,
            "intent_text": intent_text,
            "steps": steps,
            "session_id": session_id,
            "turn_id": turn_id,
            "rating": rating,
            "error": error,
            "ts": utc_now_iso(),
        }
        self._fail.append(rec)

        # 从失败轨迹提炼反模式
        anti_patterns = extract_anti_patterns(rec)
        if not anti_patterns:
            return None

        # 回填到同名 Skill（若存在）
        name = f"skill_{intent}"
        updated = False
        items = self._skill.load()
        for it in items:
            if it.get("name") == name:
                existing = it.get("anti_patterns") or []
                for ap in anti_patterns:
                    if ap not in existing:
                        existing.append(ap)
                it["anti_patterns"] = existing
                fails = it.get("failure_examples") or []
                fails.append(rec)
                it["failure_examples"] = fails
                it["failure_count"] = it.get("failure_count", 0) + 1
                updated = True
        if updated:
            # 重写 skills.jsonl
            os.remove(self._skill.path)
            for it in items:
                self._skill.append(it)
            logger.info("失败轨迹反模式回填 name=%s patterns=%s", name, anti_patterns)
            matched = next(it for it in items if it.get("name") == name)
            return Skill(**{k: matched.get(k) for k in (
                "name", "intent", "steps", "anti_patterns", "failure_examples",
                "failure_count", "support", "confidence", "adopted", "ts",
            )})
        # 未命中已有 Skill 时，创建仅含反模式的占位 Skill，
        # 使后续探索能感知该意图的失败历史，避免重复踩坑
        placeholder = {
            "name": name,
            "intent": intent,
            "steps": steps,
            "anti_patterns": anti_patterns,
            "failure_examples": [rec],
            "failure_count": 1,
            "support": 0,
            "confidence": 0.0,
            "adopted": False,
            "ts": rec["ts"],
        }
        self._skill.append(placeholder)
        logger.info("失败轨迹新建占位 Skill name=%s patterns=%s", name, anti_patterns)
        return Skill(**{k: placeholder[k] for k in (
            "name", "intent", "steps", "anti_patterns", "failure_examples",
            "failure_count", "support", "confidence", "adopted", "ts",
        )})

    def _distill(self, intent: str) -> Optional[Skill]:
        """对意图做聚类提炼，产出 Skill（若置信度达标）。"""
        related = [r for r in self._traj.load() if r.get("intent") == intent]
        # 步骤去噪：统计每条 step 的出现频率，保留高频步骤
        step_counter: Counter = Counter()
        for r in related:
            for s in r.get("steps", []):
                step_counter[s] += 1
        total = len(related)
        # 信噪比过滤：保留在 >=60% 轨迹中出现的步骤
        kept_steps = [s for s, c in step_counter.most_common() if c / total >= 0.6]
        if not kept_steps:
            return None
        confidence = min(0.95, step_counter.most_common(1)[0][1] / total)
        if confidence < engine_config().skill_confidence_threshold:
            return None
        name = f"skill_{intent}"
        skill = Skill(
            name=name,
            intent=intent,
            steps=kept_steps,
            support=total,
            confidence=round(confidence, 3),
        )
        # 若同名 Skill 已存在则不重复写
        if any(s.get("name") == name for s in self._skill.all()):
            return skill
        self._skill.append(skill.__dict__)
        logger.info("技能提炼产出 name=%s intent=%s conf=%.2f", name, intent, confidence)
        return skill

    def skills(self, only_unadopted: bool = False) -> list[dict[str, Any]]:
        items = self._skill.all()
        if only_unadopted:
            items = [i for i in items if not i.get("adopted", False)]
        return items

    def skill_to_paw(
        self,
        skill: Skill,
        library: "ProgramLibrary",
    ) -> "Optional[ProgramAsset]":
        """将一条提炼出的 Skill 编译为 PAW 程序资产并注册到程序库。

        这是"用户使用过程中沉淀方法 → 自动生成 PAW"的关键桥接方法：
        - Skill 是从用户成功轨迹中聚类提炼的行为模式（步骤序列）
        - ProgramAsset 是可复用、可路由、可组合的永久程序资产
        - 本方法做的是"格式转换 + 注册"，不涉及 LLM 调用，零额外成本

        转换规则：
        - asset_type = "skill"（行为模式资产，非代码补丁）
        - content = Skill 的 steps 序列 JSON
        - spec = 意图描述 + 验收标准（从 intent + steps 推导）
        - verification_score = Skill.confidence（置信度即验证分）
        - 若同名程序已存在则升级版本（ProgramLibrary.register 自动处理）

        Args:
            skill: 从成功轨迹提炼出的 Skill
            library: APEX 程序库

        Returns:
            注册成功的 ProgramAsset，或 None（注册失败/已存在且未升级）
        """
        from .apex_layer import EvolutionLayer, ProgramAsset

        # 构建 spec —— 能力规格描述
        spec = f"intent={skill.intent};steps={'|'.join(skill.steps)};support={skill.support}"

        # 构建 content —— 步骤序列的 JSON
        import json
        content = json.dumps({
            "name": skill.name,
            "intent": skill.intent,
            "steps": skill.steps,
            "anti_patterns": skill.anti_patterns,
            "support": skill.support,
            "confidence": skill.confidence,
        }, ensure_ascii=False)

        content_hash = hashlib.md5(content.encode()).hexdigest()[:16]
        spec_hash = hashlib.md5(spec.encode()).hexdigest()[:16]

        # 检查是否已存在相同内容的程序（避免重复注册）
        existing = library.get_by_name(skill.name)
        if existing and existing.content_hash == content_hash:
            logger.debug("Skill 已编译为 PAW 且内容未变: %s", skill.name)
            return existing

        asset = ProgramAsset(
            program_id=f"skill-{skill.name}-{uuid.uuid4().hex[:8]}",
            name=skill.name,
            spec=spec,
            spec_hash=spec_hash,
            version="1.0.0",
            layer=EvolutionLayer.L1_CAPABILITY,
            asset_type="skill",
            content=content,
            content_hash=content_hash,
            verification_score=skill.confidence,
            verification_report={
                "source": "user_feedback_distillation",
                "support": skill.support,
                "confidence": skill.confidence,
                "anti_patterns_count": len(skill.anti_patterns),
            },
            source_entry_id=f"skill_factory:{skill.name}",
        )
        ok = library.register(asset)
        if ok:
            logger.info(
                "Skill → PAW 编译成功: %s (score=%.2f, support=%d)",
                skill.name, skill.confidence, skill.support,
            )
            return asset
        return None

    def compile_to_paw(
        self,
        library: "ProgramLibrary",
        only_unadopted: bool = True,
    ) -> list[str]:
        """批量将已提炼的 Skill 编译为 PAW 程序资产。

        供 orchestrator 在 RSI 循环或定时任务中调用，把积累的 Skill
        批量固化为可复用程序资产。

        Args:
            library: APEX 程序库
            only_unadopted: 只编译未采纳的 Skill

        Returns:
            成功编译为 PAW 的 Skill 名称列表
        """
        compiled: list[str] = []
        for item in self._skill.all():
            if only_unadopted and item.get("adopted", False):
                continue
            skill = Skill(
                name=item.get("name", ""),
                intent=item.get("intent", ""),
                steps=item.get("steps", []),
                anti_patterns=item.get("anti_patterns", []),
                support=item.get("support", 0),
                confidence=item.get("confidence", 0.0),
                adopted=item.get("adopted", False),
                ts=item.get("ts", ""),
            )
            asset = self.skill_to_paw(skill, library)
            if asset is not None:
                compiled.append(skill.name)
        if compiled:
            logger.info("批量 Skill → PAW 编译完成: %d 个", len(compiled))
        return compiled

    def adopt(self, name: str) -> bool:
        """标记技能为已采纳（供 auto_evolve 器官热替换消费）。"""
        changed = False
        for item in self._skill.load():
            if item.get("name") == name and not item.get("adopted"):
                item["adopted"] = True
                changed = True
        if changed:
            import os

            os.remove(self._skill.path)
            for it in self._skill.all():
                self._skill.append(it)
        return changed

    def summary(self) -> dict[str, Any]:
        return {
            "success_traces": self._traj.count(),
            "skills_mined": len(self._skill.all()),
            "open_skills": len(self.skills(only_unadopted=True)),
        }
