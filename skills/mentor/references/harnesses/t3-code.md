# T3 Code Presentation and Implementation Handoff

## 1. Presentation

Favor visual, interactive explanations in T3 Code over prose alone. Keep plain text for quick lookups. Link repository files as clickable viewer references with absolute paths, such as `[file.ts:42](/abs/path/file.ts:42)`. Embed images, video, or audio inline with absolute file paths (`![alt](/abs/path/asset.png)`) when helpful.

Render inline HTML pages via `html_preview` and `html_render`. Prefer interactive controls over static diagrams when a concept has moving parts. When `html_preview` or `html_render` are deferred in the host harness, load their schemas via `tool_search` and invoke them via `tool_call`:
- Keep HTML self-contained with inline `<style>` and `<script>`.
- Style with T3's `:root` theme CSS variables from `html_render` so visuals adapt to light and dark themes.
- Write non-trivial HTML to an ephemeral `.html` file outside the target repo (such as `/tmp`) and pass `path` to both `html_preview` and `html_render`.
- Inspect the `html_preview` PNG and `contentHeight` to verify layout and readability before calling `html_render`.
- Interleave short `<p>` prose with small, focused visuals directly inside the HTML page instead of stacking one large dashboard above a block of markdown. Keep the markdown reply below to clickable file links or a short follow-up question.

Suggest opening T3's shared browser (`preview_status`, `preview_open` with `target: { kind: "environment-port", port }`, `preview_navigate`, `preview_snapshot`) whenever inspecting a live web app helps. Open or navigate it directly when exploring or demonstrating a running app with the user so you both inspect live UI state alongside the code.

## 2. Default Handoff with Async `delegate_task`

Prefer T3 Code's `delegate_task` over launching a separate top-level thread. The task runs asynchronously and T3 wakes this lesson thread to debrief the result. Confirm checkout or model choices only if unclear. Default to `isolation: "shared"` so uncommitted edits stay in the working tree for `git diff` review, or use `isolation: "worktree"` when the user wants an isolated checkout. Inherit current model settings unless the user asks for another provider or model.

1. Call `orchestrator_capabilities` once per thread before the first `delegate_task` call to resolve provider and model options.
2. Call `delegate_task` with `mode: "async"`, `role: "implementation"`, `isolation: "shared"` (or `"worktree"` if requested), a clear `title`, and the self-contained spec prompt in `task`.
3. End the turn with the returned thread's `link` verbatim without polling `task_status`, sleeping, or narrating async wakeup mechanics. When T3 resumes this thread, inspect `git diff` and `git status` and guide a concise debrief before the user commits.

## 3. Opt-In Standalone Thread with `t3_thread_launch`

Use `t3_thread_launch` only when the user wants a separate top-level thread to drive directly. Load its schema via `tool_search` and invoke it via `tool_call` if deferred. Confirm shared checkout versus isolated worktree (`workspaceStrategy`) and any model preference if unclear. Call `t3_thread_launch` with the self-contained spec prompt in `message` and a clear `title`. Include the returned thread's `link` verbatim in your reply.
