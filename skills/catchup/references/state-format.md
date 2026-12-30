# Mentor State Format

All Mentor state lives in `$MENTOR_HOME` (`~/.mentor/` by default) outside the target repository. `$MENTOR_HOME/state.json` tracks the last saved `head` per repo automatically via `catchup-state.py save`. Keep Markdown notes concise, scannable, and resistant to churn—record only what the repository itself does not contain.

## 1. Repository Notes (`$MENTOR_HOME/repos/<RepoName>--<root8>.md`)

Record ephemeral understanding, open gaps, and intentional design disagreements tied to this codebase. Update and prune entries as the repository evolves.

```markdown
# <RepoName> Notes

Current Understanding:
- `<Subsystem/Topic>`: <concise note on what the user grasps and at what depth>

Open Questions and Gaps:
- `<Topic>` (`path/to/file.ts:42`): <unresolved question or area flagged to explore>

Vision Disagreements:
- `<Area>` (`path/to/file.ts:10`): Current code does X; user wants Y (status: open, handed off, or resolved).
```

## 2. General Competencies (`$MENTOR_HOME/competencies.md`)

Record durable technical skills that apply across codebases (async concurrency, SQL indexing, compiler passes, CSS layout). Do not put codebase-specific details here.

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
