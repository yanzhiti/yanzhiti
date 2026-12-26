# -*- coding: utf-8 -*-
"""自进化 git 提交审计：识别 A/B 部署的"悬空 checkpoint"与回滚记录。

可复跑、只读（不改 git 历史）。输出：
  1. [yzt-evolve] 提交统计（applied / checkpoint before / revert）
  2. 悬空 checkpoint 清单：打了 checkpoint before 但没有配对的 applied（说明该轮
     agent/大改进被触发但未落地，或走了回滚），是 A/B 冗余的中间态。
  3. 回滚记录清单：Revert "…applied…" 命中的提交。
用法：
  python scripts/audit_dangling_evolution.py [--json]
"""
import argparse
import json
import subprocess


def git_log() -> list[tuple[str, str]]:
    """返回 [(short_hash, subject)]，最新在前。"""
    out = subprocess.check_output(
        ["git", "log", "--no-color", "--no-decorate", "--format=%h%x1f%s"],
        text=True, encoding="utf-8", errors="ignore",
    )
    rows = []
    for line in out.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 2:
            rows.append((parts[0], parts[1]))
    return rows


def audit() -> dict:
    rows = git_log()
    # 从旧到新扫描：checkpoint 先开，applied 关闭最近的 pending。
    applied = []          # (short, subject, is_revert)
    checkpoint_before = []
    reverted = []
    pending = []          # 未关闭的 checkpoint
    for short, subject in reversed(rows):
        if "yzt-evolve" not in subject:
            continue
        if subject.startswith("Revert"):
            reverted.append(short)
            applied.append((short, subject, True))
            continue
        if subject.startswith("[yzt-evolve] applied"):
            applied.append((short, subject, False))
            # 关闭最近的 pending
            if pending:
                pending.pop()
            else:
                pending.append((short, subject))  # 无配对的 applied（异常）
            continue
        if "[yzt-evolve] checkpoint before" in subject:
            pending.append((short, subject))
            checkpoint_before.append((short, subject))

    return {
        "total_yzt_evolve": len(applied) + len(checkpoint_before),
        "applied_count": len(applied),
        "checkpoint_before_count": len(checkpoint_before),
        "revert_count": len(reverted),
        "reverts": reverted,
        "dangling_checkpoints": [c for c in pending if "checkpoint before" in c[1] and not any(
            a[0] == c[0] for a in applied)],
        "all_dangling": pending,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="自进化 git 提交审计")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    res = audit()
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    print("== 自进化提交统计 ==")
    print(f"  applied : {res['applied_count']}")
    print(f"  checkpoint before : {res['checkpoint_before_count']}")
    print(f"  revert  : {res['revert_count']}")
    print("\n== A/B 回滚记录 ==")
    if res["reverts"]:
        for r in res["reverts"]:
            print(f"  {r}")
    else:
        print("  无")
    print("\n== 悬空 checkpoint（checkpoint 后无 applied 落地）==")
    d = res.get("dangling_checkpoints") or res.get("all_dangling") or []
    if d:
        for short, subject in d:
            print(f"  {short}  {subject[:80]}")
    else:
        print("  无")


if __name__ == "__main__":
    main()