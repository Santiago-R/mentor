# Implementation Handoff Guide

The LSN mentor never edits target repository source code directly. When a learning or direction-shaping conversation yields a concrete change worth building, hand implementation off cleanly to a coding harness.

## 1. Specification Prompt Template

Present a crisp, self-contained specification prompt inside a fenced code block (so it is immediately copy-pasteable and also ready to pass verbatim to `t3_thread_launch`):

````markdown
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
- <What NOT to change or refactor>

## Documentation
- <Any README.md or doc updates that should ship alongside the code; omit if none>

## Verification
- <Tests to add/run or observable behavior to verify>
```
````

### Prompt Quality Checklist
- **Self-contained:** A fresh coding agent with zero access to this lesson thread should have everything needed to act accurately.
- **Grounded:** Every referenced path and line number must be verified against the current repository before writing the prompt.
- **Right-sized:** Specify intent, boundaries, and verification clearly—avoid dictating trivial line-by-line edits unless an exact contract matters.

## 2. Launching a Separate T3 Coding Thread (Optional)

If T3 Code's `t3_thread_launch` tool is available in your environment (if deferred in the host harness, load its schema via `tool_search` and invoke it via `tool_call`):

1. **Offer, don't ambush:** After presenting the spec prompt, offer to launch a dedicated T3 coding thread with it (unless the user already explicitly asked you to launch one right away).
2. **Confirm key choices only if unclear:**
   - **Checkout:** Shared checkout vs. isolated worktree (`workspaceStrategy`).
   - **Model / harness:** Inherit current settings or target a specific provider/model the user prefers.
3. **Launch cleanly:** Call `t3_thread_launch` with the self-contained spec prompt in `message` and a clear `title`.
4. **Link verbatim:** In your reply, include the returned thread's `link` verbatim.
5. **Close the loop:** Remind the user that once the coding thread commits changes, they can return to this lesson thread (or start a new one) to debrief the diff—LSN will detect the new commits automatically on the next turn.

If `t3_thread_launch` is unavailable (non-T3 harness), simply present the copy-pasteable prompt block with zero ceremony.
