"""进化提示词的语义上下文精简（对标 AIDE² 85 号的上下文策略）。

## 为什么不是继续做字符截断

原始 ``_truncate_messages`` 保留前 500 / 后 500 字符，中间整段丢弃。
这在 AIDE² 的实测里正是 0 号的做法：每次起草都把大段旧记录拼进提示词，
搜索后段单次调用的 prompt 比 85 号长 7~50 倍——省下的钱本可以多试几份方案。

85 号的两条规则（arXiv 2609.26457 §3.5）：
  1. 只看**起点**和**近期候选**的简要记录，而不是全量历史；
  2. 出错候选占比达阈值（论文用 15%）时，从近期错误里提取最多 3 种
     重复报错补回上下文——平时不付这个钱，真出问题时才有细节。

本模块把这两条规则实现为纯函数，供 ``llm_rsi`` 的 prompt 构建与消息截断
共用。所有精简都留可观测统计（原字符数 / 精简后 / 丢弃的 section），
避免「省了 token 但没人知道省在哪」。

## 诚实边界

- 精简只针对**历史类** section（经验、程序库灵感、旧候选全文）；
  任务定义、输出格式、红线、门禁协议一律不可删（见 SECTION_PRIORITY）。
- 错误聚类是按**归一化签名**计数，不是语义聚类；同一根因的不同措辞
  可能分成两簇。这是可接受的近似——判据是「重复的报错被看见」，
  不是「精确归类」。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable

__all__ = [
    "DistillStats",
    "compress_proposals",
    "cluster_recent_errors",
    "format_error_clusters",
    "distill_message_content",
]

#: section 优先级：数值越高越不可删。
#: 任务/输出格式/红线/门禁是「起点」，任何预算下都必须保留。
SECTION_PRIORITY: dict[str, int] = {
    "任务": 100,
    "输出格式（严格 JSON）": 100,
    "红线文件（绝对禁止）": 95,
    "小补丁生成协议（硬性，违反 = 整轮浪费预算）": 90,
    "系统上下文": 85,
    "可修改的真实文件清单（仅这些文件真实存在）": 80,
    "目标文件真实源码片段（来自磁盘，不要凭想象改）": 75,
    "被采纳的改进候选": 65,
    "最近被安全门拒绝的真实批次（必须避开，重复被拒=整轮浪费）": 55,
    "上一次执行失败反馈（必须针对它修改，禁止原样重试）": 55,
    "已反复失败的路径（必须换策略或换目标，禁止重试）": 45,
    "已证明无效的动作（禁止生成）": 45,
    "导师指引": 40,
    "历史经验（复用成功模式，避免重复犯错）": 25,
}

#: 低于该优先级的 section 一律视为可丢弃（程序数据库灵感等）。
DROPPABLE_PRIORITY = 35

#: 错误聚类触发比例（论文 85 号用 15%）。
ERROR_CLUSTER_THRESHOLD = 0.15

#: 最多补回的重复报错种类数（论文 85 号用 3）。
MAX_ERROR_CLUSTERS = 3


@dataclass
class DistillStats:
    """一次精简的可观测统计。"""

    original_chars: int = 0
    distilled_chars: int = 0
    kept_sections: list[str] = field(default_factory=list)
    dropped_sections: list[str] = field(default_factory=list)
    proposal_count: int = 0
    error_total: int = 0
    error_cluster_count: int = 0

    @property
    def ratio(self) -> float:
        if not self.original_chars:
            return 1.0
        return round(min(1.0, max(0.0, self.distilled_chars / self.original_chars)), 3)

    def to_dict(self) -> dict:
        return {
            "original_chars": self.original_chars,
            "distilled_chars": self.distilled_chars,
            "ratio": self.ratio,
            "kept_sections": self.kept_sections,
            "dropped_sections": self.dropped_sections,
            "proposal_count": self.proposal_count,
            "error_total": self.error_total,
            "error_cluster_count": self.error_cluster_count,
        }


def _section_priority(title: str) -> int:
    """按完整标题精确匹配；未登记的 section 归为可丢弃。"""
    if title in SECTION_PRIORITY:
        return SECTION_PRIORITY[title]
    for key, value in SECTION_PRIORITY.items():
        if key in title or title in key:
            return value
    return DROPPABLE_PRIORITY - 1


def compress_proposals(
    proposals: list[dict],
    max_entries: int = 5,
    max_remedy_chars: int = 200,
) -> tuple[list[dict], DistillStats]:
    """只保留起点 + 近期候选的简要字段。

    ``起点`` = 第一条，保留它以便模型知道搜索从哪开始；
    ``近期`` = 最后 ``max_entries - 1`` 条；
    中间的旧版本整段丢弃（论文 0 号的问题就是把它们全拼进 prompt）。

    ``result`` 全文是最主要的膨胀源，这里压成一行摘要（成功/失败 + 目标）。
    """
    stats = DistillStats()
    original = len(proposals or [])
    stats.proposal_count = original
    if not proposals:
        stats.original_chars = 2
        stats.distilled_chars = 2
        return [], stats

    if len(proposals) <= max_entries:
        picked = list(proposals)
    else:
        picked = [proposals[0]] + list(proposals[-(max_entries - 1):])

    out: list[dict] = []
    for p in picked:
        item = {
            "name": str(p.get("name", ""))[:80],
            "target": str(p.get("target", ""))[:80],
            "remedy": str(p.get("remedy", ""))[:max_remedy_chars],
            "confidence": p.get("confidence"),
        }
        actions = p.get("evolution_actions") or []
        if isinstance(actions, list) and actions:
            compact = []
            for a in actions[:3]:
                if not isinstance(a, dict):
                    continue
                result = str(a.get("result", ""))
                # 「源码进化成功: xxx (安全等级=yellow, 耗时=86416ms)」
                # → 「成功: xxx」——耗时/安全等级对下一步生成无用。
                short = result.split("(")[0].strip()[:90]
                compact.append({
                    "action": str(a.get("action", ""))[:40],
                    "target": str(a.get("target", ""))[:80],
                    "result": short,
                })
            if compact:
                item["actions"] = compact
        out.append(item)

    stats.original_chars = len(_dump(proposals))
    stats.distilled_chars = len(_dump(out))
    return out, stats


def _dump(value: Any) -> str:
    import json

    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


#: 目标文件名必须一并抽象掉。2026-12-13 实测：49 条真实失败里，按文件名
#: 分簇后最高只占 8.2%，15% 阈值永远达不到 → 错误聚类成死代码。
#: 真实痛点是「同一道门反复拦不同文件」，抽象成 <FILE> 后两类 M-RATE-LIMIT
#: 错误各占 ~28%，才会真的被补回提示词。
_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/][^\s]+|[^\s]*[\\/])?[\w.\-]+\.py(?::\d+)?"
)
_NUM_RE = re.compile(r"\b\d+\b|0x[0-9a-fA-F]+")

#: 失败标记：真实 ``result`` 往往是「动作回显 + 换行 + 门禁裁决」的多行文本，
#: 真正的失败原因在带这些标记的那一行。
_FAILURE_MARKERS = ("失败", "拒绝", "无效")


def _failure_line(text: str) -> str:
    """从多行执行结果里捞出真正的失败行（取最后一条带失败标记的行）。

    2027-01-01 实测：``result`` 常是「观测增强已记录: scan_rule={...}」+
    换行 + 「[机器验收门拒绝·失败] no_py_target_files → 已回滚」。直接对整段
    做 160 字符截断时，保留下来的全是前缀回显，真正的失败类型被切掉，
    于是 58 条真实失败聚成一条噪声签名（还因 sources 列表不同被拆成 7/3）。
    """
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    matched = [ln for ln in lines if any(m in ln for m in _FAILURE_MARKERS)]
    if matched:
        return matched[-1]
    return lines[-1]


def normalize_error(text: str) -> str:
    """归一化错误文案：剥离目标文件名、数字、路径，保留错误门与失败类型。"""
    cleaned = _PATH_RE.sub("<FILE>", _failure_line(text))
    cleaned = _NUM_RE.sub("#", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:160]


def cluster_recent_errors(
    errors: Iterable[str],
    threshold: float = ERROR_CLUSTER_THRESHOLD,
    max_clusters: int = MAX_ERROR_CLUSTERS,
) -> tuple[list[tuple[str, int, float]], int]:
    """重复错误聚类。返回 ([(签名, 次数, 占比)], 总条数)。

    只有占比 ≥ ``threshold`` 的簇才返回——这是「平时不付细节钱」的关键。
    """
    items = [str(e) for e in (errors or []) if str(e or "").strip()]
    if not items:
        return [], 0
    counter = Counter(normalize_error(e) for e in items)
    total = len(items)
    clustered = [
        (sig, cnt, round(cnt / total, 3))
        for sig, cnt in counter.most_common(max_clusters)
        if cnt / total >= threshold
    ]
    return clustered, total


def format_error_clusters(
    clusters: list[tuple[str, int, float]],
    total: int,
) -> str:
    """把聚类结果渲染成可注入 prompt 的 section 文本。"""
    if not clusters:
        return ""
    lines = [f"近期 {total} 次执行里，重复出现且占比 ≥15% 的报错："]
    for sig, cnt, ratio in clusters:
        lines.append(f"- {sig}（{cnt}/{total} = {ratio:.0%}）")
    lines.append("这些是高频坑：生成动作前先确认没有重蹈覆辙。"
                 "未达到 15% 的偶发错误不在此列，避免为噪声付费。")
    return "\n".join(lines)


def distill_message_content(
    content: str,
    budget_chars: int,
) -> tuple[str, DistillStats]:
    """按 section 语义裁剪长消息，替代「保留头尾各 500 字符」。

    策略：
      1. 按 ``## 标题`` 切段，标题不明的开头段落视为前言（保留）；
      2. 按 SECTION_PRIORITY 从低到高丢弃，直到满足预算；
      3. 高优先级 section（≥80）永不丢弃；
      4. 全丢完仍超限时，对保留内容做一次头尾截断兜底。
    """
    stats = DistillStats(original_chars=len(content or ""))
    if not content or len(content) <= budget_chars:
        stats.distilled_chars = len(content or "")
        stats.kept_sections = ["<all>"]
        return content or "", stats

    lines = content.splitlines()
    preamble: list[str] = []
    sections: list[tuple[str, list[str], int]] = []
    current_title = ""
    current_lines: list[str] = []
    for line in lines:
        if line.startswith("## "):
            if current_title or current_lines:
                sections.append((current_title, current_lines,
                                 _section_priority(current_title)))
            current_title = line[3:].strip()
            current_lines = [line]
        elif current_title:
            current_lines.append(line)
        else:
            preamble.append(line)
    if current_title or current_lines:
        sections.append((current_title, current_lines,
                         _section_priority(current_title)))

    def render(pre: list[str], secs: list[tuple[str, list[str], int]]) -> str:
        parts = ["\n".join(pre)] if pre else []
        for _, body, _prio in secs:
            parts.append("\n".join(body))
        return "\n".join(parts).strip()

    kept = list(sections)
    # 每轮**重新**挑当前最低优先级的 section 丢弃。
    # 不能预先算 index 列表：丢弃后 kept 变短，旧 index 会错位甚至越界，
    # 导致大 section 留存、预算不达标（2026-12-13 实测踩到）。
    while len(render(preamble, kept)) > budget_chars:
        candidates = [
            (prio, -len("\n".join(body)), idx)
            for idx, (_title, body, prio) in enumerate(kept)
            if prio < 80
        ]
        if not candidates:
            break
        _prio, _neg_len, drop_idx = min(candidates)
        stats.dropped_sections.append(kept[drop_idx][0])
        kept.pop(drop_idx)

    # 第二轮：高优先级但正文过长 → 摘要而非整段保留。
    # 实测：小补丁协议单节 ~2500 字符，极紧预算下若整段保留，最终兜底
    # head-tail 截断会切掉夹在中间的红线指令——安全指令反而先死。
    # 故「任务 / 输出格式 / 红线」三节 PINNED 全文保留，其余高优先级
    # 只留标题 + 前 8 行 + 末 2 行。
    pinned = {"任务", "输出格式（严格 JSON）", "红线文件（绝对禁止）"}
    summarizable = [
        i for i, (title, _body, prio) in enumerate(kept)
        if title not in pinned and prio >= 80
    ]
    for i in sorted(summarizable, key=lambda j: kept[j][2]):
        if len(render(preamble, kept)) <= budget_chars:
            break
        title, body, prio = kept[i]
        if len(body) <= 12:
            continue
        kept[i] = (
            title,
            body[:9] + ["  ... [极紧预算：长指令已摘要，详见默认预算下的完整版]"]
            + body[-2:],
            prio,
        )
        stats.dropped_sections.append(title + "(summarized)")

    result = render(preamble, kept)
    stats.kept_sections = [s[0] or "<preamble>" for s in kept]
    # 兜底：高优先级内容本身就超预算（罕见），才退回字符截断。
    if len(result) > budget_chars:
        half = max(budget_chars // 2, 1)
        result = result[:half] + "\n... [语义精简后仍超限，头尾保留] ...\n" + result[-half:]
        stats.dropped_sections.append("<head-tail fallback>")
    stats.distilled_chars = len(result)
    return result, stats
