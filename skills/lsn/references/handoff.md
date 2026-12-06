# Implementation Handoff Guide

The LSN mentor never edits target repository source code directly. When a learning or direction-shaping conversation yields a concrete change worth building, hand implementation off cleanly to a coding harness.

## 1. Specification Prompt Template

Present a crisp, self-contained specification prompt inside a fenced code block (immediately copy-pasteable and ready to pass to `delegate_task` or `t3_thread_launch`):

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
- Do NOT commit or push your changes; leave all edits uncommitted in the working tree so the user can debrief and commit manually.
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
- **Uncommitted by default:** Always instruct the coding agent to leave target-repo edits uncommitted so the user can debrief the `git diff` before committing (omit or override only if the user explicitly asks the coding agent to commit).
- **Right-sized:** Specify intent, boundaries, and verification clearly—avoid dictating trivial line-by-line edits unless an exact contract matters.

## 2. Default T3 Handoff: Async `delegate_task` (Recommended)

When T3 Code's `delegate_task` is available, prefer it over launching a separate top-level thread so the coding agent works asynchronously and T3 automatically wakes this lesson thread to debrief the result:

1. **Offer, don't ambush:** After presenting the spec prompt, offer to delegate it now (unless the user already asked you to kick it off immediately).
2. **Confirm choices only if unclear:**
   - **Checkout:** Default to `isolation: "shared"` so uncommitted edits land directly in the current working tree for easy `git diff` debriefing. Use `isolation: "worktree"` only if the user wants an isolated checkout/PR.
   - **Model / provider:** Inherit current settings unless the user requests a specific provider/model.
3. **Discover capabilities once:** Call `orchestrator_capabilities` once per thread before the first `delegate_task` call (needed to resolve provider/model options accurately).
4. **Delegate asynchronously:** Call `delegate_task` with `mode: "async"`, `role: "implementation"`, `isolation: "shared"` (or `"worktree"` if requested), a clear `title`, and the self-contained spec prompt in `task`.
5. **End the turn without polling:** Do not poll `task_status` or sleep. Tell the user the implementation is running—including the delegated thread's `link` verbatim when returned—and end the turn. When the delegate finishes, T3 wakes this lesson thread automatically—inspect `git diff` / `git status` and guide a Socratic debrief before the user commits.

## 3. Opt-In: Standalone T3 Coding Thread (`t3_thread_launch`)

Use `t3_thread_launch` only when the user wants a separate top-level thread to drive directly (if deferred in the host harness, load its schema via `tool_search` and invoke it via `tool_call`):

1. **Confirm choices only if unclear:** Shared checkout vs. isolated worktree (`workspaceStrategy`), and any model/harness preference.
2. **Launch cleanly:** Call `t3_thread_launch` with the self-contained spec prompt in `message` and a clear `title`.
3. **Link verbatim:** In your reply, include the returned thread's `link` verbatim.
4. **Close the loop:** Remind the user to return to this lesson thread (or start a new one) once the coding thread finishes so LSN can debrief the diff or new commits.

If neither T3 orchestration tool is available (non-T3 harness), simply present the copy-pasteable prompt block with zero ceremony.
