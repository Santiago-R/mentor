# LSN State Format & Update Discipline

All LSN state lives in `$LSN_HOME` (default `~/.lsn/`), never inside the target repository. Keep every file concise, scannable, and resistant to churn.

## 1. Repository Graph (`$LSN_HOME/repos/<repo-key>/graph.md`)

A **coarse-grained** map of major capabilities, subsystems, and entry points—high-level enough that routine refactoring does not invalidate it. Lean on existing repository docs rather than duplicating them.

```markdown
---
repo_key: <REPO_KEY>
repo_name: <REPO_NAME>
remote: <REMOTE_URL or none>
reconciled_head: <full 40-char HEAD SHA, or empty if unborn>
branch: <BRANCH>
updated_at: YYYY-MM-DD
---

# <REPO_NAME> — Repository Graph

## Purpose
1–2 sentences on what the system does (citing `README.md` or primary docs if present).

## Existing Docs
- `README.md` — <what it covers>
- `docs/...` — <what it covers>

## Major Subsystems
- **<Subsystem Name>** (`path/to/area`, entry: `path/to/entry.ts:1`) — <1-line responsibility and key collaborators>
- **<Subsystem Name>** (`path/to/area`) — <1-line responsibility>

## Core Flows
- **<Flow Name>:** `<entry>` → `<middleware/service>` → `<storage/output>`
```

### Graph Rules
- Keep subsystem entries coarse (typically 3–10 major capabilities, not a file-by-file inventory).
- When `reconciled_head` advances, update `reconciled_head`, `branch`, and `updated_at` in frontmatter; touch the body *only* if subsystems, boundaries, or entry points meaningfully changed.

## 2. Repo-Specific Knowledge (`$LSN_HOME/repos/<repo-key>/knowledge.md`)

Ephemeral understanding tied to this codebase. Evolves and gets pruned as the repository changes.

```markdown
---
repo_key: <REPO_KEY>
updated_at: YYYY-MM-DD
---

# <REPO_NAME> — Knowledge Notes

## Current Understanding
- **<Subsystem/Topic>:** <concise note on what the user clearly grasps and at what depth>

## Open Questions & Gaps
- **<Topic>** (`path/to/file.ts:42`): <unresolved question or area flagged to explore>

## Vision Disagreements
- **<Area>** (`path/to/file.ts:10`): Current code does X; user wants Y (status: open / handed off / resolved).
```

## 3. General Competencies (`$LSN_HOME/competencies.md`)

Durable, cross-repository technical understanding (e.g., async concurrency, SQL indexing, compiler passes, CSS layout, distributed consensus). Repo-specific details do **not** belong here.

```markdown
---
updated_at: YYYY-MM-DD
---

# General Competencies

Durable, cross-repository technical understanding and mental models. Keep entries concise and evidence-based.

## Solid
- **<Concept/Domain>:** <short evidence-based note>

## Developing
- **<Concept/Domain>:** <current mental model and nuance being built>

## Learning Goals
- **<Concept/Domain>:** <explicitly stated interest or recurring theme>
```

## Sparse, Evidence-Based Update Rules

Write to `knowledge.md` or `competencies.md` **only** when a turn produces genuine signal:
- **Record mastery only on evidence:** The user accurately explains, critiques, or builds a design on top of a concept—not merely because you explained it and they said "got it".
- **Capture milestones:** Completed handoff debriefs and settled architectural decisions are strong natural moments to record the repo mental models the user actively shaped or confirmed in `knowledge.md` (and any durable cross-repo concepts demonstrated in `competencies.md`).
- **Separate gaps from disagreements:** If the user pushes back on how the code works, check whether it is a misunderstanding of current behavior or an intentional disagreement with the design; file design disagreements under *Vision Disagreements*.
- **Prune aggressively:** When code changes invalidate an old note, or an open question/disagreement is resolved, update or remove the entry rather than appending history logs. Git history inside `$LSN_HOME` already preserves past states.
- **No per-turn churn:** If a turn only answered a quick lookup with no meaningful shift in understanding, skip writing `knowledge.md`/`competencies.md`.
