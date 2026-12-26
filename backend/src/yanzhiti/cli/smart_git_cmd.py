# -*- coding: utf-8 -*-
"""CLI: smart git assistant (sgc) — AI commit message & conflict resolution.

Commands:
    yanzhiti sgc commit   Generate a commit message via AI (and optionally commit)
    yanzhiti sgc resolve  Analyze merge conflicts and apply AI suggestions
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import click

from ..smart_git.service import SmartGitService


@click.group("sgc")
def sgc_group() -> None:
    """Smart Git Assistant — AI commit messages & conflict resolution."""


@sgc_group.command("commit")
@click.option(
    "--cwd",
    "cwd",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Working directory (default: current directory).",
)
@click.option(
    "--unstaged",
    is_flag=True,
    default=False,
    help="Use unstaged diff instead of staged diff.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    default=False,
    help="Commit immediately with the generated message (no prompt).",
)
def sgc_commit(cwd: Path | None, unstaged: bool, yes: bool) -> None:
    """Generate a Conventional Commits message via AI."""
    cwd = cwd or Path.cwd()
    svc = SmartGitService()
    svc.set_workspace(cwd)

    try:
        message = asyncio.run(svc.generate_commit_message(staged=not unstaged))
    except Exception as exc:  # noqa: BLE001
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    if not message:
        click.echo("No diff available to generate a commit message from.")
        return

    click.echo("Generated commit message:")
    click.echo(f"  {message}")

    if yes or click.confirm("Commit with this message?", default=False):
        from ..utils.command_runner import run_command_async

        async def _commit() -> None:
            result = await run_command_async(
                ["git", "commit", "-m", message],
                cwd=str(cwd),
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=None,
            )
            if result.returncode != 0:
                click.echo(
                    f"Commit failed: {result.stderr.strip() or result.stdout.strip()}",
                    err=True,
                )
            else:
                click.echo("Committed successfully.")

        asyncio.run(_commit())


@sgc_group.command("resolve")
@click.option(
    "--cwd",
    "cwd",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Working directory (default: current directory).",
)
@click.option(
    "--apply",
    is_flag=True,
    default=False,
    help="Apply AI suggestions automatically (no interactive prompt).",
)
def sgc_resolve(cwd: Path | None, apply: bool) -> None:
    """Analyze merge conflicts and apply AI suggestions."""
    cwd = cwd or Path.cwd()
    svc = SmartGitService()
    svc.set_workspace(cwd)

    try:
        results = asyncio.run(svc.analyze_conflicts())
    except Exception as exc:  # noqa: BLE001
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    if not results:
        click.echo("No merge conflicts detected.")
        return

    for result in results:
        click.echo(f"\nFile: {result.file_path}")
        for idx, block in enumerate(result.blocks):
            suggestion = (
                result.suggestions[idx]
                if idx < len(result.suggestions)
                else ""
            )
            click.echo(f"  Conflict #{idx}:")
            click.echo(f"    Ours:   {block.ours!r}")
            click.echo(f"    Theirs: {block.theirs!r}")
            click.echo(f"    AI:     {suggestion!r}")

        if apply or click.confirm(
            f"Apply AI suggestions to {result.file_path}?",
            default=False,
        ):
            try:
                new_content = asyncio.run(
                    svc.apply_conflict_resolution(
                        result.file_path, result.suggestions
                    )
                )
                click.echo(f"  Resolved. ({len(new_content)} chars)")
            except Exception as exc:  # noqa: BLE001
                click.echo(f"  Failed to apply: {exc}", err=True)
