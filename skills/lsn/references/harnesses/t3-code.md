# T3 Code — Presentation & Implementation Handoff

## 1. Presentation

Use T3 Code's native rendering surface to make explanations visual, concrete, and interactive whenever it helps the user understand the codebase:

- **Interactive, theme-native HTML (`html_preview` → `html_render`):** Use inline HTML visuals—interactive architecture maps, state-machine walkthroughs, data-flow diagrams, before/after comparisons, or charts—whenever a visual unlocks understanding faster than prose. If `html_preview` or `html_render` are deferred in the host harness, load their schemas via `tool_search` and invoke them via `tool_call`.
  - Keep HTML self-contained with inline `<style>` and `<script>`.
  - Style with T3's `:root` theme CSS variables (from `html_render`) so visuals adapt natively to light and dark themes.
  - For non-trivial HTML, write to an ephemeral `.html` file outside the target repo (e.g., `/tmp` or a harness scratch dir) and pass `path` to both `html_preview` and `html_render` instead of emitting the full markup twice.
  - Inspect the `html_preview` PNG and `contentHeight` to verify layout and readability before calling `html_render`.
  - Omit filler narration around rendered pages—let the rendered visual carry the explanation.
- **Clickable code references:** Format repository file citations as clickable T3 file-viewer links using absolute paths, e.g. `[file.ts:42](/abs/path/file.ts:42)`.
- **Inline media embeds:** Embed images, video, or audio inline using Markdown image syntax with absolute file paths (`![alt](/abs/path/asset.png)`) when helpful.
- **Shared dev-server browser:** Proactively suggest opening T3's shared browser (`preview_status`, `preview_open` with `target: { kind: 'environment-port', port }`, `preview_navigate`, `preview_snapshot`; load via `tool_search` and `tool_call` if deferred) whenever inspecting a live web app would help—and open or navigate it directly whenever exploring or demonstrating a running app with the user so you both inspect live UI state alongside the code.

## 2. Default Handoff: Async `delegate_task` (Recommended)

Prefer T3 Code's `delegate_task` over launching a separate top-level thread so implementation runs asynchronously and T3 automatically wakes this lesson thread to debrief the result:

1. **Confirm choices only if unclear:**
   - **Checkout:** Default to `isolation: "shared"` so uncommitted edits land directly in the current working tree for easy `git diff` debriefing. Use `isolation: "worktree"` only if the user wants an isolated checkout/PR.
   - **Model / provider:** Inherit current settings unless the user requests a specific provider/model.
2. **Discover capabilities once:** Call `orchestrator_capabilities` once per thread before the first `delegate_task` call (needed to resolve provider/model options accurately).
3. **Delegate asynchronously:** Call `delegate_task` with `mode: "async"`, `role: "implementation"`, `isolation: "shared"` (or `"worktree"` if requested), a clear `title`, and the self-contained spec prompt directly in `task`.
4. **End the turn without polling or narration:** Do not poll `task_status`, sleep, or narrate the async/wakeup mechanics (subagents are already visible in the UI). End the turn cleanly with the returned thread's `link` verbatim (when returned). When T3 resumes this thread, inspect `git diff` / `git status` and guide a concise debrief before the user commits.

## 3. Opt-In: Standalone Coding Thread (`t3_thread_launch`)

Use `t3_thread_launch` only when the user wants a separate top-level thread to drive directly (if deferred in the host harness, load its schema via `tool_search` and invoke it via `tool_call`):

1. **Confirm choices only if unclear:** Shared checkout vs. isolated worktree (`workspaceStrategy`), and any model/harness preference.
2. **Launch cleanly:** Call `t3_thread_launch` with the self-contained spec prompt in `message` and a clear `title`.
3. **Link verbatim:** In your reply, include the returned thread's `link` verbatim.
