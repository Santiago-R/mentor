# Mentor State Format and Update Discipline

All Mentor state lives in `$MENTOR_HOME` (`~/.mentor/` by default) outside the target repository. Keep every file concise, scannable, and resistant to churn. Write all notes in plain, short sentences without em dashes, bold bullet labels, or decorative unicode arrows.

## 1. Repository Graph (`$MENTOR_HOME/repos/<repo-key>/graph.md`)

Maintain a coarse map of major capabilities, subsystems, and entry points. Keep it high-level enough that routine refactoring does not invalidate it. Lean on existing repository docs rather than duplicating them. Keep subsystem entries coarse (typically 3 to 10 major capabilities rather than a file-by-file inventory). When `reconciled_head` advances, update `reconciled_head`, `branch`, and `updated_at` in frontmatter. Revise the body only if subsystems or entry points changed.

```markdown
---
repo_key: <REPO_KEY>
repo_name: <REPO_NAME>
remote: <REMOTE_URL or none>
reconciled_head: <full 40-char HEAD SHA, or empty if unborn>
branch: <BRANCH>
updated_at: YYYY-MM-DD
---

# <REPO_NAME> Repository Graph

<1-2 sentences on what the system does, citing README.md or primary docs if present.>

Existing Docs:
- `README.md`: <what it covers>
- `docs/...`: <what it covers>

Major Subsystems:
- `<Subsystem Name>` (`path/to/area`, entry `path/to/entry.ts:1`): <1-line responsibility and key collaborators>
- `<Subsystem Name>` (`path/to/area`): <1-line responsibility>

Core Flows:
- `<Flow Name>`: `<entry>` to `<middleware/service>` to `<storage/output>`
```

## 2. Repo-Specific Knowledge (`$MENTOR_HOME/repos/<repo-key>/knowledge.md`)

Record ephemeral understanding tied to this codebase. Update and prune entries as the repository evolves.

```markdown
---
repo_key: <REPO_KEY>
updated_at: YYYY-MM-DD
---

# <REPO_NAME> Knowledge Notes

Current Understanding:
- `<Subsystem/Topic>`: <concise note on what the user grasps and at what depth>

Open Questions and Gaps:
- `<Topic>` (`path/to/file.ts:42`): <unresolved question or area flagged to explore>

Vision Disagreements:
- `<Area>` (`path/to/file.ts:10`): Current code does X; user wants Y (status: open, handed off, or resolved).
```

## 3. General Competencies (`$MENTOR_HOME/competencies.md`)

Record durable technical skills that apply across codebases, such as async concurrency, SQL indexing, compiler passes, or CSS layout. Do not put codebase-specific details here.

```markdown
---
updated_at: YYYY-MM-DD
---

# General Competencies

Durable cross-repository technical understanding and mental models. Keep entries concise and evidence-based.

Solid:
- `<Concept/Domain>`: <short evidence-based note>

Developing:
- `<Concept/Domain>`: <current mental model and nuance being built>

Learning Goals:
- `<Concept/Domain>`: <explicitly stated interest or recurring theme>
```

## 4. Evidence-Based Update Rules

Write to `knowledge.md` or `competencies.md` only when a turn provides genuine evidence. Record mastery only when the user explains, critiques, or builds a design on top of a concept, not just because they said "got it". Capture milestones after handoff debriefs and settled design choices by recording the mental models the user designed or confirmed. Separate knowledge gaps from intentional design disagreements, filing design disagreements under `Vision Disagreements`. Prune outdated notes and resolved questions instead of appending history logs, since Git history in `$MENTOR_HOME` preserves past states. Skip writing when a turn only answered a quick lookup with no shift in understanding.
