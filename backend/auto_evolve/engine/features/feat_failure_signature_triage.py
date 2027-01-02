"""Cluster failure signatures by root cause and triage candidate targets."""
import hashlib
import re

NAME = "failure_signature_triage"
CAPABILITY = (
    "将失败签名账本与近期门拒记录按根因模式聚类，结合封锁状态与目标上下文输出"
    "可重试、需换目标或应规避的分流决策及去重后的探索方向"
)
_WORD = re.compile(r"[a-z0-9_]+")
_STOP = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "into", "when",
    "then", "error", "failed", "failure", "exception", "traceback", "file",
    "line", "in", "at", "of", "to", "a", "an", "on", "by", "is", "not",
})


def _text(item):
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for key in ("signature", "reason", "message", "error", "pattern", "root_cause"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def _target(item):
    if isinstance(item, dict):
        for key in ("target", "target_file", "file", "path"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def _blocked(item):
    return bool(isinstance(item, dict) and (
        item.get("blocked") or item.get("is_blocked") or item.get("status") == "blocked"
    ))


def _tokens(text):
    return {w for w in _WORD.findall(text.lower()) if len(w) > 2 and w not in _STOP}


def _cluster_of(tokens, centroids, threshold=0.34):
    best, score = -1, 0.0
    for idx, center in enumerate(centroids):
        union = tokens | center
        value = len(tokens & center) / len(union) if union else 0.0
        if value > score:
            best, score = idx, value
    return best if best >= 0 and score >= threshold else -1


def run(signatures: list[dict], rejections: list[dict],
        candidate_targets: list[str], max_clusters: int = 12) -> dict:
    """Return deterministic root-cause clusters and target triage decisions."""
    sigs = [s for s in (signatures or []) if isinstance(s, (dict, str))]
    rejs = [r for r in (rejections or []) if isinstance(r, (dict, str))]
    limit = max(1, int(max_clusters)) if isinstance(max_clusters, (int, float)) else 12

    blocked_sigs = {_text(s).strip() for s in sigs if _blocked(s) and _text(s).strip()}
    blocked_targets = {_target(s) for s in sigs if _blocked(s) and _target(s)}
    for r in rejs:
        if _blocked(r):
            if _text(r).strip():
                blocked_sigs.add(_text(r).strip())
            if _target(r):
                blocked_targets.add(_target(r))

    records = []
    for item in sigs + rejs:
        text = _text(item)
        tokens = _tokens(text)
        if text or tokens:
            records.append((text, tokens, _target(item), _blocked(item)))

    centroids, members = [], []
    for text, tokens, target, is_blocked in records:
        idx = _cluster_of(tokens, centroids)
        if idx < 0:
            if len(centroids) >= limit:
                idx = min(range(len(centroids)),
                          key=lambda i: (-len(tokens & centroids[i]), i))
            else:
                centroids.append(set(tokens))
                members.append([])
                idx = len(centroids) - 1
        centroids[idx].update(tokens)
        members[idx].append((text, target, is_blocked))

    clusters, hints = [], []
    for idx, group in enumerate(members):
        texts = sorted({g[0] for g in group if g[0]})
        sample = texts[0] if texts else ""
        digest = hashlib.sha1(" ".join(sorted(centroids[idx])).encode()).hexdigest()[:8]
        label = " ".join(sorted(centroids[idx])[:5]) or f"cluster_{idx}"
        clusters.append({
            "cluster_id": f"rc_{digest}",
            "label": label,
            "size": len(group),
            "blocked": any(g[2] for g in group),
            "sample": sample,
        })
        hints.append(f"avoid_root_cause:{label}")

    retryable, switch_target, avoid = [], [], []
    for target in dict.fromkeys(t for t in (candidate_targets or []) if isinstance(t, str) and t):
        t_tokens = _tokens(target)
        matched = [c for c in clusters if c["blocked"] and (
            not t_tokens or len(t_tokens & _tokens(c["label"])) > 0
        )]
        if target in blocked_targets:
            avoid.append({"target": target, "reason": "blocked_target"})
        elif matched:
            switch_target.append({"target": target, "reason": "blocked_root_cause"})
        else:
            retryable.append(target)

    directions = []
    for hint in hints:
        if hint not in directions:
            directions.append(hint)
    return {
        "clusters": clusters,
        "retryable_targets": retryable,
        "switch_target_candidates": switch_target,
        "avoid_targets": avoid,
        "exploration_directions": directions[:limit],
        "blocked_targets": sorted(blocked_targets),
        "blocked_signatures": sorted(blocked_sigs),
    }
