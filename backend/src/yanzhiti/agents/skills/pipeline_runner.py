# -*- coding: utf-8 -*-
"""技能流水线编排器（pm-skills 工作流移植，P0/P1 核心）。

移植自 GitHub ``SpaceZephyr/pm-skills`` 的两个关键机制：

1. 总控编排（P0）：一句需求拆成阶段链，逐阶段调度子技能；
   上一环落盘产物 = 下一环输入 + 自动交接摘要，全程零人工搬运。
2. 评审-否决-复评闭环（P1）：阶段可挂多角色 ``review`` 门
   （阻断/重要/建议三级结论），不通过则携带阻断项自动修订并复评；
   决策登记册（ledger）贯穿全链，下游产物可追溯上游结论 ID。

流水线定义位于 ``agents/skills/<slug>-pipe-zh/pipeline.yaml``，
与既有 SOP（``-sop-zh``）的区别：SOP 只记录分发结构；流水线真正
生成文本工件（artifacts）并跨阶段传递上下文。

LLM 接缝：``set_completer(async_fn(system, user) -> str)``。
未注入 completer 时进入结构模式——流水线仍端到端跑通（占位工件），
便于最小环境冒烟与测试。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Optional

import yaml

SKILLS_DIR = Path(__file__).resolve().parent
PIPE_SUFFIX = "-pipe-zh"

LEDGER_TYPES = {"insight", "decision", "risk", "requirement"}
_MAX_HANDOFF_CHARS = 600
_MAX_ARTIFACT_CHARS = 20000

logger = logging.getLogger(__name__)

# 自愈挂钩（P1）：可注入的失败上报函数；默认接 auto_evolve ErrorLedger，
# 导入失败（最小环境）时静默降级。
ErrorLedgerFeeder = Callable[[str, list[str]], None]
_ERROR_LEDGER_FEEDER: Optional[ErrorLedgerFeeder] = None


def set_error_ledger_feeder(feeder: Optional[ErrorLedgerFeeder]) -> None:
    global _ERROR_LEDGER_FEEDER  # pylint: disable=global-statement
    _ERROR_LEDGER_FEEDER = feeder


def _default_error_ledger_feeder(stage_id: str, texts: list[str]) -> None:
    try:
        from auto_evolve.engine.self_heal import ErrorLedger  # type: ignore
    except Exception:  # pragma: no cover - auto_evolve 不在包内属正常情况
        return
    ledger = ErrorLedger()
    for text in texts:
        ledger.record(
            f"pipeline review blocker unresolved: {text}",
            tool_name=f"pipeline_stage:{stage_id}",
        )


def _feed_review_failures(stage_id: str, texts: list[str]) -> None:
    if not texts:
        return
    feeder = _ERROR_LEDGER_FEEDER or _default_error_ledger_feeder
    try:
        feeder(stage_id, texts)
    except Exception:  # 上报失败绝不阻塞流水线主流程
        logger.debug("error-ledger feed failed", exc_info=True)


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------
def get_data_root() -> Path:
    raw = os.environ.get("YANZHITI_DATA_ROOT")
    root = Path(raw).expanduser() if raw else Path.home() / ".yanzhiti"
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_pipeline_runs_dir() -> Path:
    d = get_data_root() / "pipeline_runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _pipe_dir(slug: str) -> Path:
    return SKILLS_DIR / f"{slug}{PIPE_SUFFIX}"


# ---------------------------------------------------------------------------
# discovery / validation
# ---------------------------------------------------------------------------
def list_pipelines() -> list[str]:
    """Return available pipeline slugs（隐藏 -pipe-zh 目录后缀）。"""
    if not SKILLS_DIR.is_dir():
        return []
    return sorted(
        d.name[: -len(PIPE_SUFFIX)]
        for d in SKILLS_DIR.iterdir()
        if d.is_dir() and d.name.endswith(PIPE_SUFFIX)
    )


def get_pipeline(slug: str) -> dict:
    pipe_file = _pipe_dir(slug) / "pipeline.yaml"
    if not pipe_file.exists():
        raise FileNotFoundError(f"Pipeline not found: {slug} ({pipe_file})")
    spec = yaml.safe_load(pipe_file.read_text(encoding="utf-8")) or {}
    validate_pipeline(spec)
    return spec


def validate_pipeline(spec: dict) -> None:
    stages = spec.get("stages") or []
    if not stages:
        raise ValueError("pipeline must contain at least one stage")
    ids = [s.get("id") for s in stages]
    if any(not i for i in ids):
        raise ValueError("every stage needs an 'id'")
    if len(set(ids)) != len(ids):
        raise ValueError(f"duplicate stage ids: {ids}")
    for s in stages:
        if not s.get("skill"):
            raise ValueError(f"stage '{s['id']}' missing 'skill'")
        review = s.get("review")
        if review is not None:
            if not isinstance(review, dict):
                raise ValueError(
                    f"stage '{s['id']}' review must be a mapping",
                )
            roles = review.get("roles") or []
            if not roles:
                raise ValueError(
                    f"stage '{s['id']}' review.roles must be non-empty",
                )
            if int(review.get("max_revisions", 1)) < 0:
                raise ValueError(
                    f"stage '{s['id']}' review.max_revisions must be >= 0",
                )


# ---------------------------------------------------------------------------
# LLM completer seam
# ---------------------------------------------------------------------------
_COMPLETER: Optional[Callable[..., Any]] = None


def set_completer(completer) -> None:
    """注入异步补全函数 ``async completer(system: str, user: str) -> str``。

    生产环境由 app 启动时接到模型网关；测试注入 fake。
    """
    global _COMPLETER  # pylint: disable=global-statement
    _COMPLETER = completer


def get_completer():
    return _COMPLETER


async def _complete(system: str, user: str) -> Optional[str]:
    if _COMPLETER is None:
        return None
    result = _COMPLETER(system, user)
    if asyncio.iscoroutine(result):
        result = await result
    return result if isinstance(result, str) else str(result)


# ---------------------------------------------------------------------------
# prompt helpers
# ---------------------------------------------------------------------------
_STAGE_SYSTEM_PROMPT = (
    "你是 YANZHITI 流水线中的一个执行环节，只负责当前阶段的产出。\n"
    "要求：输出为 Markdown 正文，直接可用，不要复述本提示。"
)

_HANDOFF_SYSTEM_PROMPT = (
    "你是流水线交接员。把上游产物压缩成一份不超过 250 字的交接摘要，"
    "供下一环节直接使用：保留结论、关键数字、未决问题；删除过程性描述。"
)

_LEDGER_SYSTEM_PROMPT = (
    "从产物中提取应跨阶段传递的结论，输出 JSON 数组，每项形如\n"
    '{"type": "insight|decision|risk|requirement", "content": "一句话"}\n'
    "只输出 JSON 数组本身，不要解释。最多 10 条，没有则输出 []。"
)

_REVIEW_SYSTEM_PROMPT = (
    "你是产品评审会（Review Board）。按角色逐一审阅给定产物，"
    "角色列表见用户消息。输出一个 JSON 对象：\n"
    "{\n"
    '  "verdict": "pass" 或 "fail",\n'
    '  "blockers": ["不修就无法开工的阻断项，附提出角色"],\n'
    '  "majors": ["重要项"],\n'
    '  "suggestions": ["建议项"],\n'
    '  "role_notes": {"角色名": "一句话意见"}\n'
    "}\n"
    "只输出 JSON 本身。判定标准：存在任何阻断项即 fail；否则 pass。"
)


def render_template(template: str, ctx: dict) -> str:
    """用显式 token 替换渲染阶段提示词（容忍模板里的其他花括号）。"""
    out = template or ""
    for key, value in ctx.items():
        out = out.replace("{" + key + "}", str(value))
    return out


def extract_json_block(text: str):
    """从 LLM 输出中稳健提取第一个 JSON 值（对象或数组）。"""
    if not text:
        return None
    text = text.strip()
    # 直接尝试整体解析
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        pass
    # 剥掉 markdown 围栏
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.DOTALL)
    if fence:
        try:
            return json.loads(fence.group(1).strip())
        except (json.JSONDecodeError, ValueError):
            pass
    # 括号配平扫描
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        while start != -1:
            depth = 0
            in_str = False
            esc = False
            for idx in range(start, len(text)):
                ch = text[idx]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == opener:
                    depth += 1
                elif ch == closer:
                    depth -= 1
                    if depth == 0:
                        candidate = text[start:idx + 1]
                        try:
                            return json.loads(candidate)
                        except (json.JSONDecodeError, ValueError):
                            break
            start = text.find(opener, start + 1)
    return None


def _truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n…（截断）"


def _structural_summary(text: str) -> str:
    """无 completer 时的抽取式交接摘要：标题行 + 开头正文。"""
    lines = [ln.strip() for ln in (text or "").splitlines()]
    headings = [
        ln.lstrip("#").strip()
        for ln in lines
        if ln.startswith("#") and ln.lstrip("#").strip()
    ]
    body = next((ln for ln in lines if ln and not ln.startswith("#")), "")
    parts = [f"{len(headings)} 个章节"] if headings else []
    if body:
        parts.append(body[:200])
    return "；".join(parts) or "（空产物）"


def format_ledger(entries: list[dict]) -> str:
    if not entries:
        return "（暂无上游结论）"
    return "\n".join(
        f"- [{e['id']}][{e['type']}] {e['content']}" for e in entries
    )


# ---------------------------------------------------------------------------
# run directory layout
# ---------------------------------------------------------------------------
class _RunCtx:
    def __init__(self, run_id: str, slug: str, goal: str, inputs: dict):
        self.run_id = run_id
        self.slug = slug
        self.goal = goal
        self.inputs = inputs
        self.dir = get_pipeline_runs_dir() / run_id
        self.artifacts_dir = self.dir / "artifacts"
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.dir / "state.json"
        self.ledger_path = self.dir / "ledger.json"

    # -- state ------------------------------------------------------------
    def load_state(self) -> dict:
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        return {
            "run_id": self.run_id,
            "pipeline_slug": self.slug,
            "goal": self.goal,
            "inputs": self.inputs,
            "stages": {},
            "blockers": {},
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }

    def save_state(self, state: dict) -> None:
        self.state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # -- ledger -----------------------------------------------------------
    def load_ledger(self) -> list[dict]:
        if self.ledger_path.exists():
            try:
                return json.loads(self.ledger_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        return []

    def save_ledger(self, entries: list[dict]) -> None:
        self.ledger_path.write_text(
            json.dumps(entries, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def artifact_path(self, index: int, stage_id: str) -> Path:
        return self.artifacts_dir / f"{index:02d}-{stage_id}.md"


# ---------------------------------------------------------------------------
# stage execution
# ---------------------------------------------------------------------------
async def _produce_artifact(
    stage: dict,
    index: int,
    goal: str,
    handoff: str,
    ledger_digest: str,
    revision_feedback: str,
) -> str:
    instruction = render_template(
        stage.get("instruction") or "完成「{stage_title}」阶段的产出。",
        {
            "goal": goal,
            "stage_title": stage.get("title") or stage["id"],
            "handoff": handoff,
            "ledger": ledger_digest,
            "revision_feedback": revision_feedback,
        },
    )
    user_parts = [
        f"# 目标\n{goal}",
        f"# 阶段任务\n{instruction}",
    ]
    if handoff:
        user_parts.append(f"# 上游交接摘要\n{_truncate(handoff, _MAX_HANDOFF_CHARS)}")
    if ledger_digest and ledger_digest != "（暂无上游结论）":
        user_parts.append(f"# 上游结论登记册（引用 ID 请保留在产物中）\n{ledger_digest}")
    if revision_feedback:
        user_parts.append(
            "# 评审否决意见（本轮必须逐条修复，并在正文中标注对应编号）\n"
            + revision_feedback,
        )
    text = await _complete(_STAGE_SYSTEM_PROMPT, "\n\n".join(user_parts))
    if text is None:
        text = (
            f"> 结构模式占位产物（未配置 completer）\n\n"
            f"- pipeline stage: `{stage['id']}`\n"
            f"- dispatched skill: `{stage['skill']}`\n"
            f"- goal: {goal}\n"
        )
    return _truncate(text, _MAX_ARTIFACT_CHARS)


async def _make_handoff(artifact: str) -> str:
    summary = await _complete(_HANDOFF_SYSTEM_PROMPT, artifact)
    if summary:
        return _truncate(summary, _MAX_HANDOFF_CHARS)
    return _structural_summary(artifact)


async def _extract_ledger_entries(artifact: str) -> list[dict]:
    raw = await _complete(_LEDGER_SYSTEM_PROMPT, artifact)
    data = extract_json_block(raw or "")
    if not isinstance(data, list):
        return []
    entries = []
    for item in data[:10]:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content", "")).strip()
        etype = str(item.get("type", "insight")).strip().lower()
        if not content:
            continue
        if etype not in LEDGER_TYPES:
            etype = "insight"
        entries.append({"type": etype, "content": content[:300]})
    return entries


async def _run_review_board(
    artifact: str,
    roles: list[str],
    goal: str,
) -> dict:
    """运行一次多角色评审，返回解析后的结论 dict。"""
    user = (
        f"# 被审产物目标\n{goal}\n\n"
        f"# 参与角色（逐一给出意见）\n{'、'.join(roles)}\n\n"
        f"# 被审产物\n{artifact}"
    )
    raw = await _complete(_REVIEW_SYSTEM_PROMPT, user)
    parsed = extract_json_block(raw or "")
    if isinstance(parsed, dict) and "verdict" in parsed:
        verdict = str(parsed.get("verdict", "pass")).lower()
        return {
            "verdict": "fail" if verdict == "fail" else "pass",
            "blockers": [str(b) for b in parsed.get("blockers", []) if b],
            "majors": [str(m) for m in parsed.get("majors", []) if m],
            "suggestions": [str(s) for s in parsed.get("suggestions", []) if s],
            "role_notes": parsed.get("role_notes")
            if isinstance(parsed.get("role_notes"), dict)
            else {},
            "raw": (raw or "")[:4000],
        }
    # 无法解析时保守放行并标记 unparsed，避免坏输出卡死整条流水线
    return {
        "verdict": "pass",
        "unparsed": True,
        "raw": (raw or "")[:4000],
        "blockers": [],
        "majors": [],
        "suggestions": [],
        "role_notes": {},
    }


def _register_blockers(state: dict, stage_id: str, blockers: list[str]) -> list[dict]:
    registered = []
    for text in blockers:
        bid = f"R{len(state['blockers']) + 1}"
        entry = {
            "id": bid,
            "stage": stage_id,
            "text": text,
            "resolved_in": None,
        }
        state["blockers"][bid] = entry
        registered.append(entry)
    return registered


def _mark_blockers_resolved(state: dict, stage_id: str) -> None:
    for entry in state["blockers"].values():
        if entry["resolved_in"] is None:
            entry["resolved_in"] = stage_id


# ---------------------------------------------------------------------------
# main entry
# ---------------------------------------------------------------------------
async def _notify(cb: Optional[Callable[[dict], Any]], event: dict) -> None:
    if cb is None:
        return
    result = cb(event)
    if asyncio.iscoroutine(result):
        await result


async def run_pipeline(
    slug: str,
    inputs: dict,
    run_id: Optional[str] = None,
    on_stage: Optional[Callable[[dict], Any]] = None,
) -> dict:
    """执行一条流水线（支持断点续跑）。

    ``inputs`` 至少包含流水线声明的 ``goal_key``（默认 ``goal``）。
    ``on_stage(stage_event)`` 可选回调用于进度上报（awaitable 或同步均可）。
    """
    spec = get_pipeline(slug)
    goal_key = spec.get("goal_key", "goal")
    inputs = dict(inputs or {})
    goal = str(inputs.pop(goal_key, "")).strip()

    run_id = run_id or f"{slug}-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}"
    ctx = _RunCtx(run_id, slug, goal, inputs)
    state = ctx.load_state()
    ledger = ctx.load_ledger()

    stages_cfg = spec["stages"]
    completed_ids = {
        sid
        for sid, rec in state["stages"].items()
        if rec.get("status") in ("done", "done_with_review_fail", "skipped")
    }
    handoff = ""
    events = []

    for index, stage in enumerate(stages_cfg, start=1):
        sid = stage["id"]
        if sid in completed_ids:
            rec = state["stages"][sid]
            handoff = rec.get("handoff", "")
            continue

        await _notify(
            on_stage,
            {
                "event": "stage_start",
                "stage_id": sid,
                "skill": stage["skill"],
                "index": index,
                "total": len(stages_cfg),
                "title": stage.get("title") or sid,
                "has_review": bool(stage.get("review")),
            },
        )

        ledger_digest = format_ledger(ledger)
        review_cfg = stage.get("review")
        max_revisions = (
            int(review_cfg.get("max_revisions", 1)) if review_cfg else 0
        )
        rounds = []
        revision_feedback = ""
        final_status = "done"

        while True:
            artifact = await _produce_artifact(
                stage, index, goal, handoff, ledger_digest, revision_feedback,
            )
            round_record: dict = {}

            if review_cfg:
                verdict = await _run_review_board(
                    artifact,
                    [str(r) for r in review_cfg.get("roles", [])],
                    goal,
                )
                new_blockers = []
                if verdict["verdict"] == "fail":
                    new_blockers = _register_blockers(
                        state, sid, verdict.get("blockers", []),
                    )
                round_record = {
                    "verdict": verdict["verdict"],
                    "unparsed": verdict.get("unparsed", False),
                    "blocker_ids": [b["id"] for b in new_blockers],
                    "blockers": verdict.get("blockers", []),
                    "majors": verdict.get("majors", []),
                    "suggestions": verdict.get("suggestions", []),
                }
                review_path = (
                    ctx.artifacts_dir.parent
                    / f"{index:02d}-{sid}.review-{len(rounds)}.json"
                )
                review_path.write_text(
                    json.dumps(verdict, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                rounds.append(round_record)

                await _notify(
                    on_stage,
                    {
                        "event": "review",
                        "stage_id": sid,
                        "round": len(rounds),
                        "verdict": round_record["verdict"],
                        "blocker_ids": round_record["blocker_ids"],
                    },
                )

                if verdict["verdict"] == "pass":
                    _mark_blockers_resolved(state, sid)
                    break
                if len(rounds) > max_revisions:
                    final_status = "done_with_review_fail"
                    break
                revision_feedback = "\n".join(
                    f"[{b['id']}] {b['text']}" for b in new_blockers
                ) or "\n".join(verdict.get("blockers", []))
                continue
            break

        if final_status == "done_with_review_fail":
            # 复评仍不通过 → 喂给自愈 ErrorLedger（Fail→反思→提炼）；
            # 只取最后一轮阻断项，避免同一问题重复入账。
            _feed_review_failures(
                sid,
                list(rounds[-1].get("blockers", [])) if rounds else [],
            )

        artifact_path = ctx.artifact_path(index, sid)
        artifact_path.write_text(artifact, encoding="utf-8")

        handoff = await _make_handoff(artifact)

        if stage.get("ledger_extract"):
            extracted = await _extract_ledger_entries(artifact)
            for entry in extracted:
                entry_id = f"D{len(ledger) + 1}"
                ledger.append({**entry, "id": entry_id, "stage": sid})
            ctx.save_ledger(ledger)

        state["stages"][sid] = {
            "status": final_status,
            "skill": stage["skill"],
            "artifact": str(artifact_path),
            "handoff": handoff,
            "rounds": rounds,
        }
        ctx.save_state(state)

        event = {
            "event": "stage_done",
            "stage_id": sid,
            "status": final_status,
            "artifact": str(artifact_path),
            "rounds": rounds,
        }
        events.append(event)
        await _notify(on_stage, event)

    report_path = _write_report(ctx, state, spec, ledger)
    unresolved = [b for b in state["blockers"].values() if not b["resolved_in"]]
    overall = "failed" if unresolved or any(
        r["status"] == "done_with_review_fail" for r in state["stages"].values()
    ) else "passed"

    return {
        "run_id": run_id,
        "pipeline_slug": slug,
        "status": overall,
        "goal": goal,
        "stages": {k: v["status"] for k, v in state["stages"].items()},
        "ledger": ledger,
        "blockers": state["blockers"],
        "report": str(report_path),
        "dir": str(ctx.dir),
        "events": events,
    }


def _write_report(ctx: _RunCtx, state: dict, spec: dict, ledger: list[dict]) -> Path:
    all_done = all(
        r["status"] == "done" for r in state["stages"].values()
    ) if state["stages"] else False
    lines = [
        f"# 流水线报告：{spec.get('display_name') or spec.get('name', ctx.slug)}",
        "",
        f"- run_id: `{ctx.run_id}`",
        f"- 目标：{ctx.goal}",
        f"- 状态：**{'通过' if all_done else '含未决项'}**",
        "",
        "## 阶段产出",
        "| 阶段 | 状态 | 工件 | 评审轮次 |",
        "|------|------|------|----------|",
    ]
    for sid, rec in state["stages"].items():
        lines.append(
            f"| {sid} | {rec['status']} | "
            f"`{Path(rec['artifact']).name}` | {len(rec.get('rounds', []))} |",
        )
    lines += ["", "## 决策登记册（跨阶段追溯）"]
    lines += [format_ledger(ledger)] if ledger else ["（无）"]
    lines += ["", "## 评审阻断项覆盖检查"]
    if state["blockers"]:
        for bid, b in sorted(state["blockers"].items()):
            resolved = "已解决" if b["resolved_in"] else "**未决**"
            lines.append(f"- [{bid}]（{b['stage']}）{resolved}：{b['text']}")
    else:
        lines.append("（无阻断项）")
    path = ctx.dir / "report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def get_run(run_id: str) -> dict:
    """读取一次运行的落盘状态（state + ledger + report 正文）。"""
    run_dir = get_pipeline_runs_dir() / run_id
    state_path = run_dir / "state.json"
    if not state_path.exists():
        raise FileNotFoundError(f"Pipeline run not found: {run_id}")
    state = json.loads(state_path.read_text(encoding="utf-8"))
    ledger_path = run_dir / "ledger.json"
    if ledger_path.exists():
        state["ledger"] = json.loads(ledger_path.read_text(encoding="utf-8"))
    report_path = run_dir / "report.md"
    state["report_exists"] = report_path.exists()
    if report_path.exists():
        state["report_content"] = report_path.read_text(encoding="utf-8")
    artifact_names = {}
    for sid, rec in state.get("stages", {}).items():
        art = rec.get("artifact")
        if art and Path(art).exists():
            try:
                artifact_names[sid] = Path(art).read_text(
                    encoding="utf-8",
                    errors="replace",
                )
            except OSError:
                artifact_names[sid] = ""
    state["artifact_contents"] = artifact_names
    state["dir"] = str(run_dir)
    return state


# ---------------------------------------------------------------------------
# CLI（冒烟用）
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# background runs + progress stream（后台任务 + SSE 进度）
# ---------------------------------------------------------------------------
class PipelineRunHandle:
    """一次后台运行的内存句柄：事件缓冲区 + 终态。

    ``events`` 只追加；订阅者各自维护读取游标，因此支持多个
    订阅者与断线重连（按索引补发）。
    """

    def __init__(self, run_id: str, slug: str):
        self.run_id = run_id
        self.slug = slug
        self.events: list[dict] = []
        self.finished = False
        self.status = "running"
        self.error: Optional[str] = None
        self.result: Optional[dict] = None
        self.task: Optional["asyncio.Task"] = None

    def push(self, event: dict) -> None:
        self.events.append(event)

    def snapshot(self) -> dict:
        return {
            "run_id": self.run_id,
            "pipeline_slug": self.slug,
            "status": self.status,
            "finished": self.finished,
            "error": self.error,
            "event_count": len(self.events),
        }


_RUN_HANDLES: dict[str, PipelineRunHandle] = {}
_MAX_FINISHED_HANDLES = 30


def get_run_handle(run_id: str) -> Optional[PipelineRunHandle]:
    return _RUN_HANDLES.get(run_id)


def _purge_finished_handles() -> None:
    finished = [
        (rid, h)
        for rid, h in _RUN_HANDLES.items()
        if h.finished
    ]
    if len(finished) <= _MAX_FINISHED_HANDLES:
        return
    for rid, _ in finished[: len(finished) - _MAX_FINISHED_HANDLES]:
        _RUN_HANDLES.pop(rid, None)


async def start_pipeline_background(
    slug: str,
    inputs: dict,
    run_id: Optional[str] = None,
) -> dict:
    """把流水线注册为后台 asyncio 任务，立即返回 run_id。"""
    spec = get_pipeline(slug)
    validate_pipeline_inputs(spec, inputs)
    run_id = (
        run_id
        or f"{slug}-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}"
    )
    handle = PipelineRunHandle(run_id=run_id, slug=slug)
    handle.push({"event": "started", "pipeline_slug": slug})
    _RUN_HANDLES[run_id] = handle
    _purge_finished_handles()

    async def _on_stage(event: dict) -> None:
        handle.push(event)

    async def _runner() -> None:
        try:
            result = await run_pipeline(
                slug,
                inputs,
                run_id=run_id,
                on_stage=_on_stage,
            )
            handle.result = result
            handle.status = result.get("status", "passed")
            handle.push(
                {
                    "event": "done",
                    "status": handle.status,
                    "report": result.get("report", ""),
                    "ledger_count": len(result.get("ledger", [])),
                    "blocker_count": len(result.get("blockers", {})),
                },
            )
        except Exception as exc:  # 后台任务兜底：错误进事件流而非静默
            handle.status = "failed"
            handle.error = f"{type(exc).__name__}: {exc}"
            handle.push({"event": "error", "message": handle.error})
        finally:
            handle.finished = True

    handle.task = asyncio.create_task(_runner())
    return {
        "run_id": run_id,
        "pipeline_slug": slug,
        "status": "started",
        "stage_count": len(spec["stages"]),
    }


def validate_pipeline_inputs(spec: dict, inputs: Optional[dict]) -> None:
    goal_key = spec.get("goal_key", "goal")
    if not str((inputs or {}).get(goal_key, "")).strip():
        raise ValueError(
            f"inputs.{goal_key} is required and must be non-empty",
        )


async def iter_pipeline_events(
    run_id: str,
    after: int = -1,
    poll_seconds: float = 0.25,
    heartbeat_seconds: float = 15.0,
):
    """逐条产出 ``(kind, idx, payload)``；kind ∈ {"heartbeat","event"}。

    - ``after=-1`` 从头回放缓冲区（新订阅者）；
    - 已结束且无句柄的运行由调用方先落 404 或读盘快照；
    - 结束时最后一条事件必为 ``done`` / ``error``。
    """
    handle = _RUN_HANDLES.get(run_id)
    if handle is None:
        # 进程重启等场景：从盘上快照合成终局事件流
        try:
            state = get_run(run_id)
        except FileNotFoundError:
            raise KeyError(run_id) from None
        yield (
            "event",
            0,
            {
                "event": "done",
                "status": state.get("stages", {}),
                "replayed_from_disk": True,
            },
        )
        return

    idx = max(0, after + 1) if after >= 0 else 0
    last_beat = time.monotonic()
    while True:
        events = handle.events
        while idx < len(events):
            yield ("event", idx, events[idx])
            idx += 1
        if handle.finished and idx >= len(events):
            break
        now = time.monotonic()
        if now - last_beat >= heartbeat_seconds:
            last_beat = now
            yield ("heartbeat", idx, None)
        await asyncio.sleep(poll_seconds)


def main() -> None:  # pragma: no cover
    import argparse

    ap = argparse.ArgumentParser(description="YanZhiTi 流水线编排器 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="列出可用流水线")
    p_run = sub.add_parser("run", help="执行一条流水线")
    p_run.add_argument("slug")
    p_run.add_argument("--goal", required=True)
    p_run.add_argument("--input", action="append", default=[], help="key=value")
    args = ap.parse_args()

    if args.cmd == "list":
        print("\n".join(list_pipelines()))
        return
    inputs = {"goal": args.goal}
    for pair in args.input:
        k, _, v = pair.partition("=")
        inputs[k] = v
    result = asyncio.run(run_pipeline(args.slug, inputs))
    print(json.dumps(result["stages"], ensure_ascii=False, indent=2))
    print("report:", result["report"])


if __name__ == "__main__":  # pragma: no cover
    main()
