---
name: lesson
description: >-
  Launch an interactive local Lesson Workspace for side-by-side code
  walkthroughs, architecture tours, and diff debriefs. Use when the user
  invokes /lesson or asks for an interactive visual walkthrough of files,
  subsystems, or recent changes.
---

# Lesson: Interactive Code Workspace

Present code walkthroughs, architecture tours, and diff debriefs in a live local HTML workspace alongside syntax-highlighted repository files. Skip the workspace for quick one-line lookups.

## Workflow

1. Read the relevant live files in the repository so every path and line range is verified against current code.
2. Write a focused lesson JSON to a temporary file outside the target repository (such as `/tmp/lesson-<repo-name>.json` on Unix or `%TEMP%\lesson-<repo-name>.json` on Windows):

```json
{
  "title": "Short lesson title",
  "subtitle": "One-sentence scope of this walkthrough",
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

Optional UI fields on the root lesson (and `nodesLabel` per step): `nodesLabel`, `allFilesLabel`, `kicker`, `lang`, and `emptyFileLabel`. Set these to match the user's language and file type when helpful.

3. Start the workspace server in the background once per session using this skill's installed directory:

```bash
<skill-dir>/scripts/lesson-workspace.py --repo <repo-root> --lesson-file <lesson-json>
```

4. Read `LESSON_WORKSPACE_PORT=` from stdout and open the workspace once:
   - If `preview_open` is available, call `preview_open` with `target: { kind: "environment-port", port }` so it opens side-by-side in the Preview pane.
   - Otherwise share `http://127.0.0.1:<port>/` for the user's browser.

5. On later turns, overwrite `<lesson-json>` with updated steps or `activeStepId`. The server streams changes over SSE and refreshes the workspace live without restarting.

## Guidelines

- Keep `focusedFiles` limited to files directly relevant to the current walkthrough (all other repo files remain accessible via the dropdown).
- Keep step summaries, cues, and node details concise so the workspace stays scannable while chat carries the conversation.
- Never write temporary lesson JSON files inside the target repository.
