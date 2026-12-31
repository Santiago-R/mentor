# repopin

Zero-dependency Python library and JSON CLI for stable repository identity and external drift checkpoints.

Identity stays stable across linked Git worktrees, renamed directories, fresh clones, remote URL changes (HTTPS, SSH, or removed remotes), and unrelated-history merges (`--first-parent --max-parents=0`). Pre-Git directories and unborn `git init` repositories use a path-bound `path:<hash12>` ID until commit 1, then graduate to `git:<root12>` and migrate automatically on `record()`.

## Usage

Resolve a repository's identity or check commit drift against an external JSON ledger keyed strictly by `stable_id`:

```python
from pathlib import Path
from repopin import CheckpointStore, identify

ident = identify(".")
print(ident.stable_id)  # "git:a1b2c3d4e5f6" or "path:deadbeef1234"
print(ident.path_key)   # "path:deadbeef1234"

store = CheckpointStore(Path.home() / ".mytool" / "state.json")
status = store.status(".")
print(status.drift.status, status.drift.commits)

result = store.record(".")
if result.migrated_from:
    print(f"Migrated {result.migrated_from} -> {result.stable_id}")
```

The CLI emits JSON to stdout and leaves the target repository untouched:

```bash
repopin id [--repo PATH] [--allow-non-git]
repopin status --state ~/.mytool/state.json [--repo PATH] [--allow-non-git] [--max-dirty N] [--max-commits N]
repopin record --state ~/.mytool/state.json [--repo PATH] [--allow-non-git]
```
