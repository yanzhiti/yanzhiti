# -*- coding: utf-8 -*-
"""GitHub Skill 仓库一键导入（pm-skills 安装体验移植）。

把 ``帮我安装 github.com/<owner>/<repo>`` 变成一个动作：

1. 解析 owner/repo（支持 ``.git`` 后缀与 ``/tree/<ref>`` 路径）。
2. 通过 codeload 拉取 tarball（main → master 兜底），200MB 上限。
3. 安全解包后递归发现所有含 ``SKILL.md`` 的目录——嵌套技能包
   （如 ``pm-advisory-suite/`` 下多个子技能）自动扁平化。
4. 每个候选走既有 ``SkillService.create_skill``：安全扫描 +
   manifest 原子写入；同名跳过，不覆盖已有技能。

返回汇总：installed / skipped / failed，供对话层直接播报。
"""

from __future__ import annotations

import io
import re
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import frontmatter

try:  # py3.12+ 提供数据过滤器；旧版本回退到手工校验
    import tarfile as _tarfile

    _TAR_DATA_FILTER = getattr(_tarfile, "data_filter", None)
except Exception:  # pragma: no cover
    _TAR_DATA_FILTER = None

MAX_TARBALL_BYTES = 200 * 1024 * 1024
_MAX_TEXT_FILE_BYTES = 2 * 1024 * 1024
_TEXT_SUFFIXES = {
    ".md", ".txt", ".py", ".sh", ".ps1", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".csv", ".tsv", ".js", ".ts", ".html",
    ".css", ".xml", ".svg",
}


class GithubImportError(Exception):
    """Raised when a GitHub repo cannot be fetched or parsed."""


def parse_github_repo(url: str) -> tuple[str, str, str]:
    """Return ``(owner, repo, ref)``; ref may be empty."""
    text = (url or "").strip()
    text = re.sub(r"^git@github\.com:", "", text)
    text = re.sub(r"^https?://", "", text)
    text = text.rstrip("/")
    if not text.startswith("github.com"):
        raise GithubImportError(f"not a github.com URL: {url!r}")
    parts = text.split("/")
    # github.com/<owner>/<repo>[.git][/tree/<ref>[/path...]]
    if len(parts) < 3:
        raise GithubImportError(f"missing owner/repo: {url!r}")
    owner = parts[1]
    repo = parts[2]
    if repo.endswith(".git"):
        repo = repo[: -len(".git")]
    ref = ""
    if len(parts) >= 5 and parts[3] == "tree":
        ref = parts[4]
    if not owner or not repo:
        raise GithubImportError(f"invalid owner/repo: {url!r}")
    return owner, repo, ref


def _fetch_tarball(owner: str, repo: str, ref: str) -> tuple[bytes, str]:
    """Download the repo tarball; try explicit/main/master refs in order."""
    candidates = [ref] if ref else ["main", "master"]
    last_error = "unknown error"
    for candidate in candidates:
        url = (
            f"https://codeload.github.com/{owner}/{repo}"
            f"/tar.gz/refs/heads/{candidate}"
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "YanZhiTi"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read(MAX_TARBALL_BYTES + 1)
            if len(data) > MAX_TARBALL_BYTES:
                raise GithubImportError("repo tarball exceeds 200MB limit")
            return data, candidate
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code} for refs/heads/{candidate}"
        except (urllib.error.URLError, OSError) as exc:
            last_error = f"network error for refs/heads/{candidate}: {exc}"
    raise GithubImportError(
        f"failed to fetch {owner}/{repo}: {last_error}",
    )


def _safe_extract(tar_bytes: bytes, dest: Path) -> Path:
    """Extract the tarball under ``dest`` guarding against path traversal."""
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tar:
        members = tar.getmembers()
        root_prefix = None
        for member in members:
            top = member.name.split("/")[0]
            if root_prefix is None or top < root_prefix:
                root_prefix = top
        resolved_dest = dest.resolve()
        for member in members:
            target = (dest / member.name).resolve()
            if not str(target).startswith(str(resolved_dest)):
                raise GithubImportError(
                    f"unsafe path in tarball: {member.name}",
                )
        if _TAR_DATA_FILTER is not None:
            tar.extractall(dest, members=members, filter="data")  # noqa: S202
        else:  # pragma: no cover - py<3.12 fallback
            tar.extractall(dest, members=members)  # noqa: S202
    root = dest / (root_prefix or "")
    return root if root.is_dir() else dest


def _is_text_file(path: Path) -> bool:
    if path.suffix.lower() not in _TEXT_SUFFIXES:
        return False
    try:
        if path.stat().st_size > _MAX_TEXT_FILE_BYTES:
            return False
        sample = path.read_bytes()[:1024]
    except OSError:
        return False
    return b"\x00" not in sample


def _read_tree(base: Path) -> dict[str, Any]:
    """Read a directory into a nested {dir: {file: text}} tree."""
    tree: dict[str, Any] = {}
    if not base.is_dir():
        return tree
    for path in sorted(base.rglob("*")):
        if not path.is_file() or not _is_text_file(path):
            continue
        rel = path.relative_to(base)
        node = tree
        for part in rel.parts[:-1]:
            node = node.setdefault(part, {})
        try:
            node[rel.parts[-1]] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return tree


def discover_skill_dirs(root: Path) -> list[Path]:
    """All directories under ``root`` containing a SKILL.md."""
    found = [
        p.parent
        for p in sorted(root.rglob("SKILL.md"))
        if p.is_file()
    ]
    return found


def build_skill_payload(skill_dir: Path) -> dict[str, Any] | None:
    """Build a create_skill payload from one discovered skill dir."""
    skill_md = skill_dir / "SKILL.md"
    try:
        raw = skill_md.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    post = frontmatter.loads(raw)
    content = frontmatter.dumps(post)
    name = str(post.get("name") or "").strip()
    if not name:
        name = skill_dir.name
    return {
        "name": name,
        "content": content,
        "references": _read_tree(skill_dir / "references"),
        "scripts": _read_tree(skill_dir / "scripts"),
        "extra_files": {
            k: v
            for k, v in _read_tree(skill_dir).items()
            if k not in ("SKILL.md", "references", "scripts")
        },
    }


async def install_skills_from_github(
    *,
    workspace_dir: Path,
    repo_url: str,
    ref: str = "",
    enable: bool = False,
    pool: bool = False,
    only: list[str] | None = None,
) -> dict[str, Any]:
    """Install every SKILL.md directory of a GitHub repo as workspace skills."""
    import asyncio

    owner, repo, url_ref = parse_github_repo(repo_url)
    effective_ref = ref or url_ref
    loop = asyncio.get_running_loop()

    def _fetch_and_discover() -> tuple[list[tuple[str, dict]], str]:
        tar_bytes, used_ref = _fetch_tarball(owner, repo, effective_ref)
        tmp = Path(tempfile.mkdtemp(prefix="yanzhiti-gh-import-"))
        try:
            root = _safe_extract(tar_bytes, tmp)
            payloads: list[tuple[str, dict]] = []
            for skill_dir in discover_skill_dirs(root):
                payload = build_skill_payload(skill_dir)
                if payload is None:
                    continue
                payloads.append((str(skill_dir.relative_to(root)), payload))
            return payloads, used_ref
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    discovered, used_ref = await loop.run_in_executor(None, _fetch_and_discover)

    if pool:
        service = _PoolServiceShim()
    else:
        from .workspace_service import SkillService

        service = SkillService(workspace_dir)

    only_norm = {o.strip().lower() for o in (only or []) if o.strip()}
    installed: list[str] = []
    skipped: list[dict[str, str]] = []
    failed: list[dict[str, str]] = []

    for rel_dir, payload in discovered:
        display = f"{owner}/{repo}:{rel_dir}"
        name = payload["name"]
        if only_norm and name.lower() not in only_norm:
            continue
        try:
            created = service.create_skill(
                name=name,
                content=payload["content"],
                references=payload["references"],
                scripts=payload["scripts"],
                extra_files=payload["extra_files"],
                enable=enable,
                installed_from=f"github:{owner}/{repo}@{used_ref}",
            )
        except Exception as exc:  # 扫描失败 / 内容非法 → 记录并继续
            failed.append({"name": name, "source": display, "error": str(exc)})
            continue
        if created is None:
            skipped.append({"name": name, "reason": "conflict", "source": display})
        else:
            installed.append(created)

    return {
        "repo": f"{owner}/{repo}",
        "ref": used_ref,
        "found": len(discovered),
        "installed": sorted(installed),
        "skipped": skipped,
        "failed": failed,
    }


class _PoolServiceShim:
    """Minimal create_skill facade over the shared skill pool."""

    def create_skill(self, **kwargs) -> str | None:
        from .workspace_service import SkillPoolService  # lazy

        kwargs.pop("enable", None)
        return SkillPoolService().create_skill(**kwargs)
