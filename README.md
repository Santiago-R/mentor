# Mentor

AI coding agents ship features faster than you can absorb them. Mentor is a global skill that helps you stay in command of the codebase you are building.

Invoke `/mentor` in any repository to walk through a subsystem, debrief recent commits, or talk through a feature design before handing implementation off to a coding agent. Mentor reads live code, explains one layer at a time with `file:line` pointers, and asks questions that help you build a real mental model. It never edits your repository directly.

Try prompts like these:
- `/mentor walk me through how authentication works in this repo`
- `/mentor debrief the last three commits and highlight what changed`
- `/mentor let's design webhook retries before we implement them`

## Using Mentor

Mentor closes the loop in your workflow:
1. Explore a subsystem or debrief recent changes grounded in live `file:line` references.
2. Talk through tradeoffs, constraints, and edge cases until you agree on a design.
3. Hand off a self-contained specification prompt to your harness's coding subagent, which leaves edits uncommitted in your working tree.
4. Inspect and debrief the uncommitted diff with Mentor before you commit.

Mentor works across T3 Code, Claude Code, Codex, Cursor, Gemini/Antigravity, OpenCode, and Pi. Walkthroughs and diff debriefs open a read-only local Lesson Workspace with interactive steps and syntax-highlighted code. T3 Code opens it in the side-by-side Preview pane. Other harnesses share its localhost URL for your browser.

## Installation

Prerequisites: `git` and Python 3.

Clone this repository and link the `mentor` skill into your detected harness directories:

```bash
python3 install.py --init-home
```

Use `python install.py --init-home` on Windows or `./install.py --init-home` on Unix. `install.py` auto-detects installed harness directories under `$HOME` (`~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, `~/.gemini/skills`, `~/.config/opencode/skills`, `~/.pi/agent/skills`, `~/.cursor/skills`) and links `skills/mentor` into each. Running `git pull` updates every linked harness at once.

Useful options:
- `python3 install.py --target ~/.claude/skills` installs into a specific skills directory (repeatable).
- `python3 install.py --uninstall` removes links pointing to this repository.
- `MENTOR_HOME=/custom/path` overrides the default `~/.mentor` state directory.

## How It Works

Mentor keeps all learning state outside your target repositories in a personal Git repository (`~/.mentor/` by default):

```text
~/.mentor/
├── competencies.md                 # Tier 1: durable cross-repo technical competencies
└── repos/
    └── <repo-key>/
        ├── graph.md                # Coarse subsystem map + reconciled_head frontmatter
        └── knowledge.md            # Tier 2: repo understanding, open gaps, vision disagreements
```

`skills/mentor/scripts/mentor-state.py` derives `<repo-key>` from the canonical `origin` remote (or `<dirname>--<root-commit>` for local-only repos) using `git rev-parse --git-common-dir`. Main checkouts and linked Git worktrees share the same state.

On turn 1, after compaction, or when new commits may exist, `mentor-state.py` compares `HEAD` against `reconciled_head` and the thread's last `HEAD_SHORT`. Reconciliation updates the subsystem map lazily and stays silent when nothing relevant changed.

See [docs/foundation.md](./docs/foundation.md) for the design principles and rationale behind this workflow.

## Testing

Run the automated test suite for `mentor-state.py`, `mentor-workspace.py`, and `install.py` against isolated temporary repositories:

```bash
python3 -m unittest discover -s tests
```

## License

MIT. See [LICENSE](./LICENSE).
