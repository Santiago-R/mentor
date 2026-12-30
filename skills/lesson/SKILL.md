---
name: lesson
description: >-
  Launch an interactive local Lesson Workspace for side-by-side code
  walkthroughs, architecture tours, and Git diff debriefs. Use when the
  user invokes /lesson or asks for an interactive visual walkthrough of files,
  subsystems, or recent changes.
---

# Lesson: Interactive Code Workspace

Present code walkthroughs, architecture tours, and diff debriefs in a live local HTML workspace alongside syntax-highlighted repository files and interactive Git diffs. Skip the workspace for quick one-line lookups.

Here `<skill-dir>` is the directory containing this `SKILL.md`. Use `python` instead of `python3` on Windows.

## Workflow

1. Read the relevant live files (or `git diff`) so every path and line range matches current code.
2. Write a lesson JSON to a session-unique temporary file outside the target repository (such as `/tmp/lesson-<repo-name>-<id>.json` on Unix or `%TEMP%\lesson-<repo-name>-<id>.json` on Windows):

```json
{
  "title": "Short lesson title",
  "subtitle": "One-sentence scope of this walkthrough",
  "nodesLabel": "Jump to",
  "activeStepId": "step-1",
  "focusedFiles": [
    { "path": "src/entry.py", "label": "entry.py", "role": "Entry point" }
  ],
  "steps": [
    {
      "id": "step-1",
      "tag": "01 · Layer",
      "title": "Step heading",
      "file": "src/entry.py",
      "startLine": 1,
      "endLine": 25,
      "summary": "Brief explanation of what happens in this step.",
      "cue": "Short highlight banner shown above the file pane.",
      "nodes": [
        {
          "label": "Concept name",
          "file": "src/entry.py",
          "lines": [10, 18],
          "detail": "One-sentence explanation shown when clicked."
        }
      ]
    }
  ]
}
```

Set `"diff"` on a step or node (`"working"`, `"staged"`, or a Git range like `"HEAD~1..HEAD"`) to show an interactive unified/side-by-side diff via `diff2html` (optional `file` filters the diff to one path). Use normal file view for untracked files. Code files are syntax-highlighted server-side via Pygments. Optional UI labels: `nodesLabel` (root or step), `allFilesLabel`, `kicker`, and `lang`.

3. Start the workspace server in the background once per session:

```bash
python3 <skill-dir>/scripts/lesson-workspace.py --repo <repo-root> --lesson-file <lesson-json>
```

To reopen past cached lessons without generating a new one (e.g., `/lesson show`), omit `--lesson-file` and open the reported port/URL.

4. Read `LESSON_WORKSPACE_PORT=` (and `LESSON_WORKSPACE_URL=`) from stdout and open the workspace once:
   - If your harness provides a preview or browser-pane tool (such as `preview_open`), open the reported port/URL there.
   - Otherwise share `http://127.0.0.1:<port>/` for the user's browser.

5. On later turns, overwrite `<lesson-json>` with updated steps or `activeStepId`. The server streams changes over SSE and refreshes live without restarting. Verify the preview pane/tab is still open (reopen it if closed) so the user sees the update.

## Guidelines

- Keep `focusedFiles` limited to files directly relevant to the current walkthrough (all other repo files remain accessible via the dropdown).
- Keep step summaries, cues, and node details concise so the workspace stays scannable while chat carries the conversation.
- Never write temporary lesson JSON files inside the target repository.
