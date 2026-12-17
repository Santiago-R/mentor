# Implementation Handoff Guide

The Mentor skill never edits target files directly. When a learning or design conversation yields a concrete change worth building, hand implementation off cleanly to a coding harness. Load the active file in `references/harnesses/` and pass the self-contained specification prompt directly to a fresh, write-capable coding subagent. Summarize the proposed changes in chat and confirm before delegating unless the user already asked to implement. Do not print a fenced specification prompt in chat when delegating to a subagent unless requested. Fall back to a fenced `markdown` code block in chat when no coding subagent exists or the user requests a copy-paste prompt.

```markdown
## Goal
<1-3 sentences stating the exact behavior or architectural change to implement and why.>

## Relevant Codebase Context
- `path/to/file.ext:42`: <current behavior or integration point>
- `path/to/other.ext:10-35`: <constraint or related abstraction>

## Design & Requirements
- <Concrete requirement or interface contract>
- <Edge case or invariant that must hold>

## Non-Goals / Constraints
- Do NOT commit or push your changes. Leave all edits uncommitted in the working tree for review.
- <What NOT to change or refactor>

## Documentation
- <Any README.md or doc updates that should ship alongside the code; omit if none>

## Verification
- <Tests to add or run, or observable behavior to verify>
```

Keep the specification prompt self-contained so a fresh coding agent with no access to this lesson thread has everything needed to act. Verify every referenced path and line number (`file:line`) against the current repository before writing the prompt. Instruct the coding agent to leave target edits uncommitted by default for `git diff` debriefing. Override that rule only when the user explicitly asks the coding agent to commit. Include documentation updates when repo docs should evolve with the code, and specify concrete verification criteria without dictating trivial line-by-line edits.
