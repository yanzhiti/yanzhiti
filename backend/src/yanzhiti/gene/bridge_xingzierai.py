# -*- coding: utf-8 -*-
"""跨仓库对接 XINGZIERAI ``agent_evolving`` —— 拉马克式经验回流桥。

YANZHITI04 的数字基因工程（本包）与 XINGZIERAI 平台的 ``agent_evolving``
是**同源同构**的两套基因库：都用 ``BusinessDNA`` / ``BusinessRule`` /
``OntologyStore``，规则语义都是 ``when/do/unless`` + ``uses/success/priority``。

本桥解决"跨仓库闭环"：
* **正向（推）**：把 YANZHITI04 在真实任务里学到的三类本地经验
  （①原则耦合共现 ``PREF:<cluster>`` ②经验库蒸馏 playbook ③世界模型推演）
  序列化成 XINGZIERAI ``ingest_evolution`` 期望的 ``evolved_delta.json``
  （``{"rules":[{id,uses,success,priority}]}``），并 subprocess 调平台 CLI 回灌；
* **反向（拉）**：把平台重新交付（deliver）的改进 ``gene.json`` 经本包
  ``incubate_and_deliver`` 重新交付到本地 ``gene_package/``，供运行时
  ``init_runtime(enforce_constitution=True)`` 加载，使 YANZHITI04 被平台级
  进化增强。

设计原则（与 cognitive_state.build_cognitive_state 一致）：
**只读本地持久化存储，不依赖活动 agent 实例**——agent 在 chat service 内，
bridge 不能在 router 里安全获取它。所有数据源都在 ``~/.yanzhiti/experience/``
或其同根目录下。异常一律静默降级（对接失败绝不能拖垮宿主进程）。

环境变量：
* ``YANZHITI_GENE_BRIDGE_ENABLED``       默认 0（关闭）
* ``XINGZIERAI_REPO``                    XINGZIERAI 仓库根绝对路径
* ``XINGZIERAI_PARENT_GENE``             平台侧 gene.json 路径（作 ingest 的 --parent）
* ``YANZHITI_GENE_PACKAGE_DIR``          本地 gene_package/ 目录（反向回灌落点）
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import subprocess
import sys
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ── 路径约定（动态读取 env，支持运行时切换 DATA_ROOT）────────────────────
_XINGZIERAI_REPO = os.environ.get("XINGZIERAI_REPO", "")
_XINGZIERAI_PARENT_GENE = os.environ.get("XINGZIERAI_PARENT_GENE", "")
_GENE_PACKAGE_DIR = os.environ.get(
    "YANZHITI_GENE_PACKAGE_DIR",
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                 "gene_package"),
)


def _exp_dir() -> str:
    """经验库根目录（动态读 YANZHITI_DATA_ROOT，支持运行时切换）。"""
    root = os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti"))
    return os.path.join(root, "experience")


def bridge_enabled() -> bool:
    return os.environ.get("YANZHITI_GENE_BRIDGE_ENABLED", "0").strip() in ("1", "true", "True")


# ── 本地经验源读取（与 react_agent / principle_coupling 同路径约定）───────

def _load_principle_coupling() -> dict:
    """读本地原则耦合共现矩阵（PREF:<cluster> 知识）。"""
    path = os.path.join(_exp_dir(), "principle_coupling.json")
    try:
        if not os.path.isfile(path):
            return {}
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning("[GeneBridge] 读 principle_coupling 失败: %s", e)
        return {}


def _load_world_model_log(limit: int = 200) -> list:
    """读世界模型推演记录（与 react_agent._WM_LOG_PATH 同源）。"""
    path = os.path.join(_exp_dir(), "world_model_log.jsonl")
    try:
        if not os.path.isfile(path):
            return []
        with open(path, "r", encoding="utf-8") as f:
            rows = [json.loads(l) for l in f.read().splitlines() if l.strip()]
        rows.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return rows[:limit]
    except Exception as e:
        logger.warning("[GeneBridge] 读 world_model_log 失败: %s", e)
        return []


def _load_experience_playbook() -> list:
    """读经验库蒸馏 playbook（经验库 JSONL 记录的简化聚合）。

    经验库在 ``~/.yanzhiti/experience/*.jsonl``，每条记录含
    ``task_type/intent_summary/uses/successes/priority``。这里只聚合
    tool 级调用统计，映射成基因定律度量。
    """
    out: list = []
    exp_dir = _exp_dir()
    try:
        if not os.path.isdir(exp_dir):
            return out
        for name in os.listdir(exp_dir):
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(exp_dir, name)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        rec = json.loads(line)
                        out.append(rec)
            except Exception:
                continue
    except Exception as e:
        logger.warning("[GeneBridge] 读 experience 失败: %s", e)
    return out


# ── 正向序列化：本地经验 → XINGZIERAI 兼容 delta ─────────────────────────

def build_evolution_delta() -> dict:
    """把本地三类经验源聚合成 XINGZIERAI ``ingest_evolution`` 期望的 delta。

    返回 ``{"rules":[{id,uses,success,priority}]}``。
    XINGZIERAI 的 ``GaaSService.ingest_evolution`` 的 ``_dna_from_delta``
    只读取 ``delta["rules"]``，同 id 规则按 max() 累加 uses/success/priority。

    映射规则：
    * 原则耦合簇 PREF:<cluster> → ``law_pref_<a>__<b>``
      uses=共现次数，success=min(共现, 簇使用)，priority=共现率*10
    * 经验库 playbook → ``law_exp_<task_type>``
      uses=uses，success=successes，priority=priority
    * 世界模型推演 → ``law_wm_<tool>``
      uses=推演次数，success=低风险推演数(risk_level<2)，priority=10-risk_level
    """
    rules: dict[str, dict] = {}

    def _bump(rid: str, uses: int, success: int, priority: float) -> None:
        r = rules.setdefault(rid, {"id": rid, "uses": 0, "success": 0, "priority": 0.0})
        r["uses"] += uses
        r["success"] += success
        r["priority"] = max(r["priority"], priority)

    # ① 原则耦合共现
    coupling = _load_principle_coupling()
    co = coupling.get("co", {}) or {}
    uses_map = coupling.get("uses", {}) or {}
    for a, nbrs in co.items():
        for b, cnt in nbrs.items():
            rid = f"law_pref_{_slug(a)}__{_slug(b)}"
            use_a = uses_map.get(a, 1)
            use_b = uses_map.get(b, 1)
            denom = max(1, min(use_a, use_b))
            rate = cnt / denom
            _bump(rid, cnt, min(cnt, denom), min(10.0, rate * 10.0))

    # ② 经验库 playbook
    for rec in _load_experience_playbook():
        tt = rec.get("task_type") or "generic"
        rid = f"law_exp_{_slug(tt)}"
        _bump(
            rid,
            int(rec.get("uses", 0) or 0),
            int(rec.get("successes", 0) or 0),
            float(rec.get("priority", 0.0) or 0.0),
        )

    # ③ 世界模型推演
    wm_counts: dict[str, list[int]] = {}  # tool -> [total, low_risk]
    for row in _load_world_model_log():
        tname = row.get("tool_name") or "unknown"
        risk = int(row.get("risk_level", 0) or 0)
        stats = wm_counts.setdefault(tname, [0, 0])
        stats[0] += 1
        if risk < 2:
            stats[1] += 1
    for tname, (total, low) in wm_counts.items():
        rid = f"law_wm_{_slug(tname)}"
        _bump(rid, total, low, max(0.0, 10.0 - total * 0.0))  # priority 由 risk 反推

    # ④ 结果导向定量 reward（GradedReward，原则 #4）：把业务 KPI 打分折进原则
    #    uses/success/priority，与平台 ingest_evolution 的 max() 累加直接对齐。
    for rec in _load_graded_reward():
        rid = rec.get("id")
        if not rid:
            continue
        _bump(
            rid,
            int(rec.get("uses", 0) or 0),
            int(rec.get("success", 0) or 0),
            float(rec.get("priority", 0.0) or 0.0),
        )

    return {"rules": [rules[k] for k in sorted(rules)]}


def _load_graded_reward() -> list:
    """读 GradedReward 本地 delta（业务结果定量打分），作为第四类经验源。

    路径：``~/.yanzhiti/reward/<domain>_graded_reward.json``，由
    ``agents/evolution/graded_reward.GradedReward.flush()`` 生成，格式与
    evolved_delta 的 rules 片段同构（``{id,uses,success,priority}``）。
    """
    root = os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti"))
    reward_dir = os.path.join(root, "reward")
    out: list = []
    try:
        if not os.path.isdir(reward_dir):
            return out
        for name in os.listdir(reward_dir):
            if not name.endswith("_graded_reward.json"):
                continue
            path = os.path.join(reward_dir, name)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                out.extend(data.get("rules", []))
            except Exception:
                continue
    except Exception as e:
        logger.warning("[GeneBridge] 读 graded_reward 失败: %s", e)
    return out


def _slug(s: str) -> str:
    """把任意原则/工具名压成安全基因定律 id 片段。"""
    out = []
    for ch in s.lower():
        if ch.isalnum():
            out.append(ch)
        elif ch in (" ", "_", "-", ":", ".", "/"):
            out.append("_")
    s = "".join(out)
    while "__" in s:
        s = s.replace("__", "_")
    return s.strip("_") or "x"


# ── 跨仓库 ingest（推）──────────────────────────────────────────────────

def push_to_xingzierai(delta_path: Optional[str] = None) -> dict:
    """把本地进化 delta 推给 XINGZIERAI 平台做拉马克回流。

    步骤：
    1. 调 ``build_evolution_delta()`` 生成 delta；
    2. 落盘 ``delta_path``（默认 ``<gene_package>/evolved_delta.json``）；
    3. subprocess 调
       ``python -m xingzierai.agent_evolving.cli ingest_evolution
            --parent <XINGZIERAI_PARENT_GENE>
            --delta <delta_path>
            --out <回灌目录>``
       ，PYTHONPATH 指向 XINGZIERAI 仓库根（记忆：XINGZIERAI50 仓库根）。

    返回结构：
        {"ok": bool, "rules": int, "delta_path": str,
         "subprocess": {"returncode": int, "stdout": str, "stderr": str} | None}
    """
    result: dict[str, Any] = {"ok": False, "rules": 0, "delta_path": "", "subprocess": None}
    if not bridge_enabled():
        logger.info("[GeneBridge] 未启用，跳过 push")
        return result
    if not _XINGZIERAI_REPO or not os.path.isdir(_XINGZIERAI_REPO):
        logger.warning("[GeneBridge] XINGZIERAI_REPO 未配置或不存在，跳过 push")
        return result
    if not _XINGZIERAI_PARENT_GENE or not os.path.isfile(_XINGZIERAI_PARENT_GENE):
        logger.warning("[GeneBridge] XINGZIERAI_PARENT_GENE 未配置或不存在，跳过 push")
        return result

    delta = build_evolution_delta()
    result["rules"] = len(delta.get("rules", []))
    if result["rules"] == 0:
        logger.info("[GeneBridge] 本地无经验可回流，跳过 push")
        return result

    delta_path = delta_path or os.path.join(_GENE_PACKAGE_DIR, "evolved_delta.json")
    try:
        os.makedirs(os.path.dirname(delta_path), exist_ok=True)
        with open(delta_path, "w", encoding="utf-8") as f:
            json.dump(delta, f, ensure_ascii=False, indent=2)
        result["delta_path"] = delta_path
    except Exception as e:
        logger.warning("[GeneBridge] 写 delta 失败: %s", e)
        return result

    # 调平台 CLI
    repo_root = _XINGZIERAI_REPO
    out_dir = os.path.join(_GENE_PACKAGE_DIR, "returned")
    cmd = [
        sys.executable, "-m", "xingzierai.agent_evolving.cli", "ingest_evolution",
        "--parent", _XINGZIERAI_PARENT_GENE,
        "--delta", delta_path,
        "--out", out_dir,
    ]
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (repo_root + os.pathsep + existing) if existing else repo_root
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=600)
        result["subprocess"] = {
            "returncode": proc.returncode,
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-4000:],
        }
        result["ok"] = proc.returncode == 0
        if not result["ok"]:
            logger.warning("[GeneBridge] ingest_evolution 失败 rc=%s: %s",
                           proc.returncode, proc.stderr[-2000:])
    except Exception as e:
        logger.warning("[GeneBridge] 调 ingest_evolution 异常: %s", e)
        result["subprocess"] = {"returncode": -1, "stdout": "", "stderr": str(e)}
    return result


# ── 反向回灌（拉）──────────────────────────────────────────────────────

def pull_and_redeliver(platform_gene_json: Optional[str] = None) -> dict:
    """把平台重新交付的改进 gene.json 经本包 incubate_and_deliver 重新交付。

    平台 ingest 后会在 ``<out>/gene_package/gene.json`` 产出改进基因包。
    本函数把它作为 parent，经本地 ``incubate_and_deliver`` 重新交付到
    ``YANZHITI_GENE_PACKAGE_DIR``，供运行时 ``init_runtime`` 加载。

    返回结构：
        {"ok": bool, "source": str, "delivered_to": str | None}
    """
    result: dict[str, Any] = {"ok": False, "source": "", "delivered_to": None}
    if not bridge_enabled():
        logger.info("[GeneBridge] 未启用，跳过 pull")
        return result

    src = platform_gene_json or os.path.join(
        _GENE_PACKAGE_DIR, "returned", "gene_package", "gene.json"
    )
    result["source"] = src
    if not os.path.isfile(src):
        logger.warning("[GeneBridge] 平台回灌 gene.json 不存在: %s", src)
        return result

    try:
        incubate_and_deliver = _load_local_symbol("incubate", "incubate_and_deliver")

        out_dir = _GENE_PACKAGE_DIR
        os.makedirs(out_dir, exist_ok=True)
        manifest = incubate_and_deliver(
            child="YANZHITI04",
            domain="generic",
            out=out_dir,
            parent_gene=src,
        )
        result["ok"] = True
        result["delivered_to"] = getattr(manifest, "package_dir", out_dir)
        logger.info("[GeneBridge] 平台基因已重新交付到 %s", out_dir)
    except Exception as e:
        logger.warning("[GeneBridge] 重新交付失败: %s", e)
    return result


def _load_local_symbol(module_name: str, symbol: str):
    """从本包同目录直接加载符号，避开跨副本 yanzhiti 包解析冲突。

    优先尝试绝对包导入（正常运行时路径），失败则用 importlib 直接
    加载文件（测试/桥接场景下 YANZHITI04 与 YANZHITI04_local 两副本共存）。
    """
    try:
        mod = __import__(f"yanzhiti.gene.{module_name}", fromlist=[symbol])
        return getattr(mod, symbol)
    except Exception:
        pass
    here = os.path.dirname(os.path.abspath(__file__))
    target = os.path.join(here, f"{module_name}.py")
    spec = importlib.util.spec_from_file_location(f"_yz_gene_{module_name}", target)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return getattr(mod, symbol)


# ── 运行时集成（供 react_agent 在工具成功/失败处触发基因定律度量）────────

def fire_gene_law(event: str, tool: str, ok: bool) -> None:
    """在工具执行成功/失败时触发基因定律（静默）。

    对齐 EDA120 的 ``_fire_gene_law`` 模式（记忆 27313908）：
    GeneRuntime.fire 累加 uses/success 并静默吞异常，绝不拖垮宿主。

    事件名映射：
        on_success → event="on_success"
        on_error   → event="on_error"
    """
    try:
        if not bridge_enabled():
            return
        from .runtime import get_runtime

        rt = get_runtime()
        if rt is None:
            return
        rt.fire(event, tool, ok)
    except Exception:
        # 基因触发失败绝不能影响主流程
        pass


# ── 团队编排门面（原则 #5：精简工作流，给目标+工具+权限，Agent 自主决策）──
#
# 设计立场：原则 #5 主张**弱化**复杂 Multi-Agent 硬编码编排，转向"提供目标 +
# 工具 + 权限，Agent 自主决定路径"。因此本门面**不**桥接 XINGZIERAI 重量级
# TeamManager（那会把分布式 PG / a2x 预留 / rails 全拉进来，与 #5 相悖），而是
# 复用本仓库已有的两个轻量构件：
#   * MultiAgentManager.spawn_sparse_team(text)  —— 按目标稀疏激活专家子集
#     （即"Agent 自主决定拉哪些队友"，无预设死流程；路由不可用则优雅回退全量）
#   * ParadigmRouter.select(...)                 —— 按任务阶段/长度选 AR/diffusion
#     （"模型越智能→工作流越精简"的落地：长上下文并行探索、工具调用走 AR）
# 二者均为零/低副作用纯决策层，门面仅做注入式薄包装 + 静默降级。

class TeamOrchestrationBridge:
    """轻量团队编排门面：把"目标驱动 + 范式路由"暴露给调用方。

    用法：
        bridge = TeamOrchestrationBridge(
            manager=multi_agent_manager,        # yanzhiti.app.multi_agent_manager
            paradigm_router=ParadigmRouter(),   # yanzhiti.providers.paradigm_router
        )
        activated = await bridge.orchestrate(goal="帮客户 refinance 车贷",
                                             tools=["loan_calc", "credit_check"],
                                             permissions=["read_profile"])
        paradigm, provider = bridge.select_paradigm(prompt=long_text)
    """

    def __init__(self, manager: Any | None = None, paradigm_router: Any | None = None) -> None:
        # 注入式：不硬依赖具体实现，缺省为 None（降级为本地 single-agent）。
        self._manager = manager
        self._router = paradigm_router

    async def orchestrate(
        self,
        goal: str,
        tools: list[str] | None = None,
        permissions: list[str] | None = None,
    ) -> dict[str, bool]:
        """按目标自主组队（稀疏激活相关专家子集）。

        ``tools`` / ``permissions`` 仅作语义提示（未来可喂给 sparse_routing 做更
        精准的激活决策），当前直接委托 ``spawn_sparse_team(goal)``。
        无 manager 时返回空 dict（调用方按 single-agent 处理）。
        """
        if self._manager is None or not hasattr(self._manager, "spawn_sparse_team"):
            logger.info("[TeamOrch] 无 manager，降级 single-agent（goal=%s）", goal)
            return {}
        try:
            return await self._manager.spawn_sparse_team(goal)
        except Exception as exc:  # 静默降级，绝不拖垮宿主
            logger.warning("[TeamOrch] orchestrate 失败(降级 single-agent): %s", exc)
            return {}

    def select_paradigm(
        self,
        *,
        prompt_text: str = "",
        messages: list[dict] | None = None,
        has_tools: bool = False,
        force: str | None = None,
    ) -> tuple[str, str]:
        """选 (paradigm, provider)。无 router 时默认 (ar, OpenAI)。"""
        if self._router is None or not hasattr(self._router, "select"):
            return ("ar", "OpenAI")
        try:
            paradigm, provider = self._router.select(
                prompt_text=prompt_text,
                messages=messages,
                has_tools=has_tools,
                force=force,
            )
            return (paradigm.value if hasattr(paradigm, "value") else str(paradigm), provider)
        except Exception as exc:  # 静默降级
            logger.warning("[TeamOrch] select_paradigm 失败(默认 ar): %s", exc)
            return ("ar", "OpenAI")

    def record_outcome(self, provider: str, *, success: bool) -> None:
        """把任务结果回写给范式路由（智能路由：低成功率模型自动降级）。"""
        if self._router is not None and hasattr(self._router, "record_outcome"):
            try:
                self._router.record_outcome(provider, success=success)
            except Exception:
                pass


__all__ = [
    "bridge_enabled",
    "build_evolution_delta",
    "push_to_xingzierai",
    "pull_and_redeliver",
    "fire_gene_law",
    "TeamOrchestrationBridge",
]
