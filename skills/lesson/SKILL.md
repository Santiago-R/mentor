---
name: lesson
description: >-
  Launch an interactive local Lesson Workspace for side-by-side code
  walkthroughs, architecture tours, and Git diff debriefs. Use when the
  user invokes /lesson or asks for an interactive visual walkthrough of files,
  subsystems, or recent changes.
---

# Lesson: Interactive Code Workspace

Present code walkthroughs, architecture tours, and diff debriefs in a live local HTML workspace alongside syntax-highlighted repository files and interactive Git diffs. Skip the workspace for quick one-line lookups. Never write lesson JSON inside the target repository.

Here `<skill-dir>` is the directory containing this `SKILL.md`. Use `python` instead of `python3` on Windows.

## Workflow

1. Read the relevant live files (or `git diff`) so every path and line range matches current code.
2. Push the lesson JSON over stdin (no temp files needed):

```bash
python3 <skill-dir>/scripts/lesson-workspace.py push --repo <repo-root> <<'EOF'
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
EOF
```

To show a unified or side-by-side `diff2html` diff, set `"diff"` on a step or node to `"working"`, `"staged"`, or a Git range such as `"HEAD~1..HEAD"`. Add `"file"` to filter that diff to one path. Use normal file view for untracked files. Optional UI labels are `nodesLabel` (root or step), `kicker`, and `lang`.

Keep `focusedFiles` limited to files directly relevant to the walkthrough. Keep step text (`summary`, `cue`, `detail`) brief so the workspace stays scannable. Leave deeper discussion for chat.

3. Inspect the JSON output from `push` (`status`, `running`, and when running, `port` and `url`):
   - If `running` is `false` (or for `/lesson show` to reopen past cached lessons), start the server in the background once:

```bash
python3 <skill-dir>/scripts/lesson-workspace.py serve --repo <repo-root>
```

   - Read `port` and `url` from its JSON stdout and open the workspace once:
     - If your harness provides a preview or browser-pane tool (such as `preview_open`), open the reported `url`/`port` there.
     - Otherwise share `url` (`http://127.0.0.1:<port>/`) for the user's browser.

4. On later turns, run `push` again with updated steps or `activeStepId`. If `running` is `true`, SSE refreshes the open workspace live without restarting; if `running` is `false` (e.g., after idle exit), run `serve` and reopen the reported URL.
