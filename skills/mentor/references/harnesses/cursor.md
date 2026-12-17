# Cursor Implementation Handoff

1. Launch Cursor's native coding subagent in an isolated context window so it does not inherit Mentor's read-only boundary. Pass the self-contained specification prompt directly and leave edits uncommitted.
2. When the subagent finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits.
