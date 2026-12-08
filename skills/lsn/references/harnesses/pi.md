# Pi — Implementation Handoff

1. **Delegate via installed subagent extension/skill:** If an extension or skill such as `pi-subagents` or `pi-multi-agent-skill` is present, launch a fresh-context coding worker (so it does not inherit LSN's read-only boundary), passing the self-contained specification prompt directly with edits left uncommitted.
2. **Debrief or fallback:** When the worker finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits. If no subagent extension or skill is installed, use the fenced-prompt fallback in `references/handoff.md`.
