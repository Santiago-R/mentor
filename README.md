# LSN-T3

This portable global skill pack fights knowledge debt during AI-assisted development. It pairs a harness-agnostic mentoring core with per-harness references under `skills/lsn/references/harnesses/`. In T3 Code, the skill uses interactive HTML visuals, clickable file-viewer links, and the shared browser.

The mentoring skill closes the development loop across your projects:
- Builds understanding of your repository grounded in live code (`file:line`).
- Tracks durable cross-repo skills and ephemeral repo knowledge in a personal Git-versioned `~/.lsn/` directory outside target repositories.
- Reconciles lazily against Git commits on turn 1, after handoffs or compaction, or when new commits exist, staying silent on no-ops while tracking per-thread drift independently.
- Keeps the target repository read-only and hands implementation off via a self-contained specification prompt to your harness's coding subagent (or a fenced prompt fallback).

See [docs/foundation.md](./docs/foundation.md) for the core principles and design rationale behind the mentoring workflow.

## Installation

Clone this repository and symlink the `lsn` skill into your detected harness directories:

```bash
./install.sh --init-home
```

`install.sh` auto-detects installed harness roots under `$HOME` (`~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, `~/.config/opencode/skills`, `~/.pi/agent/skills`, `~/.cursor/skills`) and symlinks `skills/lsn` into each. Because it uses symlinks, `git pull` updates the skill everywhere at once.

Useful flags:
- `./install.sh --target ~/.claude/skills`: install to a specific skills directory (repeatable).
- `./install.sh --uninstall`: remove symlinks pointing to this repository.
- `LSN_HOME=/custom/path`: override the default `~/.lsn` state directory.

## How It Works

All state lives outside your target repositories in a single personal Git repository (`~/.lsn/`):

```text
~/.lsn/
├── competencies.md                 # Tier 1: durable cross-repo technical competencies
└── repos/
    └── <repo-key>/
        ├── graph.md                # Coarse subsystem map + reconciled_head frontmatter
        └── knowledge.md            # Tier 2: repo understanding, open gaps, vision disagreements
```

`lsn-state.sh` derives `<repo-key>` from the repository's canonical `origin` remote (or `<dirname>--<root-commit>` for local-only repositories) using `git rev-parse --git-common-dir`. Main checkouts and linked Git worktrees share the same state.

1. Open any project in your harness and invoke `/lsn` to explore a subsystem, debrief recent commits, or specify a feature. In T3 Code, LSN loads `references/harnesses/t3-code.md` on turn 1 for HTML visuals, inline media, clickable links, and browser preview. Other harnesses load their reference lazily at handoff.
2. On the first turn in a repo, LSN scans `README.md`, docs, and directory layout, seeds `graph.md`, and answers your question immediately.
3. On later turns when commits may exist, `skills/lsn/scripts/lsn-state.sh` compares `HEAD` against `reconciled_head` and this thread's last `HEAD_SHORT`. Reconciliation stays silent when nothing relevant changed.
4. When a change is ready to build, LSN passes a self-contained specification prompt to your active coding subagent and leaves edits uncommitted. It falls back to a fenced prompt in chat when no coding subagent exists or when requested.
5. After a delegated implementation finishes, LSN inspects the uncommitted `git diff` and guides a concise debrief before you commit. If you committed externally, LSN picks up the new commits lazily on your next turn.

## Testing

Run the automated test suite for `lsn-state.sh` and `install.sh` against isolated temporary repositories:

```bash
./tests/test-lsn-state.sh
```
