# Codex — Implementation Handoff

1. **Delegate via `spawn_agent`:** Invoke Codex's native `spawn_agent` tool with a fresh, write-capable worker (isolated context so it does not inherit LSN's read-only boundary), passing the self-contained specification prompt directly with edits left uncommitted.
2. **Debrief on return:** When the worker finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits.
