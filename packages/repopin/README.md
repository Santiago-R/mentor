# repopin

Zero-dependency Python library and JSON CLI for stable repository identity and external commit drift checkpoints across:

- linked Git worktrees
- folder renames and re-clones
- remote URL switches (HTTPS / SSH / removed remotes)
- pre-Git directories and unborn `git init` repos (seamless graduation on commit 1)

## Python API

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

Pass `artifacts_dir=..., artifact_suffix=".md"` to `CheckpointStore` when managing per-repository sidecar files alongside the checkpoint ledger.

## CLI

```bash
repopin id [--repo PATH] [--allow-non-git]
repopin status --state ~/.mytool/state.json [--repo PATH] [--artifacts-dir DIR]
repopin record --state ~/.mytool/state.json [--repo PATH] [--artifacts-dir DIR] [--require-artifact]
```

All commands emit JSON to stdout and leave the target repository untouched.
