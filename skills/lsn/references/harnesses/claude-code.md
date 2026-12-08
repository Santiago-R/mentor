# Claude Code — Implementation Handoff

1. **Delegate via `Agent`:** Invoke Claude Code's native `Agent` tool with a fresh, write-capable implementation subagent (isolated context so it does not inherit LSN's read-only boundary), passing the self-contained specification prompt directly with edits left uncommitted.
2. **Debrief on return:** When the subagent finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits.
