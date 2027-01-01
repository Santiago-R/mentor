"""Core stdlib-only implementation for repopin."""

from __future__ import annotations

import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class RepoPinError(RuntimeError):
    """Base error for repopin operations."""


class GitError(RepoPinError):
    """Raised when git is unavailable or times out."""


def _run_git(
    args: list[str],
    cwd: Path | str | None = None,
    *,
    timeout: float = 10.0,
) -> subprocess.CompletedProcess[str]:
    cwd_path = Path(cwd).expanduser() if cwd is not None else None
    cmd = [
        "git",
        "-c",
        "color.ui=never",
        "-c",
        "core.quotepath=false",
        *(["-C", str(cwd_path)] if cwd_path is not None else []),
        *args,
    ]
    try:
        return subprocess.run(
            cmd,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitError("git executable not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git {' '.join(args)} timed out after {timeout}s") from exc


def _path_digest(path: Path) -> str:
    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class RepoIdentity:
    toplevel: Path | None
    canonical_dir: Path
    name: str
    root_sha: str
    root_short: str
    path_id: str
    is_git: bool

    @property
    def stable_id(self) -> str:
        return f"git:{self.root_short}" if self.root_short else f"path:{self.path_id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "stable_id": self.stable_id,
            "is_git": self.is_git,
            "toplevel": str(self.toplevel) if self.toplevel is not None else None,
            "canonical_dir": str(self.canonical_dir),
            "root_sha": self.root_sha,
            "root_short": self.root_short,
            "path_id": self.path_id,
        }


def identify(path: Path | str | None = None, *, allow_non_git: bool = False) -> RepoIdentity | None:
    target = Path(path).expanduser() if path is not None else Path.cwd()
    if not target.exists():
        raise RepoPinError(f"path does not exist: {target}")
    if not target.is_dir():
        raise RepoPinError(f"path is not a directory: {target}")

    rev = _run_git(
        ["rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"],
        target,
        timeout=5.0,
    )
    lines = [ln.strip() for ln in rev.stdout.splitlines() if ln.strip()] if rev.returncode == 0 else []
    if len(lines) >= 2:
        toplevel = Path(lines[0])
        common = Path(lines[1]).resolve()
        canonical_dir = common.parent if common.name == ".git" else common
        repo_name = (canonical_dir.name if common.name == ".git" else canonical_dir.name.removesuffix(".git")) or "repo"
        root_res = _run_git(["rev-list", "--first-parent", "--max-parents=0", "HEAD"], target, timeout=5.0)
        root_sha = (
            root_res.stdout.strip().splitlines()[0].strip()
            if (root_res.returncode == 0 and root_res.stdout.strip())
            else ""
        )
        return RepoIdentity(
            toplevel=toplevel,
            canonical_dir=canonical_dir,
            name=repo_name,
            root_sha=root_sha,
            root_short=root_sha[:12],
            path_id=_path_digest(canonical_dir),
            is_git=True,
        )

    if not allow_non_git:
        return None
    resolved = target.resolve()
    return RepoIdentity(
        toplevel=None,
        canonical_dir=resolved,
        name=resolved.name or "repo",
        root_sha="",
        root_short="",
        path_id=_path_digest(resolved),
        is_git=False,
    )
