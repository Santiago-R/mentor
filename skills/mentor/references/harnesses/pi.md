# Pi Implementation Handoff

1. If a subagent extension or skill such as `pi-subagents` or `pi-multi-agent-skill` is installed, launch a fresh-context coding worker so it does not inherit Mentor's read-only boundary. Pass the self-contained specification prompt directly and leave edits uncommitted.
2. When the worker finishes, inspect `git status` and `git diff` and guide a concise debrief before the user commits. If no subagent extension or skill is installed, use the fenced-prompt fallback in `references/handoff.md`.
