# Gemini and Antigravity Implementation Handoff

1. In Antigravity, invoke `invoke_subagent` with a write-enabled subagent such as `self` in a fresh context so it does not inherit Mentor's read-only boundary. Pass the self-contained specification prompt directly and leave edits uncommitted. In Gemini CLI, use a configured coding subagent tool if available.
2. When the subagent finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits. If no coding subagent tool is available, use the fenced-prompt fallback in `references/handoff.md`.
