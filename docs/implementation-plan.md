# LSN-T3 Implementation Plan

This document captures the finalized architecture and implementation plan for **LSN-T3**, derived from [foundation.md](./foundation.md) and design review.

## Architectural Decisions

1. **Delivery & Packaging:** Global installable skill pack (`skills/lsn/`) with a lightweight multi-harness symlink installer (`install.sh`). No standalone CLI.
2. **Interaction Mode & Read-Only Boundary:** Runs in **Default Mode** with a single fluid mentoring posture driven by the user's request/mission (rather than overloading harness Plan Mode, which restricts writes and injects competing implementation-planning prompts). The mentor treats the target repository as **strictly read-only** and writes only to `~/.lsn/`.
3. **Unified User-Level State (`~/.lsn/`):** All LSN state lives in a single user-level Git repository (`LSN_HOME`, defaulting to `~/.lsn/`):
   - `~/.lsn/competencies.md` — Tier 1 cross-repo technical competencies.
   - `~/.lsn/repos/<repo-key>/graph.md` — Coarse subsystem/capability map + YAML frontmatter (`repo_key`, `repo_name`, `remote`, `reconciled_head`, `branch`, `updated_at`).
   - `~/.lsn/repos/<repo-key>/knowledge.md` — Tier 2 repo-specific understanding, open questions/gaps, and vision disagreements.
   - Auto-commits updates inside `~/.lsn/` when `~/.lsn/.git` exists. Keeping state outside target repos prevents dirty working trees, avoids the committed-HEAD paradox, keeps personal notes out of shared repos, and works consistently across Git worktrees.
4. **Lazy Pull-Based Reconciliation + Multi-Thread Drift Tracking:** No `post-commit` git hooks or webhook daemons.
   - At the start of each LSN turn, `scripts/lsn-state.sh status [thread-head]` checks both repo-level drift (`reconciled_head..HEAD`) and thread-level drift (`thread-head..HEAD`).
   - Each mentor reply ends with a minimal `HEAD: <short-sha>` footer (appending `(dirty)` when uncommitted changes exist in the target repo) so concurrent lesson threads on different subsystems independently detect commits relevant to *their* conversation without a separate thread registry.
   - Completely silent on no-ops.
5. **Bootstrap & Knowledge Update Discipline:**
   - **Cold start:** Fast just-in-time top-level scan (`README.md`/docs + directory layout) to seed `graph.md`, immediately addressing the user's question in the same turn.
   - **Knowledge writes:** Sparse and evidence-based—record genuine signals (user applies/explains a concept, flags a gap, or registers a vision disagreement) rather than writing transcript summaries every turn or running quiz checks.
6. **Implementation Handoff:** When a development direction is co-shaped and ready, the mentor produces a crisp, self-contained specification prompt and offers to launch a separate T3 coding thread via `t3_thread_launch` (or let the user copy-paste into any harness/model).

## Repository Layout

```text
LSN-T3/
├── README.md                           # Overview, setup, and T3 Code workflow
├── install.sh                          # Symlink installer for global harness skill dirs
├── docs/
│   ├── foundation.md                   # Updated core philosophy & architecture
│   └── implementation-plan.md          # This implementation plan
├── skills/
│   └── lsn/
│       ├── SKILL.md                    # Concise core mentoring & reconciliation procedure
│       ├── scripts/
│       │   └── lsn-state.sh            # Deterministic repo-key, drift status, and ~/.lsn/ commit helper
│       └── references/
│           ├── state-format.md         # File templates & sparse-update rules for ~/.lsn/
│           └── handoff.md              # Specification prompt template & t3_thread_launch guidance
└── tests/
    └── test-lsn-state.sh               # Automated verification suite for lsn-state.sh & install.sh
```

## Implementation Steps

### 1. Documentation & Architecture Alignment
- Move `foundation.md` into `docs/foundation.md` and update it to reflect the finalized architecture.
- Document this plan in `docs/implementation-plan.md`.

### 2. Deterministic State Helper (`skills/lsn/scripts/lsn-state.sh`)
Zero-dependency bash helper (`git` + POSIX/standard coreutils) exposing three subcommands:
- `status [thread-head]` — Resolves canonical repo identity across worktrees (`git rev-parse --git-common-dir`), derives a deterministic `<repo-key>` (normalized `origin` remote slug, falling back to `<dirname>--<root-commit-short>` or `<dirname>--unborn`), reads `reconciled_head` from `graph.md`, detects dirty working tree state, and reports both `REPO_DRIFT` and optional `THREAD_DRIFT` (`none`, `behind`, `diverged`, `unborn`, `uninitialized`) along with compact `--stat` summaries.
- `init` — Ensures `$LSN_HOME` exists (initializing Git in `$LSN_HOME` if absent), seeds `competencies.md`, and creates `$LSN_HOME/repos/<repo-key>/`.
- `commit [message]` — Stages and commits changes inside `$LSN_HOME` when `$LSN_HOME/.git` exists, leaving the target repo completely untouched.

### 3. Skill & Progressive-Disclosure References (`skills/lsn/`)
- `references/state-format.md`: Templates and conventions for `competencies.md`, `graph.md`, and `knowledge.md`, plus sparse-write discipline and vision-disagreement recording.
- `references/handoff.md`: Self-contained implementation spec format and T3 Code `t3_thread_launch` invocation guidance (respecting user harness/model and worktree choice).
- `SKILL.md`: Concise turn lifecycle referencing `scripts/lsn-state.sh` and `references/` only when needed.

### 4. Installer & Top-Level Docs (`install.sh`, `README.md`)
- `install.sh`: Idempotent symlink installer supporting `~/.agents/skills/lsn`, `~/.claude/skills/lsn`, `~/.codex/skills/lsn`, `~/.gemini/config/skills/lsn`, and `~/.gemini/skills/lsn` (auto-detecting existing harness roots or accepting `--target <dir>`), plus `--init-home` and `--uninstall`.
- `README.md`: Concise, code-first guide to installing, initializing `~/.lsn/`, and using LSN in T3 Code.

### 5. Verification (`tests/test-lsn-state.sh`)
Automated end-to-end tests in isolated temp directories covering:
- Remote URL normalization (HTTPS, SSH, trailing `.git`) and local-only repo fallback
- Identical `<repo-key>` resolution from both a main checkout and a linked `git worktree`
- Unborn repo (0 commits), clean no-op reconciliation, forward commits, dirty working tree detection, rebased/unreachable `reconciled_head` handling, and independent concurrent `thread-head` drift detection
- `~/.lsn/` auto-commit isolation (confirming target repo `git status` stays clean)
- `install.sh` idempotent install, `--init-home`, and `--uninstall`
