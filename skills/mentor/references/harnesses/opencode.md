# OpenCode Implementation Handoff

1. Invoke OpenCode's native `task` tool targeting a write-enabled coding subagent in a fresh child session so it does not inherit Mentor's read-only boundary. Pass the self-contained specification prompt directly and leave edits uncommitted.
2. When the child session finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits.
