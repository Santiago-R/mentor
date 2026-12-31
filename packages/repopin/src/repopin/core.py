"""Core stdlib-only implementation for repopin."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class RepoPinError(RuntimeError):
    """Base error for repopin operations."""


class NotAGitRepoError(RepoPinError):
    """Raised when a Git repository is required but not found."""


class StateFileError(RepoPinError):
    """Raised when a checkpoint file is unreadable or malformed."""


class GitError(RepoPinError):
    """Raised when git is unavailable, times out, or a checked command fails."""

    def __init__(self, message: str, returncode: int = 1) -> None:
        super().__init__(message)
        self.returncode = returncode


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=f".{path.stem}-",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(data)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def _write_json_atomic(path: Path, data: Any, *, sort_keys: bool = False) -> None:
    payload = (json.dumps(data, indent=2, sort_keys=sort_keys) + "\n").encode("utf-8")
    _write_bytes_atomic(path, payload)


def _run_git(
    args: list[str],
    cwd: Path | str | None = None,
    *,
    check: bool = False,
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
        res = subprocess.run(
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
    if check and res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip() or f"git {' '.join(args)} failed (exit {res.returncode})"
        raise GitError(detail, returncode=res.returncode)
    return res


def _git_out(
    args: list[str],
    cwd: Path | str | None = None,
    *,
    timeout: float = 10.0,
) -> str:
    res = _run_git(args, cwd, timeout=timeout)
    return res.stdout.strip() if res.returncode == 0 else ""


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

    @property
    def path_key(self) -> str:
        return f"path:{self.path_id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "stable_id": self.stable_id,
            "path_key": self.path_key,
            "is_git": self.is_git,
            "toplevel": str(self.toplevel) if self.toplevel is not None else None,
            "canonical_dir": str(self.canonical_dir),
            "root_sha": self.root_sha,
            "root_short": self.root_short,
            "path_id": self.path_id,
        }


@dataclass(frozen=True)
class Drift:
    status: str
    commits: list[str]
    diff_stat: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"status": self.status}
        if self.commits:
            data["commits"] = self.commits
        if self.diff_stat:
            data["diff_stat"] = self.diff_stat
        return data


@dataclass(frozen=True)
class WorktreeStatus:
    head: str
    branch: str
    dirty: bool
    dirty_files: list[str]
    dirty_truncated: int


@dataclass(frozen=True)
class RepoStatus:
    identity: RepoIdentity
    state_file: Path
    recorded: bool
    saved_head: str
    worktree: WorktreeStatus
    drift: Drift
    pending_migration: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.identity.name,
            "stable_id": self.identity.stable_id,
            "path_key": self.identity.path_key,
            "is_git": self.identity.is_git,
            "toplevel": str(self.identity.toplevel) if self.identity.toplevel is not None else None,
            "state_file": str(self.state_file),
            "recorded": self.recorded,
            "branch": self.worktree.branch,
            "head": self.worktree.head,
            "saved_head": self.saved_head,
            "dirty": self.worktree.dirty,
            "dirty_files": self.worktree.dirty_files,
            "dirty_truncated": self.worktree.dirty_truncated,
            "drift": self.drift.to_dict(),
            "pending_migration": self.pending_migration,
        }


@dataclass(frozen=True)
class RecordResult:
    stable_id: str
    path_key: str
    saved_head: str
    migrated_from: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "stable_id": self.stable_id,
            "path_key": self.path_key,
            "saved_head": self.saved_head,
            "migrated_from": self.migrated_from,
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
        root_sha = root_res.stdout.strip().splitlines()[0].strip() if (root_res.returncode == 0 and root_res.stdout.strip()) else ""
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


def worktree_status(path: Path | str | None = None, *, max_dirty: int = 30) -> WorktreeStatus:
    head_full = _git_out(["rev-parse", "--verify", "HEAD"], path)
    branch = _git_out(["symbolic-ref", "--short", "HEAD"], path) or ("(detached)" if head_full else "(unborn)")
    status_res = _run_git(["status", "--porcelain"], path)
    dirty_lines = status_res.stdout.splitlines() if status_res.returncode == 0 else []
    return WorktreeStatus(
        head=head_full,
        branch=branch,
        dirty=bool(dirty_lines),
        dirty_files=dirty_lines[:max_dirty],
        dirty_truncated=max(0, len(dirty_lines) - max_dirty),
    )


def compute_drift(
    path: Path | str | None,
    base_sha: str,
    head_sha: str,
    *,
    max_commits: int = 20,
) -> Drift:
    if not head_sha:
        return Drift(status="none", commits=[])
    base_full = _git_out(["rev-parse", "--verify", f"{base_sha}^{{commit}}"], path) if base_sha else ""
    if base_full == head_sha:
        return Drift(status="none", commits=[])
    if not base_full:
        commits_out = _git_out(["log", "--oneline", "-n", str(max_commits), head_sha], path)
        return Drift(status="changed", commits=commits_out.splitlines() if commits_out else [])

    commits_out = _git_out(
        ["log", "--left-right", "--oneline", "-n", str(max_commits), f"{base_full}...{head_sha}"],
        path,
    )
    diff_res = _run_git(["diff", "--no-ext-diff", "--stat=1000,1000", f"{base_full}..{head_sha}"], path)
    diff_stat = diff_res.stdout.rstrip() if diff_res.returncode == 0 else ""
    return Drift(
        status="changed",
        commits=commits_out.splitlines() if commits_out else [],
        diff_stat=diff_stat,
    )


class CheckpointStore:
    """External JSON checkpoint ledger keyed strictly by immutable stable_id."""

    def __init__(self, state_file: Path | str, *, allow_non_git: bool = False) -> None:
        self.state_file = Path(state_file)
        self.allow_non_git = allow_non_git

    def read_state(self) -> dict[str, str]:
        if not self.state_file.exists():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StateFileError(f"cannot read state file {self.state_file}: {exc}") from exc
        if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
            raise StateFileError(f"state file {self.state_file} must map stable IDs to commit SHA strings.")
        return data

    def status(
        self,
        repo: Path | str | None = None,
        *,
        max_dirty: int = 30,
        max_commits: int = 20,
    ) -> RepoStatus:
        ident = identify(repo, allow_non_git=self.allow_non_git)
        if ident is None:
            raise NotAGitRepoError("not inside a Git repository.")

        state = self.read_state()
        if ident.stable_id in state:
            recorded = True
            saved_head = state[ident.stable_id]
            pending_migration = ""
        elif ident.root_short and ident.path_key in state:
            recorded = True
            saved_head = state[ident.path_key]
            pending_migration = ident.path_key
        else:
            recorded = False
            saved_head = ""
            pending_migration = ""

        wt = (
            worktree_status(ident.toplevel, max_dirty=max_dirty)
            if ident.is_git
            else WorktreeStatus(head="", branch="(none)", dirty=False, dirty_files=[], dirty_truncated=0)
        )
        drift = compute_drift(ident.toplevel, saved_head, wt.head, max_commits=max_commits) if recorded else Drift(status="none", commits=[])
        return RepoStatus(
            identity=ident,
            state_file=self.state_file,
            recorded=recorded,
            saved_head=saved_head,
            worktree=wt,
            drift=drift,
            pending_migration=pending_migration,
        )

    def record(self, repo: Path | str | None = None) -> RecordResult:
        ident = identify(repo, allow_non_git=self.allow_non_git)
        if ident is None:
            raise NotAGitRepoError("not inside a Git repository.")

        state = self.read_state()
        migrated_from = ""
        if ident.root_short and ident.path_key in state:
            state.pop(ident.path_key)
            migrated_from = ident.path_key

        head_full = _git_out(["rev-parse", "--verify", "HEAD"], ident.toplevel) if ident.is_git else ""
        state[ident.stable_id] = head_full
        _write_json_atomic(self.state_file, state, sort_keys=True)
        return RecordResult(
            stable_id=ident.stable_id,
            path_key=ident.path_key,
            saved_head=head_full,
            migrated_from=migrated_from,
        )

    def clear(self, repo: Path | str | None = None) -> bool:
        ident = identify(repo, allow_non_git=self.allow_non_git)
        if ident is None:
            raise NotAGitRepoError("not inside a Git repository.")

        state = self.read_state()
        removed = state.pop(ident.stable_id, None) is not None
        if ident.root_short and state.pop(ident.path_key, None) is not None:
            removed = True
        if removed:
            _write_json_atomic(self.state_file, state, sort_keys=True)
        return removed
