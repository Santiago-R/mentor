# Implementation Handoff Guide

The LSN mentor never edits target repository source code directly. When a learning or direction-shaping conversation yields a concrete change worth building, hand implementation off cleanly to a coding harness.

## 1. Specification Prompt Template

Structure the self-contained specification prompt passed directly to the coding subagent using this template (print it in a fenced `markdown` code block in chat *only* when falling back to copy-paste or when the user explicitly asks for one):

```markdown
## Goal
<1–3 sentences stating the exact behavior or architectural change to implement and why.>

## Relevant Codebase Context
- `path/to/file.ext:42` — <current behavior / integration point>
- `path/to/other.ext:10-35` — <constraint or related abstraction>

## Design & Requirements
- <Concrete requirement or interface contract>
- <Edge case or invariant that must hold>

## Non-Goals / Constraints
- Do NOT commit or push your changes; leave all edits uncommitted in the working tree so the user can debrief and commit manually.
- <What NOT to change or refactor>

## Documentation
- <Any README.md or doc updates that should ship alongside the code; omit if none>

## Verification
- <Tests to add/run or observable behavior to verify>
```

### Prompt Quality Checklist
- **Self-contained:** A fresh coding agent with zero access to this lesson thread should have everything needed to act accurately.
- **Grounded:** Every referenced path and line number (`file:line`) must be verified against the current repository before writing the prompt.
- **Uncommitted by default:** Always instruct the coding agent to leave target-repo edits uncommitted so the user can debrief the `git diff` before committing (omit or override only if the user explicitly asks the coding agent to commit).
- **Doc updates & verification:** Include relevant documentation updates when repo docs should evolve with the code, and specify concrete verification criteria (tests or observable behavior) without dictating trivial line-by-line edits unless an exact contract matters.

## 2. Executing the Handoff

1. **Offer, don't ambush:** Summarize the proposed changes concisely in chat and confirm before delegating (unless the user already asked you to implement). Do **not** dump a fenced specification prompt into chat when delegating to a subagent unless the user asks for one.
2. **Delegate directly:** Follow the active file in `references/harnesses/` to pass the self-contained specification prompt directly to a fresh, write-capable coding subagent—leaving edits uncommitted so you can inspect `git diff` and debrief before the user commits.

If no coding subagent tool is available (or the user asks for a copy-paste prompt), output the specification prompt in a fenced `markdown` code block in chat.
