# repopin

Get a stable JSON identity for any Git repository. The ID stays the same across renames, clones, worktrees, remote changes, and merges. Pass `--allow-non-git` to fall back to a path ID for plain directories.

```bash
repopin --repo .
```

```python
from repopin import identify

ident = identify(".")
print(ident.stable_id)   # "git:a1b2c3d4e5f6"
print(ident.root_short)  # "a1b2c3d4e5f6"
print(ident.name)        # repository directory name
```

Install from this repository with [`uv`](https://docs.astral.sh/uv/):

```bash
uv tool install --editable ./packages/repopin
uv add --editable ./packages/repopin
```
