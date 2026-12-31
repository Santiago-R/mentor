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

UNSAFE_NAME_CHARS = set('<>:"/\\|?*')


class RepoPinError(RuntimeError):
    """Base error for repopin operations."""


class NotAGitRepoError(RepoPinError):
    """Raised when a Git repository is required but not found."""


class StateFileError(RepoPinError):
    """Raised when a checkpoint state file is unreadable or malformed."""


class GitError(RepoPinError):
    """Raised when a checked git command fails."""

    def __init__(self, message: str, returncode: int = 1) -> None:
        super().__init__(message)
        self.returncode = returncode


def safe_name(name: str) -> str:
    cleaned = "".join("-" if (c in UNSAFE_NAME_CHARS or ord(c) < 32) else c for c in name)
    return cleaned.strip(" .") or "repo"


def write_bytes_atomic(path: Path, data: bytes) -> None:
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


def write_json_atomic(path: Path, data: Any, *, sort_keys: bool = False) -> None:
    payload = (json.dumps(data, indent=2, sort_keys=sort_keys) + "\n").encode("utf-8")
    write_bytes_atomic(path, payload)


def run_git(
    args: list[str],
    cwd: Path | str | None = None,
    *,
    check: bool = False,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    cmd = ["git", *(["-C", str(cwd)] if cwd is not None else []), *args]
    res = subprocess.run(
        cmd,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if check and res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip() or f"git {' '.join(args)} failed (exit {res.returncode})"
        raise GitError(detail, returncode=res.returncode)
    return res


def git_out(
    args: list[str],
    cwd: Path | str | None = None,
    *,
    timeout: float | None = None,
) -> str:
    res = run_git(args, cwd, timeout=timeout)
    return res.stdout.strip() if res.returncode == 0 else ""


@dataclass(frozen=True)
class RepoIdentity:
    toplevel: Path | None
    canonical_dir: Path
    name: str
    safe_name: str
    root_sha: str
    root_short: str
    path_id: str
    is_git: bool

    @property
    def key(self) -> str:
        return f"{self.safe_name}--{self.root_short}" if self.root_short else f"{self.safe_name}--init-{self.path_id}"

    @property
    def stable_id(self) -> str:
        return f"git:{self.root_short}" if self.root_short else f"path:{self.path_id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "safe_name": self.safe_name,
            "key": self.key,
            "stable_id": self.stable_id,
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
    repo_key: str
    state_file: Path
    artifact_path: Path | None
    has_artifact: bool
    saved_head: str
    worktree: WorktreeStatus
    drift: Drift
    migrate_from: str
    target_key: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_name": self.identity.name,
            "repo_key": self.repo_key,
            "stable_id": self.identity.stable_id,
            "repo_toplevel": str(self.identity.toplevel) if self.identity.toplevel is not None else "",
            "state_file": str(self.state_file),
            "artifact_path": str(self.artifact_path) if self.artifact_path is not None else None,
            "has_artifact": self.has_artifact,
            "branch": self.worktree.branch,
            "head": self.worktree.head,
            "saved_head": self.saved_head,
            "dirty": self.worktree.dirty,
            "dirty_files": self.worktree.dirty_files,
            "dirty_truncated": self.worktree.dirty_truncated,
            "drift": self.drift.to_dict(),
        }


@dataclass(frozen=True)
class RecordResult:
    repo_key: str
    artifact_path: Path | None
    saved_head: str
    migrated_from: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_key": self.repo_key,
            "artifact_path": str(self.artifact_path) if self.artifact_path is not None else None,
            "saved_head": self.saved_head,
            "migrated_from": self.migrated_from,
        }


def identify(path: Path | str | None = None, *, allow_non_git: bool = False) -> RepoIdentity | None:
    try:
        rev = run_git(["rev-parse", "--show-toplevel", "--git-common-dir"], path, timeout=5)
        lines = rev.stdout.splitlines() if rev.returncode == 0 else []
        if len(lines) >= 2 and lines[0].strip():
            toplevel = Path(lines[0].strip())
            common = Path(lines[1].strip())
            if not common.is_absolute():
                common = (Path(path) if path is not None else Path.cwd()) / common
            common = common.resolve()
            canonical_dir = common.parent if common.name == ".git" else common
            repo_name = canonical_dir.name if common.name == ".git" else canonical_dir.name.removesuffix(".git")
            roots = sorted(
                ln.strip()
                for ln in git_out(["rev-list", "--max-parents=0", "HEAD"], path, timeout=5).splitlines()
                if ln.strip()
            )
            root_sha = roots[0] if roots else ""
            path_id = hashlib.sha256(str(canonical_dir).encode("utf-8")).hexdigest()[:8]
            return RepoIdentity(
                toplevel=toplevel,
                canonical_dir=canonical_dir,
                name=repo_name,
                safe_name=safe_name(repo_name),
                root_sha=root_sha,
                root_short=root_sha[:8],
                path_id=path_id,
                is_git=True,
            )
    except (OSError, subprocess.SubprocessError):
        pass

    if not allow_non_git:
        return None
    resolved = Path(path if path is not None else Path.cwd()).resolve()
    path_id = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:8]
    return RepoIdentity(
        toplevel=None,
        canonical_dir=resolved,
        name=resolved.name,
        safe_name=safe_name(resolved.name),
        root_sha="",
        root_short="",
        path_id=path_id,
        is_git=False,
    )


def worktree_status(path: Path | str | None = None, *, max_dirty: int = 30) -> WorktreeStatus:
    head_full = git_out(["rev-parse", "--verify", "HEAD"], path)
    branch = git_out(["symbolic-ref", "--short", "HEAD"], path) or ("(detached)" if head_full else "(unborn)")
    status_res = run_git(["status", "--porcelain"], path)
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
    base_full = git_out(["rev-parse", "--verify", f"{base_sha}^{{commit}}"], path) if base_sha else ""
    if base_full == head_sha:
        return Drift(status="none", commits=[])
    if not base_full:
        commits_out = git_out(["log", "--oneline", "-n", str(max_commits), head_sha], path)
        return Drift(status="changed", commits=commits_out.splitlines() if commits_out else [])

    commits_out = git_out(["log", "--left-right", "--oneline", "-n", str(max_commits), f"{base_full}...{head_sha}"], path)
    diff_res = run_git(["diff", "--stat=1000,1000", f"{base_full}..{head_sha}"], path)
    diff_stat = diff_res.stdout.rstrip() if diff_res.returncode == 0 else ""
    return Drift(
        status="changed",
        commits=commits_out.splitlines() if commits_out else [],
        diff_stat=diff_stat,
    )


class CheckpointStore:
    """External JSON checkpoint ledger with optional per-repo sidecar artifacts."""

    def __init__(
        self,
        state_file: Path | str,
        *,
        artifacts_dir: Path | str | None = None,
        artifact_suffix: str = ".md",
        allow_non_git: bool = False,
    ) -> None:
        self.state_file = Path(state_file)
        self.artifacts_dir = Path(artifacts_dir) if artifacts_dir is not None else None
        self.artifact_suffix = artifact_suffix
        self.allow_non_git = allow_non_git

    def read_state(self) -> dict[str, str]:
        if not self.state_file.exists():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StateFileError(f"cannot read state file {self.state_file}: {exc}") from exc
        if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
            raise StateFileError(f"state file {self.state_file} must map repo keys to commit SHA strings.")
        return data

    def _resolve_key(self, ident: RepoIdentity, state: dict[str, str]) -> tuple[str, str, str]:
        target_key = ident.key
        migrate_from = ""
        if ident.root_short:
            suffix = f"--{ident.root_short}"
            init_suffix = f"--init-{ident.path_id}"
            art_dir = self.artifacts_dir
            ext = self.artifact_suffix
            matching_files = (
                sorted(art_dir.glob(f"*{suffix}{ext}")) if (art_dir is not None and art_dir.is_dir()) else []
            )
            matching_state = sorted(k for k in state if k.endswith(suffix))
            init_files = (
                sorted(art_dir.glob(f"*{init_suffix}{ext}")) if (art_dir is not None and art_dir.is_dir()) else []
            )
            init_state = sorted(k for k in state if k.endswith(init_suffix))
            if matching_files:
                repo_key = matching_files[0].name.removesuffix(ext)
            elif matching_state:
                repo_key = matching_state[0]
            elif init_files:
                repo_key = init_files[0].name.removesuffix(ext)
                migrate_from = repo_key
            elif init_state:
                repo_key = init_state[0]
                migrate_from = repo_key
            else:
                repo_key = target_key
        else:
            repo_key = target_key
        return repo_key, migrate_from, target_key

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
        repo_key, migrate_from, target_key = self._resolve_key(ident, state)
        artifact_path = (
            self.artifacts_dir / f"{repo_key}{self.artifact_suffix}"
            if self.artifacts_dir is not None
            else None
        )
        has_artifact = bool(artifact_path is not None and artifact_path.is_file())
        saved_head = state.get(repo_key, "")
        wt = (
            worktree_status(repo, max_dirty=max_dirty)
            if ident.is_git
            else WorktreeStatus(head="", branch="(none)", dirty=False, dirty_files=[], dirty_truncated=0)
        )
        should_diff = has_artifact if self.artifacts_dir is not None else bool(saved_head)
        drift = (
            compute_drift(repo, saved_head, wt.head, max_commits=max_commits)
            if should_diff
            else Drift(status="none", commits=[])
        )
        return RepoStatus(
            identity=ident,
            repo_key=repo_key,
            state_file=self.state_file,
            artifact_path=artifact_path,
            has_artifact=has_artifact,
            saved_head=saved_head,
            worktree=wt,
            drift=drift,
            migrate_from=migrate_from,
            target_key=target_key,
        )

    def record(self, repo: Path | str | None = None, *, require_artifact: bool = False) -> RecordResult:
        ident = identify(repo, allow_non_git=self.allow_non_git)
        if ident is None:
            raise NotAGitRepoError("not inside a Git repository.")

        state = self.read_state()
        repo_key, migrate_from, target_key = self._resolve_key(ident, state)
        migrated_from = ""

        if migrate_from and migrate_from != target_key:
            migrated_from = migrate_from
            if self.artifacts_dir is not None:
                old_file = self.artifacts_dir / f"{migrate_from}{self.artifact_suffix}"
                new_file = self.artifacts_dir / f"{target_key}{self.artifact_suffix}"
                if old_file.is_file() and not new_file.exists():
                    old_file.rename(new_file)
                artifact_path: Path | None = new_file
            else:
                artifact_path = None
            state.pop(migrate_from, None)
            repo_key = target_key
        else:
            artifact_path = (
                self.artifacts_dir / f"{repo_key}{self.artifact_suffix}"
                if self.artifacts_dir is not None
                else None
            )

        head_full = git_out(["rev-parse", "--verify", "HEAD"], repo) if ident.is_git else ""
        if require_artifact and self.artifacts_dir is not None and (artifact_path is None or not artifact_path.is_file()):
            state.pop(repo_key, None)
            saved_head = ""
        else:
            state[repo_key] = head_full
            saved_head = head_full

        write_json_atomic(self.state_file, state, sort_keys=True)
        return RecordResult(
            repo_key=repo_key,
            artifact_path=artifact_path,
            saved_head=saved_head,
            migrated_from=migrated_from,
        )
