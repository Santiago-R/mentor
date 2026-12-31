---
name: catchup
description: >-
  Reconcile a chat session with current Git HEAD, uncommitted changes, and
  persistent learning memory outside the target repository. Use when the user
  invokes /catchup, asks what changed since earlier commits, or wants to sync
  learning notes after new commits or context compaction.
---

# Catchup: Git Drift Reconciliation and Memory

Keep a thread aligned with live Git `HEAD`, uncommitted edits, and external learning memory in `$MENTOR_HOME` (`~/.mentor/` by default). Never store state files inside the target repository. If sandbox limits block writes to `$MENTOR_HOME`, continue read-only and mention the limit only if relevant.

Here `<skill-dir>` is the directory containing this `SKILL.md`. Use `python` instead of `python3` on Windows.

## 1. Check Status

Run `catchup-state.py status` on turn 1, after context compaction, after edits, or when the user invokes `/catchup`. Skip it on back-to-back conversational turns when no repository work occurred.

```bash
python3 <skill-dir>/scripts/catchup-state.py status [--repo <path>]
```

The script returns read-only JSON with `competencies_file`, `repo_file`, `initialized`, `head`, `saved_head`, `dirty`, `dirty_files`, and `drift` (since the last `save`).

## 2. Load and Reconcile

- `initialized` is `false`: Read `competencies_file` if non-empty. Briefly orient yourself in the repo (README, layout, entry points relevant to the user's topic) without reading in excess. Create `repo_file` only when there is understanding, a gap, or a design disagreement worth keeping.
- `initialized` is `true`: Load `competencies_file` and `repo_file` if not yet in context.
- `drift.status` is `"changed"`: Review `drift.diff_stat` and `drift.commits` (prefixed `<` dropped / `>` added when branches diverged). Prune outdated notes in `repo_file` if tracked assumptions shifted, and briefly flag updated `file:line` references when recent commits touch the current topic. Stay silent about unrelated drift unless the user asked for a catchup summary.
- `dirty` is `true`: When `dirty_files` touch the current topic, inspect the live working tree and `git diff` so explanations match current code.

## 3. Update Memory Sparsely and Save

Update `repo_file` or `competencies.md` only when new evidence appears. Valid triggers are a demonstrated mental model (not just "got it"), a resolved or newly surfaced gap, a durable cross-repo skill, or a vision disagreement. Prune outdated entries rather than appending history logs.

Repository notes (`repo_file`):

```markdown
# <RepoName> Notes

Current Understanding:
- `<Subsystem/Topic>`: <concise note on what the user grasps and at what depth>

Open Questions and Gaps:
- `<Topic>` (`path/to/file.ts:42`): <unresolved question or area flagged to explore>

Vision Disagreements:
- `<Area>` (`path/to/file.ts:10`): Current code does X; user wants Y (status: open, handed off, or resolved).
```

General competencies (`competencies_file`, cross-repo skills only):

```markdown
# General Competencies

Durable cross-repository technical understanding and mental models. Keep entries concise and evidence-based.

Solid:
- `<Concept/Domain>`: <short evidence-based note>

Developing:
- `<Concept/Domain>`: <current mental model and nuance being built>

Learning Goals:
- `<Concept/Domain>`: <explicitly stated interest or recurring theme>
```

After editing notes or reconciling drift, run `save` once. It records current committed `HEAD` in `state.json` (when `repo_file` exists) and commits `$MENTOR_HOME` quietly:

```bash
python3 <skill-dir>/scripts/catchup-state.py save [--repo <path>] "<brief summary>"
```
