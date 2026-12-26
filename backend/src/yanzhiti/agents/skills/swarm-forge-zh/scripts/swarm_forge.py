#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# flake8: noqa: E501
"""SwarmForge orchestrator: multi-agent software factory pipeline.

Prepares isolated git worktrees for fixed roles (coder / cleaner /
architect / tester), provides stage-to-stage code handoff, and reports
pipeline status. Designed to be invoked by an agent via the shell tool
while the actual role work is delegated to subagents via
``spawn_subagent(fork=True, background=True)``.

Usage:
    python swarm_forge.py init --repo <path> [--roles coder,cleaner,architect,tester] [--base <branch>]
    python swarm_forge.py handoff --from <role> --to <role> [--repo <path>]
    python swarm_forge.py status [--repo <path>]
    python swarm_forge.py merge --role <role> [--repo <path>] [--target <branch>]
    python swarm_forge.py clean [--repo <path>]

State is persisted under ``<repo>/.swarmforge/state.json`` so the agent
can call these commands across multiple turns without losing context.
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logging.basicConfig(
    level=logging.INFO,
    format="[swarmforge] %(levelname)s %(message)s",
)
logger = logging.getLogger("swarm_forge")

DEFAULT_ROLES = ("coder", "cleaner", "architect", "tester")
STATE_DIR_NAME = ".swarmforge"
STATE_FILE_NAME = "state.json"
WORKTREE_PREFIX = "swarmforge"
GIT_TIMEOUT_SECONDS = 60


@dataclass
class RoleState:
    branch: str = ""
    worktree: str = ""
    status: str = "pending"
    task_id: str = ""
    session_id: str = ""


@dataclass
class PipelineState:
    repo: str = ""
    base: str = ""
    roles: dict[str, RoleState] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo": self.repo,
            "base": self.base,
            "roles": {
                name: {
                    "branch": rs.branch,
                    "worktree": rs.worktree,
                    "status": rs.status,
                    "task_id": rs.task_id,
                    "session_id": rs.session_id,
                }
                for name, rs in self.roles.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PipelineState":
        ps = cls(repo=data.get("repo", ""), base=data.get("base", ""))
        for name, rd in (data.get("roles") or {}).items():
            ps.roles[name] = RoleState(
                branch=rd.get("branch", ""),
                worktree=rd.get("worktree", ""),
                status=rd.get("status", "pending"),
                task_id=rd.get("task_id", ""),
                session_id=rd.get("session_id", ""),
            )
        return ps


def _run_git(args: list[str], cwd: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed (rc={result.returncode}): "
            f"{result.stderr.strip()}"
        )
    return result.stdout.strip()


def _state_path(repo: str) -> Path:
    return Path(repo) / STATE_DIR_NAME / STATE_FILE_NAME


def _load_state(repo: str) -> PipelineState:
    sp = _state_path(repo)
    if sp.exists():
        return PipelineState.from_dict(json.loads(sp.read_text("utf-8")))
    return PipelineState(repo=str(Path(repo).resolve()))


def _save_state(ps: PipelineState) -> None:
    sp = _state_path(ps.repo)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(ps.to_dict(), indent=2), "utf-8")


def _ensure_git_repo(repo: str) -> str:
    resolved = str(Path(repo).resolve())
    try:
        _run_git(["rev-parse", "--show-toplevel"], cwd=resolved)
    except RuntimeError as exc:
        raise SystemExit(f"not a git repo: {resolved}: {exc}") from exc
    return resolved


def cmd_init(args: argparse.Namespace) -> int:
    repo = _ensure_git_repo(args.repo)
    roles = tuple(r.strip() for r in args.roles.split(",") if r.strip())
    if not roles:
        roles = DEFAULT_ROLES
    base = args.base or _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo)
    logger.info("initializing pipeline at %s base=%s roles=%s", repo, base, roles)

    ps = PipelineState(repo=repo, base=base)
    for role in roles:
        branch = f"{WORKTREE_PREFIX}/{role}"
        worktree = str(Path(repo).parent / f"{Path(repo).name}-sw-{role}")
        try:
            _run_git(["branch", branch, base], cwd=repo)
        except RuntimeError:
            logger.info("branch %s already exists, reusing", branch)
        if Path(worktree).exists():
            logger.info("worktree %s already exists, reusing", worktree)
        else:
            _run_git(
                ["worktree", "add", "-b", branch, worktree, base],
                cwd=repo,
            )
        ps.roles[role] = RoleState(
            branch=branch,
            worktree=worktree,
            status="ready",
        )
    _save_state(ps)
    _print_json(ps)
    return 0


def cmd_handoff(args: argparse.Namespace) -> int:
    ps = _load_state(_ensure_git_repo(args.repo))
    src = ps.roles.get(args.from_role)
    dst = ps.roles.get(args.to_role)
    if not src or not dst:
        raise SystemExit(f"unknown role pair: {args.from_role}->{args.to_role}")
    logger.info("handoff %s -> %s", args.from_role, args.to_role)
    _run_git(["fetch", "origin"], cwd=ps.repo)
    _run_git(
        ["merge", "--no-edit", src.branch],
        cwd=dst.worktree,
    )
    src.status = "handed_off"
    dst.status = "ready_with_code"
    _save_state(ps)
    _print_json(ps)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    ps = _load_state(_ensure_git_repo(args.repo))
    _print_json(ps)
    return 0


def cmd_merge(args: argparse.Namespace) -> int:
    ps = _load_state(_ensure_git_repo(args.repo))
    rs = ps.roles.get(args.role)
    if not rs:
        raise SystemExit(f"unknown role: {args.role}")
    target = args.target or ps.base
    logger.info("merging %s into %s", rs.branch, target)
    _run_git(["checkout", target], cwd=ps.repo)
    _run_git(["merge", "--no-edit", rs.branch], cwd=ps.repo)
    rs.status = "merged"
    _save_state(ps)
    _print_json(ps)
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    ps = _load_state(_ensure_git_repo(args.repo))
    for name, rs in ps.roles.items():
        if rs.worktree and Path(rs.worktree).exists():
            try:
                _run_git(["worktree", "remove", "--force", rs.worktree], cwd=ps.repo)
            except RuntimeError as exc:
                logger.warning("could not remove worktree %s: %s", rs.worktree, exc)
        if rs.branch:
            try:
                _run_git(["branch", "-D", rs.branch], cwd=ps.repo)
            except RuntimeError as exc:
                logger.warning("could not delete branch %s: %s", rs.branch, exc)
    sp = _state_path(ps.repo)
    if sp.exists():
        sp.unlink()
    logger.info("pipeline cleaned")
    return 0


def _print_json(ps: PipelineState) -> None:
    print(json.dumps(ps.to_dict(), indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("init", help="prepare isolated worktrees per role")
    pi.add_argument("--repo", default=".")
    pi.add_argument("--roles", default=",".join(DEFAULT_ROLES))
    pi.add_argument("--base", default="")
    pi.set_defaults(func=cmd_init)

    ph = sub.add_parser("handoff", help="merge one role's branch into next role's worktree")
    ph.add_argument("--from", dest="from_role", required=True)
    ph.add_argument("--to", dest="to_role", required=True)
    ph.add_argument("--repo", default=".")
    ph.set_defaults(func=cmd_handoff)

    ps_ = sub.add_parser("status", help="print pipeline state")
    ps_.add_argument("--repo", default=".")
    ps_.set_defaults(func=cmd_status)

    pm = sub.add_parser("merge", help="merge a role's branch into target")
    pm.add_argument("--role", required=True)
    pm.add_argument("--repo", default=".")
    pm.add_argument("--target", default="")
    pm.set_defaults(func=cmd_merge)

    pc = sub.add_parser("clean", help="remove all worktrees and branches")
    pc.add_argument("--repo", default=".")
    pc.set_defaults(func=cmd_clean)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except SystemExit:
        raise
    except Exception as exc:
        logger.error("command failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
