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

1. Read the relevant live files (or `git diff`) so every path and line range matches current code, then push the lesson JSON (from stdin or a file path). `push` validates the payload, starts the shared workspace hub detached if needed, and prints JSON with `status`, `running`, `port`, `path`, `url`, and `reused`. Run `push` (and `serve --daemon`) outside any network-isolated or process-reaping sandbox so the detached `127.0.0.1` hub outlives the command and stays reachable from the host browser:

```bash
python3 <skill-dir>/scripts/lesson-workspace.py push --repo <repo-root> <<'EOF'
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
      "lines": [1, 25],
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

To show a unified or side-by-side `diff2html` diff, set `"diff"` on a step or node to `"working"`, `"staged"`, or a Git range such as `"HEAD~1..HEAD"`, and optionally `"file"` to filter to one path. Use normal file view for untracked files. Keep `focusedFiles` and step text brief so the workspace stays scannable; leave deeper discussion for chat.

2. Open the workspace in the host preview or browser pane if available (passing `url`, or `port` and `path`, as that tool expects for localhost) and leave it open; otherwise share `url`. Running this skill is an explicit request to display the workspace. On later turns, call `push` again: when `reused` is `true`, the open workspace refreshes live over SSE; when `reused` is `false` (the hub started fresh), re-open or reload the preview pane at `url`. To reopen cached lessons without pushing a new one, run `python3 <skill-dir>/scripts/lesson-workspace.py serve --repo <repo-root> --daemon` and open the reported `url`/`port`+`path` the same way.
