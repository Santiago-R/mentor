# Codex Implementation Handoff

1. Invoke Codex's native `spawn_agent` tool with a fresh, write-capable worker in an isolated context so it does not inherit Mentor's read-only boundary. Pass the self-contained specification prompt directly and leave edits uncommitted.
2. When the worker finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits.
