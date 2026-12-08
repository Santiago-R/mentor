# LSN-T3

**LSN** is a lightweight, portable global skill pack designed to fight knowledge debt during AI-assisted development—with a harness-agnostic mentoring core and dedicated per-harness references under `skills/lsn/references/harnesses/` (including rich interactive HTML visuals, clickable file-viewer links, and shared dev-server browser exploration in **T3 Code**).

LSN closes the development loop with a single mentoring skill that:
- Helps you build understanding of the repository you are evolving, grounded in live code (`file:line`)
- Tracks durable cross-repo competencies and ephemeral repo-specific knowledge in a personal Git-versioned `~/.lsn/` repo (never dirtying target repositories)
- Reconciles lazily against Git commits when repo state may have shifted (turn 1, after handoffs/compaction, or when commits may have landed)—staying silent on no-ops while tracking per-thread drift independently
- Treats the target repository as read-only, handing implementation off via a self-contained specification prompt to your active harness's native coding subagent (e.g., async `delegate_task` or opt-in `t3_thread_launch` in T3 Code, native coding subagents in Claude Code, Codex, Gemini/Antigravity, OpenCode, Pi, and Cursor, or a copy-pasteable fenced prompt fallback)

See [docs/foundation.md](./docs/foundation.md) for the core principles.

## Installation

Clone this repository and symlink the `lsn` skill into your detected harness skill directories:

```bash
./install.sh --init-home
```

`install.sh` auto-detects installed harness roots under `$HOME` (`~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, `~/.config/opencode/skills`, `~/.pi/agent/skills`, `~/.cursor/skills`) and symlinks `skills/lsn` into each. Because it uses symlinks, `git pull` updates the skill everywhere immediately.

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

### 2. Daily Loop

1. **Open any project in your harness (e.g., T3 Code, Claude Code, Codex, Gemini/Antigravity, OpenCode, Pi, or Cursor)** and invoke `/lsn` (or ask to explore a subsystem, debrief recent commits, or shape a feature). In T3 Code, LSN loads `references/harnesses/t3-code.md` on turn 1 to unlock interactive HTML visuals, inline media, clickable file-viewer links, and shared dev-server browser preview; other harnesses stay lean and load their reference lazily at handoff.
2. **First turn in a repo:** LSN performs a fast top-level scan (`README.md`/docs + directory layout), seeds `graph.md`, and immediately addresses your question.
3. **Ongoing turns:** Whenever commits may have landed (after handoffs, compaction, or external edits—skipped on immediate back-to-back follow-ups), `skills/lsn/scripts/lsn-state.sh` compares `HEAD` against both `reconciled_head` (repo state) and the last `HEAD_SHORT` from this thread's prior `lsn-state.sh status` output in context (thread state, falling back cleanly to repo-level `reconciled_head` if earlier tool outputs were compacted). If nothing relevant changed, reconciliation stays completely silent.
4. **Handoff to coding:** When a direction is ready to build, LSN passes a self-contained specification prompt directly to your active coding subagent via the harness reference (such as async `delegate_task` or opt-in `t3_thread_launch` in T3 Code, or native coding subagents in other harnesses), leaving edits uncommitted in your working tree—falling back to a fenced prompt in chat only when no coding subagent is available or you ask for one.
5. **Debrief:** When a delegated implementation finishes, LSN inspects the uncommitted `git diff` and guides a concise debrief before you commit (in T3 Code, async `delegate_task` wakes the lesson thread automatically). If you coded in a separate thread or committed externally, return to your lesson thread (or start a new one)—LSN picks up the new commits lazily on your next turn.

## Testing

Run the automated test suite for `lsn-state.sh` and `install.sh`:

```bash
./tests/test-lsn-state.sh
```
