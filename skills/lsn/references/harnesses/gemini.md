# Gemini / Antigravity — Implementation Handoff

1. **Delegate via native coding subagent:** In Antigravity, invoke `invoke_subagent` with a write-enabled subagent (such as `self`) in a fresh context so it does not inherit LSN's read-only boundary, passing the self-contained specification prompt directly with edits left uncommitted. In Gemini CLI, use a configured coding subagent tool if available.
2. **Debrief or fallback:** When the subagent finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits. If no coding subagent tool is available, use the fenced-prompt fallback in `references/handoff.md`.
