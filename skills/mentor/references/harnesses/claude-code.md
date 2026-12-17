# Claude Code Implementation Handoff

1. Invoke Claude Code's native `Agent` tool with a fresh, write-capable implementation subagent in an isolated context so it does not inherit Mentor's read-only boundary. Pass the self-contained specification prompt directly and leave edits uncommitted.
2. When the subagent finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits.
