# repopin

Zero-dependency Python library and JSON CLI for stable repository identity and external drift checkpoints.

Identity stays stable across linked Git worktrees, renamed directories, fresh clones, and remote URL changes (HTTPS, SSH, or removed remotes). Pre-Git directories and unborn `git init` repositories use a path-based identity until commit 1, then migrate to the root-commit key automatically.

## Usage

Resolve a repository's identity or check commit drift against an external state file:

```python
from pathlib import Path
from repopin import CheckpointStore, identify

ident = identify(".")
print(ident.key)        # "my-app--a1b2c3d4" or "my-app--init-deadbeef"
print(ident.stable_id)  # "git:a1b2c3d4" or "path:deadbeef"

store = CheckpointStore(Path.home() / ".mytool" / "state.json")
status = store.status(".")
print(status.drift.status, status.drift.commits)

store.record(".")
```

Pass `artifacts_dir=..., artifact_suffix=".md"` to `CheckpointStore` when managing sidecar files per repository alongside the checkpoint ledger.

The CLI emits JSON to stdout and leaves the target repository untouched:

```bash
repopin id [--repo PATH] [--allow-non-git]
repopin status --state ~/.mytool/state.json [--repo PATH] [--artifacts-dir DIR]
repopin record --state ~/.mytool/state.json [--repo PATH] [--artifacts-dir DIR] [--require-artifact]
```
