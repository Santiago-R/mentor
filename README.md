# LSN-T3

**LSN** ("lesson") is a lightweight global skill pack for **T3 Code** (and multi-harness CLI agents) designed to fight knowledge debt during AI-assisted development.

Instead of building a custom IDE fork, static lesson files, or background commit daemons, LSN closes the development loop with a single mentoring skill that:
- Helps you build accurate, code-grounded (`file:line`) understanding of the repository you are evolving
- Tracks durable cross-repo competencies and ephemeral repo-specific knowledge in a personal Git-versioned `~/.lsn/` repo (never dirtying target repositories)
- Reconciles lazily against Git commits at the start of each turn—staying silent on no-ops while tracking per-thread drift independently
- Treats the target repository as **strictly read-only**, handing implementation off via a crisp, self-contained specification prompt (and optional `t3_thread_launch`)

See [docs/foundation.md](./docs/foundation.md) for the core principles and [docs/implementation-plan.md](./docs/implementation-plan.md) for the architectural design.

## Installation

Clone this repository and symlink the `lsn` skill into your detected harness skill directories:

```bash
./install.sh --init-home
```

`install.sh` auto-detects installed harness roots under `$HOME` (`~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, `~/.config/opencode/skills`) and symlinks `skills/lsn` into each. Because it uses symlinks, `git pull` updates the skill everywhere immediately.

Useful flags:
- `./install.sh --target ~/.claude/skills` — install to a specific skills directory (repeatable)
- `./install.sh --uninstall` — cleanly remove symlinks pointing to this repository
- `LSN_HOME=/custom/path` — override the default `~/.lsn` state directory

## How It Works

### 1. Unified Personal State (`~/.lsn/`)

All state lives outside your target repositories in a single personal Git repository (`~/.lsn/`):

```text
~/.lsn/
├── competencies.md                 # Tier 1: durable cross-repo technical competencies
└── repos/
    └── <repo-key>/
        ├── graph.md                # Coarse subsystem map + reconciled_head frontmatter
        └── knowledge.md            # Tier 2: repo understanding, open gaps, vision disagreements
```

`<repo-key>` is derived deterministically from the repository's canonical `origin` remote (or `<dirname>--<root-commit>` for local-only repos) using `git rev-parse --git-common-dir`, so main checkouts and linked Git worktrees always share the same state.

### 2. Daily Loop in T3 Code

1. **Open any project in T3 Code (Default Mode)** and invoke `/lsn` (or ask to explore a subsystem, debrief recent commits, or shape a feature).
2. **First turn in a repo:** LSN performs a fast top-level scan (`README.md`/docs + directory layout), seeds `graph.md`, and immediately addresses your question.
3. **Ongoing turns:** `skills/lsn/scripts/lsn-state.sh` compares `HEAD` against both `reconciled_head` (repo state) and the thread's last `HEAD: <short-sha>` footer (thread state). If nothing relevant changed, reconciliation stays completely silent.
4. **Handoff to coding:** When a direction is ready to build, LSN outputs a self-contained specification prompt and offers to launch a dedicated T3 coding thread via `t3_thread_launch` (or lets you copy-paste into whichever model/harness you want).
5. **Debrief:** Once commits land, return to your lesson thread (or start a new one)—LSN picks up the diff lazily on your next turn.

## Testing

Run the automated test suite for `lsn-state.sh` and `install.sh`:

```bash
./tests/test-lsn-state.sh
```
