# repopin

Zero-dependency Python library and JSON CLI for stable repository identity.

Identity stays stable across linked Git worktrees, renamed directories, fresh clones, remote URL changes (HTTPS, SSH, or removed remotes), and unrelated-history merges (`--first-parent --max-parents=0`). Pre-Git directories (with `--allow-non-git`) and unborn `git init` repositories fall back to a path-bound `path:<hash12>` ID until commit 1.

## Usage

```python
from repopin import identify

ident = identify(".")
print(ident.stable_id)   # "git:a1b2c3d4e5f6" or "path:deadbeef1234"
print(ident.root_short)  # "a1b2c3d4e5f6" or ""
print(ident.name)        # canonical repository directory name
```

The CLI emits JSON to stdout and leaves the target repository untouched:

```bash
repopin [--repo PATH] [--allow-non-git]
```
