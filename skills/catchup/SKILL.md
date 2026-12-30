---
name: catchup
description: >-
  Reconcile a chat session with current Git HEAD, uncommitted changes, and
  persistent learning memory outside the target repository. Use when the user
  invokes /catchup, asks what changed since earlier commits, or wants to sync
  repo maps and learning notes after new commits or context compaction.
---

# Catchup: Git Drift Reconciliation and Memory

Keep a thread aligned with live Git `HEAD`, uncommitted edits, and external learning memory stored in `$MENTOR_HOME` (`~/.mentor/` by default). Never store state files inside the target repository. If you cannot write to `$MENTOR_HOME` because of sandbox limits, continue read-only without failing the turn and mention the limit briefly only if relevant.

## 1. Check State and Drift

Run `catchup-state.py status` on turn 1, after context compaction, after edits, or when the user invokes `/catchup`. Skip it on back-to-back conversational turns when no repository work occurred.

Check earlier turns in this thread for the most recent `catchup-state.py status` output and pass its `HEAD_SHORT=` value as `[last-thread-head]`. Omit `[last-thread-head]` when no prior `HEAD_SHORT=` exists in context:

```bash
<skill-dir>/scripts/catchup-state.py status [last-thread-head]
```

Run from the repository root or pass `--repo <path>`.

## 2. Bootstrap or Reconcile

- `INITIALIZED=false`: Read [references/state-format.md](./references/state-format.md) and run `<skill-dir>/scripts/catchup-state.py init`. Read `COMPETENCIES_FILE` if non-empty. Scan `README.md`, docs, directory layout, and main entry points quickly, then write initial `GRAPH_FILE` and `KNOWLEDGE_FILE`.
- `INITIALIZED=true`: Load any of `COMPETENCIES_FILE`, `GRAPH_FILE`, and `KNOWLEDGE_FILE` not yet in context.
- `REPO_DRIFT=changed`: Review `REPO_DIFF_STAT` or inspect changed areas. Update `reconciled_head`, `branch`, and `updated_at` in `GRAPH_FILE`. Revise subsystems in `GRAPH_FILE` or prune outdated notes in `KNOWLEDGE_FILE` only if architecture or tracked assumptions shifted. Stay silent in chat about unrelated drift or no-ops unless the user asked for a catchup summary.
- `THREAD_DRIFT=changed`: Check whether `THREAD_DIFF_STAT` touches files or concepts from earlier in this thread. If so, open your reply with a brief note listing updated `file:line` references and any invalidated assumptions, or suggest starting a fresh thread if context is obsolete. If nothing relevant changed, stay silent.
- `DIRTY=true`: When dirty files touch the current topic, inspect the live working tree and `git diff` so explanations match current code. Never advance `reconciled_head` past committed `HEAD`.

## 3. Update Memory Sparsely and Commit

Write to `knowledge.md` or `competencies.md` only when new evidence appears:
- a demonstrated or confirmed mental model
- a resolved or newly surfaced gap
- a durable cross-repo skill
- a vision disagreement

Follow the schemas in [references/state-format.md](./references/state-format.md).

Whenever you create or edit any file in `$MENTOR_HOME`, commit the change quietly:

```bash
<skill-dir>/scripts/catchup-state.py commit "catchup(<REPO_NAME>): <brief change summary>"
```
