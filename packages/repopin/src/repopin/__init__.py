"""Worktree-, rename-, and pre-Git-safe repository identity and drift checkpoints."""

from repopin.core import (
    CheckpointStore,
    Drift,
    GitError,
    NotAGitRepoError,
    RecordResult,
    RepoIdentity,
    RepoPinError,
    RepoStatus,
    StateFileError,
    WorktreeStatus,
    compute_drift,
    identify,
    worktree_status,
)

__all__ = [
    "CheckpointStore",
    "Drift",
    "GitError",
    "NotAGitRepoError",
    "RecordResult",
    "RepoIdentity",
    "RepoPinError",
    "RepoStatus",
    "StateFileError",
    "WorktreeStatus",
    "compute_drift",
    "identify",
    "worktree_status",
]
