# T3 Code Implementation Handoff

## Default Handoff with Async `delegate_task`

Prefer T3 Code's `delegate_task` over launching a separate top-level thread. The task runs asynchronously and T3 wakes this lesson thread to debrief the result. Confirm checkout or model choices only if unclear. Default to `isolation: "shared"` so uncommitted edits stay in the working tree for `git diff` review, or use `isolation: "worktree"` when the user wants an isolated checkout. Inherit current model settings unless the user asks for another provider or model.

1. Call `orchestrator_capabilities` once per thread before the first `delegate_task` call to resolve provider and model options.
2. Call `delegate_task` with `mode: "async"`, `role: "implementation"`, `isolation: "shared"` (or `"worktree"` if requested), a clear `title`, and the self-contained spec prompt in `task`.
3. End the turn with the returned thread's `link` verbatim without polling `task_status`, sleeping, or narrating async wakeup mechanics. When T3 resumes this thread, inspect `git diff` and `git status` and guide a concise debrief before the user commits.

## Opt-In Standalone Thread with `t3_thread_launch`

Use `t3_thread_launch` only when the user wants a separate top-level thread to drive directly. Load its schema via `tool_search` and invoke it via `tool_call` if deferred. Confirm shared checkout versus isolated worktree (`workspaceStrategy`) and any model preference if unclear. Call `t3_thread_launch` with the self-contained spec prompt in `message` and a clear `title`. Include the returned thread's `link` verbatim in your reply.
