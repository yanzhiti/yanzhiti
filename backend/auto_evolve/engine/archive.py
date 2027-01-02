# -*- coding: utf-8 -*-
"""DGM 式存档树（EvolutionArchive）。

借鉴 Darwin Gödel Machine 的 archive 设计：每次进化尝试（一轮 RSI 循环的
"提议 → 验证 → 采纳/拒绝"）都记录为一个 ArchiveEntry，条目之间通过
parent_id 形成树状谱系，支持：

1. 记录（record）：把一条进化尝试写入存档，自动更新父节点 children 列表。
2. 去重（is_duplicate）：基于关键词重叠率检查候选是否与历史重复。
3. 变异采样（sample_variant）：从已采纳的成功条目中采样一个做变异父本。
4. 谱系追溯（lineage）：从叶节点追溯到根的完整变异链。
5. 度量对比（compare_metrics）：对比采纳前后的 metrics，判断改进效果。
6. 统计（stats）：采纳率、根节点数、平均链长等。
7. Genome 快照（save_genome / load_genome）：每次采纳保存完整源码快照，
   参照 ruoxianzhi 的 gen_*_brain.py 模式，支持世代回溯与侧支采样。
8. 侧支探索（sample_side_branch）：以指定概率从历史 genome 中采样旧版本
   作为变异父本，避免进化陷入局部最优。

存档是纯数据结构，不执行任何代码变更，遵循"候选 ≠ 执行"安全原则。
所有公共方法 no_raise。
"""
from __future__ import annotations

import json
import logging
import os
import re
import random
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from .config import engine_config
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.archive")


@dataclass
class ArchiveEntry:
    """存档树中的一个节点：一条进化尝试的完整记录。

    经验资产化扩展（EvoMap 对齐）：
    - experience: 结构化经验资产，将一次性进化尝试提炼为可复用知识
    - attribution: 失败归因链，精确定位失败环节以指导下一轮改进
    """

    entry_id: str                         # 唯一 ID
    round: int                             # RSI 循环轮次
    weakness: dict                        # 触发弱点
    proposal: dict                         # 改进候选
    validation_result: dict               # 验证结果
    adopted: bool = False                 # 是否被采纳
    parent_id: str = ""                   # 父节点（变异来源）
    children_ids: list[str] = field(default_factory=list)
    metrics_before: dict = field(default_factory=dict)
    metrics_after: dict = field(default_factory=dict)
    ts: str = field(default_factory=utc_now_iso)
    # ── 经验资产化字段（EvoMap 对齐） ──
    experience: Optional[dict] = None     # 结构化经验资产
    #   结构: {
    #     "pattern": str,           # 提炼的模式/洞察
    #     "applicable_when": str,   # 适用条件
    #     "evidence": str,          # 实验依据
    #     "cost_tokens": int,       # Token 消耗
    #     "failure_boundary": str,  # 失效边界
    #     "inherited_by": [str],    # 继承此经验的 entry_id 列表
    #     "inherited_from": [str],  # 此经验继承自哪些 entry_id
    #   }
    attribution: Optional[dict] = None    # 失败归因链
    #   结构: {
    #     "hypothesis": str,        # 被验证的假设
    #     "method": str,            # 采用的方法
    #     "code_changed": [str],    # 变更的代码/文件
    #     "params_changed": dict,   # 变更的参数
    #     "failure_point": str,     # 失败环节 (hypothesis/method/code/params)，
    #                               # 空字符串表示成功无失败
    #   }
    # ── 回滚与 Diff 字段（B3/B4 可视化） ──
    status: str = "active"                 # active / rolled_back / superseded
    checkpoint_id: str = ""                # Git 检查点 commit hash（关联回滚）
    diff_patch: str = ""                   # unified diff 补丁（B4 预览）
    superseded_by: str = ""                # 回滚操作来源 entry_id
    # ── B5 因果分析元数据 ──
    metadata: Optional[dict] = None         # 扩展元数据（causal_graph 等）
    # ── 真谱系锚点（2026-12-23 P1-5）──
    # 档案节点不能只有一个 parent_id 字符串：必须能指回一个真实 git 代码状态。
    # code_commit = 本条裁决所依据的代码快照（未落袋）或落袋后的 commit（已合入）；
    # benchmark_score = 本轮机 fitness 的基准通过率（fast/frozen/heldout 最保守值）。
    code_commit: str = ""
    benchmark_score: float = 0.0
    # benchmark_total = 本条 benchmark_score 的**分母**（与 score 同一 capture 的
    # total_count；0 = 未评测/未知）。同分不同分母的通过率跨时间不可比
    # （fast 档用例数 749→802 随测试增长），champion 合用门靠它判可比性。
    benchmark_total: int = 0
    # cost_seconds = 本条候选从开始执行到归档的墙钟秒数（执行+验收+fitness 全包，
    # 2026-12-23 P1-5 C）。消费者：stats() 的 avg_cost_seconds / total_cost_seconds
    # → /api/rsi/archive 与 rsi_loop.status()["archive"]。
    cost_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """序列化为 dict（不含 callable）。"""
        d: dict[str, Any] = {
            "entry_id": self.entry_id,
            "round": self.round,
            "weakness": self.weakness,
            "proposal": self.proposal,
            "validation_result": self.validation_result,
            "adopted": self.adopted,
            "parent_id": self.parent_id,
            "children_ids": self.children_ids,
            "metrics_before": self.metrics_before,
            "metrics_after": self.metrics_after,
            "ts": self.ts,
        }
        if self.experience is not None:
            d["experience"] = self.experience
        if self.attribution is not None:
            d["attribution"] = self.attribution
        if self.status != "active":
            d["status"] = self.status
        if self.checkpoint_id:
            d["checkpoint_id"] = self.checkpoint_id
        if self.code_commit:
            d["code_commit"] = self.code_commit
        if self.benchmark_score:
            d["benchmark_score"] = self.benchmark_score
        if self.benchmark_total:
            d["benchmark_total"] = self.benchmark_total
        if self.cost_seconds:
            d["cost_seconds"] = self.cost_seconds
        if self.diff_patch:
            d["diff_patch"] = self.diff_patch
        if self.superseded_by:
            d["superseded_by"] = self.superseded_by
        if self.metadata is not None:
            d["metadata"] = self.metadata
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ArchiveEntry":
        """从 dict 反序列化。兼容旧数据（无 experience/attribution 字段）。"""
        return cls(
            entry_id=d.get("entry_id", ""),
            round=d.get("round", 0),
            weakness=d.get("weakness", {}),
            proposal=d.get("proposal", {}),
            validation_result=d.get("validation_result", {}),
            adopted=d.get("adopted", False),
            parent_id=d.get("parent_id", ""),
            children_ids=d.get("children_ids", []),
            metrics_before=d.get("metrics_before", {}),
            metrics_after=d.get("metrics_after", {}),
            ts=d.get("ts", ""),
            experience=d.get("experience", ""),      # 旧数据无此字段 → None
            attribution=d.get("attribution"),    # 旧数据无此字段 → None
            status=d.get("status", "active"),    # 旧数据无此字段 → active
            checkpoint_id=d.get("checkpoint_id", ""),
            code_commit=d.get("code_commit", ""),
            benchmark_score=float(d.get("benchmark_score", 0.0) or 0.0),
            benchmark_total=int(d.get("benchmark_total", 0) or 0),
            cost_seconds=float(d.get("cost_seconds", 0.0) or 0.0),
            diff_patch=d.get("diff_patch", ""),
            superseded_by=d.get("superseded_by", ""),
            metadata=d.get("metadata"),             # B5: 因果分析等元数据
        )


class EvolutionArchive:
    """DGM 式存档树。

    纯数据结构，不执行任何代码变更。支持：
    - 树状结构：候选可从历史成功项变异而来（parent_id）
    - 采样、变异、去重
    - 问题多样性去重 + 候选变异采样
    """

    # 「未采纳重复」容忍度（2026-12-08 生产实测）：同 remedy 的提案被
    # record 后，下一轮面对同一弱点再提相同措辞会与自身历史记录 sim=1.0，
    # 被判重永久封杀 → 2026-12-08 的 6/6 提案全灭、92 轮零提案死锁。
    # 已采纳验证过的相同方案仍硬拦；未采纳的只容忍有限次重试，
    # 换招由 rsi_loop._should_drop_for_repetition + _repetition_hint 负责。
    MAX_UNADOPTED_DUPLICATES = 2
    # 只有「逐字相同/近乎逐字相同」才享受未采纳重试宽限。换措辞的同招数
    # （实测 PROP_A vs PROP_B 相似度 0.750）仍必须硬拦 —— 那正是 104 次
    # 重试的通道，靠它堵住。
    IDENTICAL_RETRY_SIMILARITY = 0.99

    # 非判别性符号：只说明"同一问题域"，不说明"同一改法"。
    # 2026-12-08 第二轮生产探针抓到 5/6 提案被 floor 0.75 误杀，
    # 共享的仅仅是 smtp / sla / send_email / schema 这类领域词
    # （gram 低至 0.02~0.13）。它们必须从"强信号"里剔除；
    # 而 def / _try_llm_repair_layer / json_parser 这类**代码符号**保留，
    # 以维持 104 次换措辞重试的判重防线。
    NON_DISCRIMINATIVE_SYMBOLS = frozenset({
        # 项目运行时工具名（弱点 target 的来源）
        "send_email", "fetch_webpage", "search_documents", "pipeline_stage",
        "parse_json", "prd",
        # 通用协议/度量/领域词
        "smtp", "oauth2", "sla", "p95", "schema", "json", "tls",
    })

    def __init__(self, data_dir: Optional[str] = None) -> None:
        cfg = engine_config()
        base = data_dir or cfg.data_dir
        self._store = JsonlStore(os.path.join(base, "evolution_archive.jsonl"))
        self._index: dict[str, dict] = {}  # entry_id -> entry dict
        self._load_index()

    def _load_index(self) -> None:
        """启动时加载全部条目到内存索引。

        重建 children_ids（2026-12-03）：record() 只把子节点挂到内存中父节点
        上、不回写父节点的持久化副本，导致重载后谱系树全部断裂成叶子
        （真实数据实测 3181/3181 条 parent_id 有效但 children_ids 全空）。
        lineages()/stats()/CMP 谱系聚合都依赖完整的树结构。
        """
        try:
            entries = self._store.load()
        except Exception as e:
            logging.debug('archive: _load_index store.load failed: %s', e)
            return
        for entry in entries:
            entry_id = entry.get("entry_id", "")
            if entry_id:
                self._index[entry_id] = entry
        # 单遍重建：parent_id → children_ids
        for entry in self._index.values():
            pid = entry.get("parent_id", "")
            eid = entry.get("entry_id", "")
            if pid and eid and pid in self._index:
                children = self._index[pid].setdefault("children_ids", [])
                if eid not in children:
                    children.append(eid)

    @staticmethod
    def new_entry_id() -> str:
        """生成唯一 entry_id。"""
        return f"arch_{uuid.uuid4().hex[:12]}"

    def record(self, entry: ArchiveEntry) -> str:
        """记录一条进化尝试，返回 entry_id。

        自动更新父节点的 children_ids 列表。
        """
        data = entry.to_dict()
        self._store.append(data)
        self._index[entry.entry_id] = data
        # 更新父节点的 children 列表
        if entry.parent_id and entry.parent_id in self._index:
            parent = self._index[entry.parent_id]
            if entry.entry_id not in parent.get("children_ids", []):
                parent.setdefault("children_ids", []).append(entry.entry_id)
        logger.info(
            "Archive 记录: id=%s round=%d adopted=%s",
            entry.entry_id, entry.round, entry.adopted,
        )
        return entry.entry_id

    def get(self, entry_id: str) -> Optional[dict]:
        """按 ID 获取条目。"""
        return self._index.get(entry_id)

    def all_entries(self) -> list[dict]:
        """返回全部条目。"""
        return list(self._index.values())

    def adopted_entries(self) -> list[dict]:
        """返回所有已采纳的条目。"""
        return [e for e in self._index.values() if e.get("adopted")]

    # ── 语义级判重的参数 ──
    #: 字符 n-gram 长度（中文按字切，2 字 gram 足以捕捉「掏空/删除」这类改写）
    DUP_NGRAM_N: int = 2
    #: 符号/标识符提取用的正则（用于目标维度判重）
    DUP_SYMBOL_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
    #: target 归一化时视为分隔符的字符（实测 target 字段格式不统一：
    #: "send_email/parse_json" 与 "send_email, parse_json" 指同一批工具）
    DUP_TARGET_SEPARATORS = re.compile(r"[,/、;；\s]+")

    @classmethod
    def _normalize_target(cls, target: str) -> str:
        """归一化 target：统一分隔符、去空白、排序去重。

        **为什么需要**（2026-12-07 实测）：archive 里同一个目标的 target
        字符串有多种写法 —— ``"send_email/parse_json"``、
        ``"send_email, parse_json"``、``"send_email parse_json"``。
        不归一化就会把它们当成不同目标，既漏判（同一目标不同写法），
        又误判（内容高度重合但 target 串不同）。

        归一化后按 token 排序，保证 ``"a/b"`` 与 ``"b,a"`` 等价。
        """
        if not target:
            return ""
        parts = [p for p in cls.DUP_TARGET_SEPARATORS.split(target.strip()) if p]
        return ",".join(sorted(set(parts)))

    @classmethod
    def _semantic_tokens(cls, text: str) -> set[str]:
        """把任意语言的自然语言描述转成可比对的 token 集合。

        **为什么不能用 ``set(text.lower().split())``**（2026-12-07 实测）：
        原实现按空格切词，中文提案整句只有 2~4 个 token，于是
        「彻底删除死代码 X，真正移除 def 行与方法体」与「真正删除 X 的 def
        与方法体，而不是仅掏空方法体」这两个**明显同一招数**的提案，
        Jaccard 相似度算出来是 **0.0** → 判重恒失效 → 进化系统每轮都
        在"提一个新说法"，实际反复用同一个招数。实测该目标被重复尝试
        **104 次**，跨 3 天。

        改为两级特征：
          1. **字符 n-gram**（默认 2 字）—— 对中文与英文都有效，
             不依赖分词器，也不受"换汤不换药"的措辞改写影响；
          2. **标识符集合**（``[A-Za-z_][A-Za-z0-9_]{2,}``）—— 抽出
             ``_try_llm_repair_layer`` / ``json_parser.py`` 这类符号名，
             让"改的是同一个目标"即使措辞完全不同也能被识别。
        """
        if not text:
            return set()
        norm = text.lower()
        # 去掉标点与空白，避免「，」「。」影响 gram 边界
        cleaned = re.sub(r"[^\w一-鿿]+", " ", norm)
        tokens: set[str] = set()
        n = cls.DUP_NGRAM_N
        for chunk in cleaned.split():
            if len(chunk) < n:
                tokens.add(chunk)
                continue
            for i in range(len(chunk) - n + 1):
                tokens.add(chunk[i:i + n])
        # 标识符单独入集合（权重更高，见 _semantic_similarity）
        for sym in cls.DUP_SYMBOL_RE.findall(norm):
            tokens.add("#sym#" + sym.lower())
        return tokens

    @classmethod
    def _semantic_similarity(cls, a: str, b: str) -> float:
        """语义相似度：字符 n-gram Jaccard 与 标识符 Jaccard 的加权。

        **权重设计的依据（2026-12-07 实测）**：
        两条改法不同的提案，只要动了**同一个关键符号**，就极可能是
        同一个招数 —— 实测「掏空方法体」与「真删除 def」两条中文提案
        的字符 gram 相似度只有 0.51（措辞差异大），但标识符 Jaccard
        达 0.667（都动了 ``_try_llm_repair_layer``）。

        若按 gram 主导，判重阈值 0.7 就永远达不到 → 同一个目标仍会
        被反复重试（实测 104 次）。因此：

          - **共有标识符**是与"同一招数"最相关的信号，单独命中即抬高分；
          - 共有标识符**完全一致**时直接判为同一招数（相似度 = 1.0）；
          - gram 相似度作为兜底，覆盖"改了不同符号但做法雷同"的情况。
        """
        ta = cls._semantic_tokens(a)
        tb = cls._semantic_tokens(b)
        if not ta or not tb:
            return 0.0
        gram_a = {t for t in ta if not t.startswith("#sym#")}
        gram_b = {t for t in tb if not t.startswith("#sym#")}
        # 领域词（smtp / sla / 工具名…）只说明同一问题域，不参与"同招"判断。
        sym_a = {t for t in ta if t.startswith("#sym#")
                 and t[5:] not in cls.NON_DISCRIMINATIVE_SYMBOLS}
        sym_b = {t for t in tb if t.startswith("#sym#")
                 and t[5:] not in cls.NON_DISCRIMINATIVE_SYMBOLS}

        if gram_a and gram_b:
            gram_sim = len(gram_a & gram_b) / len(gram_a | gram_b)
        else:
            gram_sim = 0.0

        shared = sym_a & sym_b
        if not sym_a or not sym_b:
            # 没有可比的标识符 → 只能靠 gram（覆盖纯自然语言描述）
            return gram_sim
        # ⚠️ 标识符相同 ≠ 同一招数（2026-12-08 零提案事故根因）：
        # 旧实现里「shared == sym_a == sym_b → return 1.0」，于是凡是同时
        # 提到 smtp / search_documents 的提案，措辞完全不同也算 1.0；
        # 另有「只要有 shared 就 floor 0.75」，同样越过 0.7 阈值。
        # 生产实测当天 6/6 提案被此规则清空 → 92 轮零候选。
        #
        # 正确判据：字符 n-gram 主导（它承载"具体改法"），标识符只作为
        # 小加成（它只说明"同一问题域"）。权重由真实数据夹出：
        #   - 104 次重试那对：gram 0.51 + 0.3*(2/3)=0.71 → 仍判重；
        #   - 当天 6 条真实提案 gram 0.17~0.65，其中 4 条 +0.3 后 <0.7 → 放行。
        sym_ratio = len(shared) / len(sym_a | sym_b)
        if not shared:
            # 无任何共同符号 → 只能靠措辞，不得强抬分（否则无关提案互杀）
            return gram_sim
        if shared == sym_a == sym_b:
            # 符号集**完全相等**：只说明两次提案盯着同一组工具/文件
            # （同一问题域），不代表同一改法 → gram 主导 + 小加成。
            return min(1.0, gram_sim + 0.3 * sym_ratio)
        # 符号集部分重叠：历史 104 次重试的措辞变体正是这种形态
        # （有时提 json_parser，有时不提）→ 保留旧强判据，不能放松。
        return max(gram_sim, 0.75)

    def is_duplicate(
        self, question_or_proposal: str, threshold: float = 0.7,
        target: str = "",
    ) -> bool:
        """语义级去重：检查相似的问题/候选是否已存在。

        **实现已从关键词重叠率改为字符 n-gram + 标识符的语义相似度**
        （2026-12-07，阶段 0.2/0.3）。原实现按空格切词做 Jaccard，
        对中文**完全失效**（整句仅 2~4 个 token，相似度恒为 0.0），
        导致进化系统对同一招数反复重试 104 次。

        同时新增**目标维度**（阶段 0.3）：仅比较 ``remedy`` 文本是不够的，
        因为同一次失败常有多种措辞；这里额外比较提案里记录的
        ``target`` / ``action`` 字段 —— 同一 target 下的不同改法
        （如「掏空方法体」vs「真删除 def」）会被识别为**冲突方案**，
        至少其中一条应当被拦下重规划。

        Args:
            question_or_proposal: 提案/问题文本
            threshold: 语义相似度阈值
            target: 目标标识（可选提示，不单独作为判重依据）。
        """
        if not question_or_proposal:
            return False
        unadopted = 0
        for entry in self._index.values():
            proposal = entry.get("proposal", {}) or {}
            existing = proposal.get("remedy", "")
            if not existing:
                continue
            # target 只作为可选提示保留（2026-12-07 实测：归一化后
            # target 相同直接判重会误杀 77092 对语义不同的提案，且与
            # 「同一目标必须换招」策略升级冲突），判重以语义相似度为准。
            sim = self._semantic_similarity(question_or_proposal, existing)
            if sim <= threshold:
                continue
            # 已采纳验证过的相同方案 = 真重复劳动，继续硬拦。
            if entry.get("adopted"):
                return True
            # 未采纳的**逐字相同**措辞允许有限重试：否则「提案被 record →
            # 下一轮 sim=1.0 被自己封杀」会让同一弱点永久零提案。
            # 换措辞的同招数（sim < 0.99）照旧硬拦，保留 104 次重试防线。
            if sim < self.IDENTICAL_RETRY_SIMILARITY:
                return True
            unadopted += 1
            if unadopted > self.MAX_UNADOPTED_DUPLICATES:
                return True
        return False

    def find_conflicting_proposals(
        self, target: str, action: str = "", threshold: float = 0.7,
    ) -> list[dict]:
        """找出同一 target 下**策略不同**的历史提案（阶段 0.3）。

        用途：当某个目标的某一类改法被证明无效时，这里能找出该目标下
        其它改法，用于「同一目标必须换招」的策略升级判断。

        Args:
            target: 目标标识（如 ``auto_evolve/engine/json_parser.py``）
            action: 动作类型（可选，用于更精确的匹配）
            threshold: 相似度阈值

        Returns:
            历史提案 dict 列表（不含入参本身的条目）
        """
        if not target:
            return []
        out: list[dict] = []
        for entry in self._index.values():
            proposal = entry.get("proposal", {}) or {}
            p_target = str(proposal.get("target", "") or "")
            if p_target != target:
                continue
            if action and str(proposal.get("action", "") or "") != action:
                continue
            out.append(proposal)
        return out

    def sample_variant(self, adopted_only: bool = True) -> Optional[dict]:
        """从历史条目中采样一个做变异父本。

        参数：
            adopted_only: 是否只从已采纳的条目中采样

        返回：
            一个历史条目 dict，供变异使用；无可用条目返回 None
        """
        candidates = list(self._index.values())
        if adopted_only:
            candidates = [c for c in candidates if c.get("adopted")]
        if not candidates:
            return None
        return random.choice(candidates)

    # ── HGM：谱系元生产力（CMP）+ Thompson 采样（2026-12-03） ──
    # 依据：Huxley-Gödel Machine (arXiv:2510.21614, ICLR 2026)。
    # 均匀随机/只看当前分是 greedy 选择，存在「元生产力-性能错配」(MPM)：
    # 高分节点可能产不出好后代，平庸节点可能孕育高产谱系。
    # CMP(a) = Σ_success(子树) / (Σ_success + Σ_failure)，其中成败按节点计：
    #   success = adopted 且未被回滚；failure = 未采纳，或采纳后被回滚。

    #: Thompson 采样退火周期（round 达到该值后 τ 随轮次线性增长）
    HGM_TAU_HORIZON: int = 400
    #: τ 上限（防后期 Beta 过尖长期锁死单一谱系）
    HGM_TAU_MAX: float = 6.0

    def _node_outcome(self, entry: dict) -> int:
        """单节点产出：1=成功，0=失败。

        2026-12-23 P1-5 口径：**只认机器验收证据**。
        旧口径只看 adopted 布尔（P0 前它由 LLM 自评决定，虚高），所以 CMP
        分子的优化目标变成了「讨 LLM 评审喜欢」。P0 起 adopted 已由机器门
        裁决，但保险起见这里再显式要求 validation_result.machine_should_adopt
        为 True 才计成功；P0 前的老条目没有该字段 → 回退旧口径（兼容）。
        """
        adopted = bool(entry.get("adopted"))
        rolled_back = entry.get("status", "active") == "rolled_back"
        if not (adopted and not rolled_back):
            return 0
        vr = entry.get("validation_result") or {}
        if isinstance(vr, dict) and "machine_should_adopt" in vr:
            return 1 if vr.get("machine_should_adopt") is True else 0
        return 1

    #: 机器验收证据门槛（P1-5）：CMP 分子的成功必须以它为准
    def is_machine_verified(self, entry: dict) -> bool:
        """条目是否通过机器验收（区别于 LLM 自评的账面 adopted）。"""
        return self._node_outcome(entry) == 1

    #: champion 合入门（P1-5 B）：master 只在候选不差于 champion 时才接受
    def champion_entry(self) -> Optional[dict]:
        """当前 champion = 已机器验收通过并已采纳落袋的条目里基准分最高者。

        判据（缺一不可）：
        - ``adopted`` 为真且未回滚（已落袋）；
        - ``validation_result.machine_should_adopt is True`` —— **必须显式带
          机器验收证据**，不回退旧口径（没有该字段的历史条目靠 LLM 自评的
          账面 adopted 不能当 champion）；
        - ``benchmark_score > 0`` —— 0 在本仓口径里是「本轮未评测」（见
          ``rsi_loop._benchmark_score_from_capture``），不参与竞争。

        Returns:
            champion 条目 dict；无合格条目返回 None（调用方据此直接放行，
            不制造「没 champion 就永远不落袋」的死锁）。
        """
        best: Optional[dict] = None
        best_key: tuple[float, str] = (-1.0, "")
        for e in self._index.values():
            try:
                score = float(e.get("benchmark_score", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            if score <= 0.0:
                continue
            if not e.get("adopted"):
                continue
            if str(e.get("status", "active") or "active") == "rolled_back":
                continue
            vr = e.get("validation_result") or {}
            if not (isinstance(vr, dict) and vr.get("machine_should_adopt") is True):
                continue
            key = (score, str(e.get("ts", "") or ""))
            if key > best_key:
                best, best_key = e, key
        return best

    def clade_counts(self, entry_id: str) -> tuple[int, int, int]:
        """聚合某节点谱系（含自身）的成败计数。

        Returns:
            (n_success, n_failure, clade_size)；entry 不存在返回 (0, 0, 0)。
        """
        root = self._index.get(entry_id)
        if root is None:
            return (0, 0, 0)
        n_s = 0
        n_f = 0
        size = 0
        seen: set[str] = set()
        stack = [entry_id]
        while stack:
            cur_id = stack.pop()
            if cur_id in seen:
                continue  # 防御环状 parent_id
            seen.add(cur_id)
            cur = self._index.get(cur_id)
            if cur is None:
                continue
            size += 1
            if self._node_outcome(cur):
                n_s += 1
            else:
                n_f += 1
            stack.extend(cur.get("children_ids", []))
        return (n_s, n_f, size)

    def clade_metaproductivity(self, entry_id: str) -> float:
        """某节点谱系的 CMP 估计（0~1）；无数据返回 0.5 中性先验。"""
        n_s, n_f, _ = self.clade_counts(entry_id)
        if n_s + n_f == 0:
            return 0.5
        return n_s / (n_s + n_f)

    def sample_variant_hgm(self, round_num: int = 0) -> Optional[dict]:
        """HGM 扩展策略：按 CMP 的 Thompson 采样选变异父本。

        与 sample_variant(adopted_only=True) 的区别：
        1. 候选池是全部未回滚节点（而非只看已采纳）——MPM 错配意味着
           未采纳节点也可能孕育高产谱系，CMP 会自动给它们应得的权重；
        2. 选择按谱系聚合而非单节点——平庸祖先若有高产后代仍被青睐，
           停滞谱系自然被降权；
        3. Thompson 采样 + τ 退火——前期充分探索，后期收敛到高 CMP 谱系。

        Args:
            round_num: 当前轮次号（驱动 τ 退火）

        Returns:
            选中的父本条目 dict；存档为空返回 None。
        """
        candidates = [
            e for e in self._index.values()
            if e.get("status", "active") != "rolled_back"
        ]
        if not candidates:
            return None
        tau = 1.0
        if round_num > 0:
            tau = min(
                max(round_num / max(self.HGM_TAU_HORIZON, 1), 1.0),
                self.HGM_TAU_MAX,
            )
        best: Optional[dict] = None
        best_score = -1.0
        for cand in candidates:
            n_s, n_f, _size = self.clade_counts(cand.get("entry_id", ""))
            score = random.betavariate(tau * (1 + n_s), tau * (1 + n_f))
            if score > best_score:
                best_score = score
                best = cand
        if best is not None:
            n_s, n_f, size = self.clade_counts(best.get("entry_id", ""))
            logger.info(
                "[HGM] 父本采样: entry=%s clade=(%d/%d 成功, %d 节点), "
                "tau=%.2f, score=%.3f",
                best.get("entry_id", ""), n_s, n_s + n_f, size, tau, best_score,
            )
        return best

    def lineage(self, entry_id: str) -> list[dict]:
        """追溯某条目的变异谱系（从根到当前）。"""
        chain: list[dict] = []
        seen: set[str] = set()
        current_id = entry_id
        current = self._index.get(current_id)
        while current and current_id not in seen:
            seen.add(current_id)
            chain.append(current)
            parent_id = current.get("parent_id", "")
            current_id = parent_id
            current = self._index.get(parent_id) if parent_id else None
        return list(reversed(chain))

    def compare_metrics(self, entry_id: str) -> dict[str, Any]:
        """对比某条目采纳前后的 metrics。"""
        entry = self._index.get(entry_id)
        if not entry:
            return {"error": "entry not found"}
        before = entry.get("metrics_before", {})
        after = entry.get("metrics_after", {})
        deltas: dict[str, float] = {}
        for key in set(list(before.keys()) + list(after.keys())):
            b = before.get(key, 0)
            a = after.get(key, 0)
            if isinstance(b, (int, float)) and isinstance(a, (int, float)):
                deltas[key] = round(a - b, 4)
        # 改进判断：negative_rate 下降为改进（delta < 0），
        # tool_failures 下降为改进（delta < 0），
        # skills_mined 增加为改进（delta > 0）
        improved = False
        for key, delta in deltas.items():
            if key in ("negative_rate", "tool_failures", "open_candidates"):
                if delta < 0:
                    improved = True
            elif delta > 0:
                improved = True
        return {
            "entry_id": entry_id,
            "before": before,
            "after": after,
            "deltas": deltas,
            "improved": improved,
        }

    def stats(self) -> dict[str, Any]:
        """存档统计快照。"""
        entries = list(self._index.values())
        adopted = [e for e in entries if e.get("adopted")]
        roots = [e for e in entries if not e.get("parent_id")]
        # 计算平均链长（取已采纳条目的谱系长度）
        chain_lengths = []
        for e in adopted[:50]:
            chain = self.lineage(e.get("entry_id", ""))
            chain_lengths.append(len(chain))
        avg_chain = sum(chain_lengths) / len(chain_lengths) if chain_lengths else 0
        # P1-5(C)：代价 + 谱系分支度（真消费者 = /api/rsi/archive 的 stats 与
        # rsi_loop.status()["archive"]）。n_children 不落新字段（可从
        # children_ids 派生，落字段会与 children_ids 漂移），此处派生聚合。
        costed = []
        for e in entries:
            try:
                c = float(e.get("cost_seconds", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            if c > 0:
                costed.append(c)
        child_counts = [len(e.get("children_ids") or []) for e in entries]
        return {
            "total_entries": len(entries),
            "adopted": len(adopted),
            "rejected": len(entries) - len(adopted),
            "adoption_rate": round(len(adopted) / len(entries), 4) if entries else 0.0,
            "roots": len(roots),
            "avg_chain_length": round(avg_chain, 2),
            "avg_cost_seconds": round(sum(costed) / len(costed), 3) if costed else 0.0,
            "total_cost_seconds": round(sum(costed), 1),
            "avg_children_per_entry": (
                round(sum(child_counts) / len(child_counts), 2) if child_counts else 0.0
            ),
        }

    def reset(self) -> None:
        """清空存档（仅供测试使用）。"""
        if os.path.exists(self._store.path):
            os.remove(self._store.path)
        self._index.clear()

    def recent(self, limit: int = 10) -> list[dict]:
        """返回最近的存档条目（按时间倒序）。"""
        entries = list(self._index.values())
        entries.sort(key=lambda e: e.get("ts", ""), reverse=True)
        return entries[:limit]

    # ── 回滚与状态管理（B3/B4） ──────────────────────────────────

    def rollback_entry(self, entry_id: str, rollback_author: str = "api") -> dict[str, Any]:
        """回滚指定条目：标记为 rolled_back，后续条目标记为 superseded。

        注意：此方法仅更新存档状态，不执行 git reset。
        调用方需自行执行 GitCheckpoint.rollback() 后再调用此方法。

        Args:
            entry_id: 要回滚的条目 ID
            rollback_author: 回滚操作来源（api / user / auto）

        Returns:
            操作结果 dict，含 rolled_back / superseded 条目列表
        """
        entry = self._index.get(entry_id)
        if not entry:
            return {"error": f"entry {entry_id} not found"}
        if entry.get("status") == "rolled_back":
            return {"error": f"entry {entry_id} already rolled back"}
        if not entry.get("adopted"):
            return {"error": f"entry {entry_id} was not adopted, cannot rollback"}

        rollback_round = entry.get("round", 0)
        rollback_ts = entry.get("ts", "")

        # 1. 标记目标条目为 rolled_back
        entry["status"] = "rolled_back"
        entry["superseded_by"] = f"rollback:{rollback_author}"
        self._persist_entry(entry_id)

        # 2. 标记所有后续条目（round 更大或 ts 更晚）为 superseded
        superseded_ids: list[str] = []
        for eid, other in self._index.items():
            if eid == entry_id:
                continue
            if other.get("status", "active") != "active":
                continue
            other_round = other.get("round", 0)
            other_ts = other.get("ts", "")
            # 同轮或更晚的已采纳条目标记为 superseded
            if other.get("adopted") and (other_round > rollback_round or
                                         (other_round == rollback_round and other_ts > rollback_ts)):
                other["status"] = "superseded"
                other["superseded_by"] = entry_id
                self._persist_entry(eid)
                superseded_ids.append(eid)

        logger.info(
            "Archive 回滚: entry=%s round=%d superseded=%d",
            entry_id, rollback_round, len(superseded_ids),
        )
        return {
            "rolled_back": entry_id,
            "round": rollback_round,
            "superseded": superseded_ids,
        }

    def _persist_entry(self, entry_id: str) -> None:
        """将内存中的条目变更持久化到 JSONL 存储。

        采用全量重写策略：读取全部条目，替换目标条目，重写文件。
        """
        if entry_id not in self._index:
            return
        try:
            all_data = self._store.all()
        except Exception as e:
            logging.debug('archive: _persist_entry read failed: %s', e)
            return
        target = self._index[entry_id]
        replaced = False
        for i, item in enumerate(all_data):
            if item.get("entry_id") == entry_id:
                all_data[i] = target
                replaced = True
                break
        if not replaced:
            all_data.append(target)
        try:
            self._store.overwrite(all_data)
        except Exception as e:
            logging.debug('archive: _persist_entry write failed: %s', e)

    def get_entry_diff(self, entry_id: str) -> dict[str, Any]:
        """获取条目的 diff 补丁（B4 预览）。

        优先返回条目内嵌的 diff_patch 字段；
        若无，返回 checkpoint_id 供调用方通过 GitCheckpoint.get_diff() 获取。

        Returns:
            {"entry_id", "diff_patch", "checkpoint_id", "status"}
        """
        entry = self._index.get(entry_id)
        if not entry:
            return {"error": f"entry {entry_id} not found"}
        return {
            "entry_id": entry_id,
            "diff_patch": entry.get("diff_patch", ""),
            "checkpoint_id": entry.get("checkpoint_id", ""),
            "status": entry.get("status", "active"),
            "adopted": entry.get("adopted", False),
            "round": entry.get("round", 0),
            "proposal": entry.get("proposal", {}),
        }

    # ── 经验资产化方法（EvoMap 对齐） ──

    def experiences(self, adopted_only: bool = True) -> list[dict]:
        """返回所有含经验资产的条目。

        参数：
            adopted_only: 是否只返回已采纳的经验（默认 True）
        返回：
            含 experience 字段的条目列表
        """
        entries = list(self._index.values())
        if adopted_only:
            entries = [e for e in entries if e.get("adopted")]
        return [e for e in entries if e.get("experience")]

    def query_applicable(
        self,
        context: str,
        top_k: int = 5,
        min_relevance: float = 0.3,
    ) -> list[dict]:
        """按上下文关键词匹配查询适用的经验资产。

        基于 applicable_when 和 pattern 的关键词与 context 的重叠率排序，
        返回最相关的 top_k 条经验。Token 边际收益递减时，可跳过
        observe→reflect→propose 直接复用经验。

        参数：
            context: 当前上下文描述（如弱点类型、目标描述）
            top_k: 返回最多条数
            min_relevance: 最低相关度阈值
        返回：
            [{entry, relevance, experience}, ...] 按 relevance 降序
        """
        ctx_words = set(context.lower().split())
        if not ctx_words:
            return []

        results: list[dict] = []
        for entry in self._index.values():
            exp = entry.get("experience")
            if not exp:
                continue
            # 计算相关度：applicable_when + pattern 与 context 的词重叠
            applicable = exp.get("applicable_when", "")
            pattern = exp.get("pattern", "")
            exp_words = set((applicable + " " + pattern).lower().split())
            if not exp_words:
                continue
            overlap = len(ctx_words & exp_words) / max(len(ctx_words | exp_words), 1)
            if overlap >= min_relevance:
                results.append({
                    "entry_id": entry.get("entry_id", ""),
                    "entry": entry,
                    "relevance": round(overlap, 4),
                    "experience": exp,
                })

        results.sort(key=lambda r: r["relevance"], reverse=True)
        return results[:top_k]

    def inherit_experience(
        self,
        source_entry_id: str,
        target_entry_id: str,
    ) -> bool:
        """将 source 条目的经验标记为被 target 继承。

        同时更新 source 的 experience.inherited_by 和
        target 的 experience.inherited_from。

        参数：
            source_entry_id: 经验来源条目 ID
            target_entry_id: 继承目标条目 ID
        返回：
            是否成功（双方条目都存在且 source 有经验）
        """
        source = self._index.get(source_entry_id)
        target = self._index.get(target_entry_id)
        if not source or not target:
            logger.warning("inherit_experience: 条目不存在 source=%s target=%s",
                           source_entry_id, target_entry_id)
            return False

        source_exp = source.get("experience")
        if not source_exp:
            logger.warning("inherit_experience: source 无经验资产 %s", source_entry_id)
            return False

        # 更新 source 的 inherited_by
        inherited_by = source_exp.setdefault("inherited_by", [])
        if target_entry_id not in inherited_by:
            inherited_by.append(target_entry_id)

        # 更新 target 的 inherited_from
        target_exp = target.get("experience")
        if target_exp:
            inherited_from = target_exp.setdefault("inherited_from", [])
            if source_entry_id not in inherited_from:
                inherited_from.append(source_entry_id)

        logger.info("经验继承: %s → %s", source_entry_id, target_entry_id)
        return True

    @staticmethod
    def build_experience(
        pattern: str,
        applicable_when: str,
        evidence: str,
        cost_tokens: int = 0,
        failure_boundary: str = "",
        inherited_from: Optional[list[str]] = None,
    ) -> dict:
        """构建结构化经验资产 dict。

        参数：
            pattern: 提炼的模式/洞察
            applicable_when: 适用条件描述
            evidence: 实验依据
            cost_tokens: Token 消耗
            failure_boundary: 失效边界
            inherited_from: 继承自哪些 entry_id
        返回：
            experience dict，可直接赋值给 ArchiveEntry.experience
        """
        return {
            "pattern": pattern,
            "applicable_when": applicable_when,
            "evidence": evidence,
            "cost_tokens": cost_tokens,
            "failure_boundary": failure_boundary,
            "inherited_by": [],
            "inherited_from": inherited_from or [],
        }

    @staticmethod
    def build_attribution(
        hypothesis: str,
        method: str,
        code_changed: Optional[list[str]] = None,
        params_changed: Optional[dict] = None,
        failure_point: str = "",
    ) -> dict:
        """构建失败归因链 dict。

        参数：
            hypothesis: 被验证的假设
            method: 采用的方法
            code_changed: 变更的代码/文件列表
            params_changed: 变更的参数 {key: {before, after}}
            failure_point: 失败环节 (hypothesis/method/code/params)，
                           空字符串表示成功无失败
        返回：
            attribution dict，可直接赋值给 ArchiveEntry.attribution
        """
        return {
            "hypothesis": hypothesis,
            "method": method,
            "code_changed": code_changed or [],
            "params_changed": params_changed or {},
            "failure_point": failure_point,
        }

    def experience_network_stats(self) -> dict[str, Any]:
        """经验继承网络统计。

        返回：
            {
                total_experiences: 经验总数,
                total_inheritance_links: 继承关系总数,
                avg_inherited_by: 平均被继承次数,
                avg_inherited_from: 平均继承来源数,
                most_reused: [{entry_id, reused_count}],  被复用最多的前5条
            }
        """
        exps = [e for e in self._index.values() if e.get("experience")]
        total = len(exps)
        if total == 0:
            return {
                "total_experiences": 0,
                "total_inheritance_links": 0,
                "avg_inherited_by": 0.0,
                "avg_inherited_from": 0.0,
                "most_reused": [],
            }

        total_links = 0
        reused_list: list[dict] = []
        for e in exps:
            exp = e["experience"]
            by_count = len(exp.get("inherited_by", []))
            from_count = len(exp.get("inherited_from", []))
            total_links += by_count
            reused_list.append({
                "entry_id": e.get("entry_id", ""),
                "reused_count": by_count,
                "inherited_from_count": from_count,
            })

        reused_list.sort(key=lambda r: r["reused_count"], reverse=True)
        return {
            "total_experiences": total,
            "total_inheritance_links": total_links,
            "avg_inherited_by": round(total_links / total, 2),
            "avg_inherited_from": round(
                sum(len(e["experience"].get("inherited_from", [])) for e in exps) / total, 2
            ),
            "most_reused": reused_list[:5],
        }

    # ── Genome 快照（参照 ruoxianzhi 的 gen_*_brain.py） ─────────────

    def save_genome(
        self,
        entry_id: str,
        source_code: str,
        file_path: str,
        generation: Optional[int] = None,
        metadata: Optional[dict] = None,
    ) -> dict[str, Any]:
        """保存一次采纳的完整源码快照到 genomes/ 目录。

        参照 ruoxianzhi 的 archive/genomes/gen_000_brain.py 模式：
        每次采纳保存完整源码快照，文件名格式 gen_{NNN}_{sanitized_filename}.py，
        便于后续回溯、侧支采样和去退化检测。

        Args:
            entry_id: 关联的存档条目 ID
            source_code: 完整源码文本
            file_path: 被修改的文件路径（用于生成快照文件名）
            generation: 世代编号（None 则自动递增）
            metadata: 附加元数据（如 benchmark_score, mutation_desc 等）

        Returns:
            {"genome_path": str, "generation": int, "entry_id": str} 或 {"error": str}
        """
        try:
            # 确定 genomes 目录
            genomes_dir = os.path.join(
                os.path.dirname(self._store.path), "genomes"
            )
            os.makedirs(genomes_dir, exist_ok=True)

            # 自动递增世代编号
            if generation is None:
                generation = self._next_generation()

            # 生成安全文件名：gen_{NNN}_{sanitized_filename}.py
            safe_name = os.path.basename(file_path).replace(".py", "").replace(".", "_")
            genome_filename = f"gen_{generation:03d}_{safe_name}.py"
            genome_path = os.path.join(genomes_dir, genome_filename)

            # 注入元信息头（参照 ruoxianzhi 的 _inject_meta）
            meta_header = self._build_genome_header(
                entry_id=entry_id,
                generation=generation,
                file_path=file_path,
                metadata=metadata or {},
            )
            full_content = meta_header + "\n" + source_code

            # 原子写入
            with open(genome_path, "w", encoding="utf-8") as f:
                f.write(full_content)

            # 更新 entry 的 metadata 记录 genome 关联
            entry = self._index.get(entry_id)
            if entry:
                if entry.get("metadata") is None:
                    entry["metadata"] = {}
                entry["metadata"]["genome_path"] = genome_path
                entry["metadata"]["generation"] = generation
                self._persist_entry(entry_id)

            logger.info(
                "Genome 快照已保存: gen=%d path=%s entry=%s",
                generation, genome_filename, entry_id,
            )
            return {
                "genome_path": genome_path,
                "generation": generation,
                "entry_id": entry_id,
            }
        except Exception as e:
            logger.warning("Genome 快照保存失败（不影响进化）: %s", e)
            return {"error": str(e)}

    def load_genome(self, generation: int) -> Optional[str]:
        """加载指定世代的 genome 源码。

        Args:
            generation: 世代编号

        Returns:
            源码文本（不含元信息头），或 None（世代不存在）
        """
        genomes_dir = os.path.join(
            os.path.dirname(self._store.path), "genomes"
        )
        if not os.path.isdir(genomes_dir):
            return None

        # 查找匹配 gen_{NNN}_*.py 的文件
        import glob
        pattern = os.path.join(genomes_dir, f"gen_{generation:03d}_*.py")
        matches = glob.glob(pattern)
        if not matches:
            return None

        # 读取最新匹配（同世代可能有多个文件）
        latest = max(matches, key=os.path.getmtime)
        try:
            with open(latest, "r", encoding="utf-8") as f:
                content = f.read()
            # 去除元信息头（# === GENOME META ... === 之间的内容）
            lines = content.splitlines(keepends=True)
            code_start = 0
            in_header = False
            for i, line in enumerate(lines):
                if "# === GENOME META START ===" in line:
                    in_header = True
                if in_header and "# === GENOME META END ===" in line:
                    code_start = i + 1
                    in_header = False
                    break
                if not in_header and not line.startswith("#"):
                    code_start = i
                    break
            return "".join(lines[code_start:])
        except Exception as e:
            logger.warning("Genome 加载失败: gen=%d error=%s", generation, e)
            return None

    def latest_generation(self) -> int:
        """返回当前最新世代编号（无 genome 则返回 0）。"""
        genomes_dir = os.path.join(
            os.path.dirname(self._store.path), "genomes"
        )
        if not os.path.isdir(genomes_dir):
            return 0

        import glob
        matches = glob.glob(os.path.join(genomes_dir, "gen_*_*.py"))
        if not matches:
            return 0

        max_gen = 0
        for m in matches:
            name = os.path.basename(m)
            # gen_{NNN}_{name}.py → 提取 NNN
            parts = name.split("_", 2)
            if len(parts) >= 2:
                try:
                    gen = int(parts[1])
                    max_gen = max(max_gen, gen)
                except ValueError:
                    continue
        return max_gen

    def genome_lineage(self, entry_id: str) -> list[dict[str, Any]]:
        """返回某条目的 genome 谱系（从根到当前的所有世代快照信息）。

        Returns:
            [{"generation": int, "genome_path": str, "entry_id": str}, ...]
        """
        chain = self.lineage(entry_id)
        result: list[dict[str, Any]] = []
        for entry in chain:
            meta = entry.get("metadata") or {}
            gen = meta.get("generation")
            path = meta.get("genome_path", "")
            if gen is not None:
                result.append({
                    "generation": gen,
                    "genome_path": path,
                    "entry_id": entry.get("entry_id", ""),
                })
        return result

    def _next_generation(self) -> int:
        """计算下一个世代编号。"""
        return self.latest_generation() + 1

    @staticmethod
    def _build_genome_header(
        entry_id: str,
        generation: int,
        file_path: str,
        metadata: dict,
    ) -> str:
        """构建 genome 快照的元信息头（参照 ruoxianzhi 的 _inject_meta）。

        注入 GENERATION / CODENAME / SELF_NOTE / MUTATION_DESC 等元信息，
        便于后续回溯和去退化检测。
        """
        lines = [
            "# === GENOME META START ===",
            f"# GENERATION: {generation}",
            f"# CODENAME: gen_{generation:03d}_{os.path.basename(file_path)}",
            f"# ENTRY_ID: {entry_id}",
            f"# SOURCE_FILE: {file_path}",
            f"# TIMESTAMP: {utc_now_iso()}",
        ]
        # 附加元数据
        if metadata:
            for key, val in metadata.items():
                lines.append(f"# META_{key.upper()}: {val}")
        lines.append("# === GENOME META END ===")
        return "\n".join(lines)

    # ── 侧支探索（参照 ruoxianzhi 的 side_prob） ─────────────────────

    def sample_side_branch(
        self,
        side_prob: float = 0.3,
        adopted_only: bool = True,
    ) -> Optional[dict]:
        """以 side_prob 概率从历史条目中采样旧 genome 作为变异父本。

        参照 ruoxianzhi 的侧支探索机制：以 30% 概率不使用最新版本，
        而是从 archive 中采样一个旧的成功条目作为变异起点，
        避免进化陷入局部最优。

        Args:
            side_prob: 侧支探索概率（默认 0.3 = 30%）
            adopted_only: 是否只从已采纳的条目中采样

        Returns:
            历史条目 dict（供变异使用），或 None（不触发侧支探索）
        """
        if random.random() > side_prob:
            # 70% 概率不触发侧支探索，返回 None 让调用方使用最新版本
            return None

        # 从 archive 中采样一个历史条目
        variant = self.sample_variant(adopted_only=adopted_only)
        if variant is None:
            logger.debug("侧支探索: 无可用历史条目")
            return None

        # 如果有 genome 快照，加载源码
        meta = variant.get("metadata") or {}
        gen = meta.get("generation")
        if gen is not None:
            genome_code = self.load_genome(gen)
            if genome_code:
                variant["_genome_source"] = genome_code
                logger.info(
                    "侧支探索: 采样世代 %d (entry=%s) 作为变异父本",
                    gen, variant.get("entry_id", ""),
                )
                return variant

        logger.info(
            "侧支探索: 采样条目 %s（无 genome 快照，使用 proposal）",
            variant.get("entry_id", ""),
        )
        return variant

    def detect_regression(
        self,
        new_code: str,
        file_path: str,
        similarity_threshold: float = 0.85,
    ) -> dict[str, Any]:
        """检测新代码是否与最新 genome 高度相似（去退化检测）。

        参照 ruoxianzhi 的去退化机制：如果 LLM 提议的修改与当前代码
        几乎完全相同（相似度 > threshold），则判定为退化修改，
        建议拒绝或降低优先级。

        Args:
            new_code: 新提议的代码
            file_path: 目标文件路径
            similarity_threshold: 相似度阈值（默认 0.85）

        Returns:
            {"is_regression": bool, "similarity": float, "latest_genome_gen": int|None}
        """
        result: dict[str, Any] = {
            "is_regression": False,
            "similarity": 0.0,
            "latest_genome_gen": None,
        }

        try:
            gen = self.latest_generation()
            if gen == 0:
                return result  # 无历史 genome，无法比较

            result["latest_genome_gen"] = gen
            current_code = self.load_genome(gen)
            if current_code is None:
                return result

            # 简单行级相似度计算
            similarity = self._code_similarity(current_code, new_code)
            result["similarity"] = round(similarity, 4)
            result["is_regression"] = similarity > similarity_threshold

            if result["is_regression"]:
                logger.warning(
                    "去退化检测: 新代码与 gen_%d 相似度=%.2f%%（超过阈值 %.0f%%），"
                    "可能为退化修改",
                    gen, similarity * 100, similarity_threshold * 100,
                )
        except Exception as e:
            logger.warning("去退化检测异常（不影响进化）: %s", e)

        return result

    @staticmethod
    def _code_similarity(code_a: str, code_b: str) -> float:
        """计算两段代码的行级 Jaccard 相似度。

        去除空白行和注释后，按行集合计算 Jaccard 系数。
        """
        def _normalize_lines(code: str) -> set[str]:
            lines = set()
            for line in code.splitlines():
                stripped = line.strip()
                # 跳过空行和纯注释行
                if not stripped or stripped.startswith("#"):
                    continue
                lines.add(stripped)
            return lines

        set_a = _normalize_lines(code_a)
        set_b = _normalize_lines(code_b)

        if not set_a and not set_b:
            return 1.0
        if not set_a or not set_b:
            return 0.0

        intersection = len(set_a & set_b)
        union = len(set_a | set_b)
        return intersection / union if union > 0 else 0.0


# ════════════════════════════════════════════════════════════════
# SPEC-S0-M1 / SPEC-S4-M2：存档单一真源 + 健康度 + 开放式存档树
# ════════════════════════════════════════════════════════════════

#: 进化存档的唯一权威路径（single source of truth）。
#: 所有模块读采纳/轮次账一律走这里，避免文档路径/报告/真档三套账分裂。
CANONICAL_ARCHIVE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "evolution_archive.jsonl"
)


def load_entries(path: Any) -> list[dict[str, Any]]:
    """读取 jsonl 存档，坏行跳过（no_raise）。"""
    out: list[dict[str, Any]] = []
    try:
        with open(str(path), "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
    except Exception:  # noqa: BLE001 — no_raise
        pass
    return out


@dataclass
class ArchiveHealth:
    """存档新鲜度快照。"""

    stale: bool
    entry_count: int
    last_mtime: float = 0.0


def archive_health(
    path: Any, now: float, max_stale_sec: float = 1800.0
) -> ArchiveHealth:
    """按文件最后修改时间判断存档是否停滞（飞轮停转信号）。"""
    entries = load_entries(path)
    try:
        mtime = os.path.getmtime(str(path))
    except Exception:  # noqa: BLE001
        return ArchiveHealth(stale=True, entry_count=len(entries), last_mtime=0.0)
    stale = (float(now) - mtime) > max_stale_sec
    return ArchiveHealth(stale=stale, entry_count=len(entries), last_mtime=mtime)


class EvolutionArchiveTree:
    """开放式存档树（SPEC-S4-M2）。

    保留失败分支而非丢弃，支持从死亡节点复活（revive）与 novelty 观测，
    让进化能跳出局部最优。纯内存、no_raise。
    """

    def __init__(self) -> None:
        self._nodes: dict[str, dict[str, Any]] = {}
        self._counter = 0

    def add(self, parent_id: Any, candidate: dict[str, Any]) -> str:
        """加入一个节点，返回其 id。candidate 自带 id 时沿用。"""
        node = dict(candidate or {})
        self._counter += 1
        nid = str(node.get("id") or f"n{self._counter}")
        node["id"] = nid
        node["parent_id"] = parent_id
        node.setdefault("revived", False)
        self._nodes[nid] = node
        return nid

    def get(self, node_id: str) -> Any:
        return self._nodes.get(str(node_id))

    def revive(self, dead_id: str) -> Any:
        """复活一个失败/死亡节点；不存在则返回 None。"""
        node = self._nodes.get(str(dead_id))
        if node is None:
            return None
        node["revived"] = True
        return node

    def novelty(self, candidate: dict[str, Any]) -> float:
        """新颖度 = 1 - 与存档中已有候选的最大签名相似度，落在 [0,1]。"""
        sig = (candidate or {}).get("signature")
        if not sig:
            return 1.0
        best = 0.0
        for node in self._nodes.values():
            other = node.get("signature")
            if not other:
                continue
            sa, sb = set(map(str, sig)), set(map(str, other))
            union = sa | sb
            sim = len(sa & sb) / len(union) if union else 0.0
            best = max(best, sim)
        return round(1.0 - best, 4)

    def all_nodes(self) -> list[dict[str, Any]]:
        return list(self._nodes.values())
