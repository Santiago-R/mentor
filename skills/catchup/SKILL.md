---
name: catchup
description: >-
  Reconcile a chat session with current Git HEAD, uncommitted changes, and
  persistent learning memory outside the target repository. Use when the user
  invokes /catchup, asks what changed since earlier commits, or wants to sync
  learning notes after new commits or context compaction.
---

# Catchup: Git Drift Reconciliation and Memory

Keep a thread aligned with live Git `HEAD`, uncommitted edits, and external learning memory stored as plain files in `$MENTOR_HOME` (`~/.mentor/` by default). Plain pre-Git directories are supported. Never store state files inside the target repository. If sandbox limits block writes to `$MENTOR_HOME`, continue read-only and mention the limit only if relevant.

Here `<skill-dir>` is the directory containing this `SKILL.md`. Use `python` instead of `python3` on Windows.

## 1. Check Status

Run `status` on turn 1, after context compaction, after edits, or when the user invokes `/catchup`. Skip it on back-to-back conversational turns when no repository work occurred.

```bash
python3 <skill-dir>/scripts/catchup-state.py status [--repo <path>]
```

It returns read-only JSON with `competencies_file`, `repo_file`, `initialized`, `stable_id`, `head`, `saved_head`, `dirty`, `dirty_files`, `dirty_truncated`, and `drift`.

## 2. Load and Reconcile

- If `initialized` is `false`, read `competencies_file` if non-empty and orient yourself lightly in the repo without over-reading. Create `repo_file` only when there is something worth remembering.
- If `initialized` is `true`, load `competencies_file` and `repo_file` if not yet in context.
- If `drift.status` is `"changed"`, inspect `drift.diff_stat` and `drift.commits` (`<` dropped / `>` added when diverged). Prune stale notes in `repo_file` and briefly flag shifted `file:line` references touching the current topic; stay silent on unrelated drift unless asked.
- If `dirty` is `true` and `dirty_files` touch the current topic (or `dirty_truncated > 0`), inspect the live working tree and `git diff`.

## 3. Update Memory Sparsely and Save

Update notes only on concrete evidence: a demonstrated mental model, a resolved or new gap, a durable cross-repo skill, or a disagreement between current code and the user's vision. Prune outdated entries instead of appending history logs.

- `repo_file`: project-specific understanding, open questions/gaps (with `file:line`), and open vision disagreements (current behavior vs desired behavior).
- `competencies_file`: durable cross-repo technical skills and learning goals.

After editing notes or reconciling drift, run `save` once to record current `HEAD` (when `repo_file` exists) and migrate pre-commit `--init-<path12>.md` notes automatically after commit 1:

```bash
python3 <skill-dir>/scripts/catchup-state.py save [--repo <path>]
```
