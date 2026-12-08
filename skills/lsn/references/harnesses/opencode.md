# OpenCode — Implementation Handoff

1. **Delegate via `task`:** Invoke OpenCode's native `task` tool targeting a write-enabled coding subagent (fresh child session so it does not inherit LSN's read-only boundary), passing the self-contained specification prompt directly with edits left uncommitted.
2. **Debrief on return:** When the child session finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits.
