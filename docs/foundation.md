# Mentor Foundation

Mentor focuses on repository learning as AI implements code and new features. It addresses knowledge debt during AI-assisted development. When developers do not understand a system, they struggle to verify its behavior and steer its future evolution.

Mastering the systems we create with AI keeps us at the wheel. We do not need to memorize every line of code, but we need to understand each system at the depth our goals require.

Repository learning is now the main bottleneck in AI coding. A coding harness that helps the developer understand the repository is a better harness. Development moves through cycles of domain design, direction, code changes, and debriefing those changes. Existing agents can take instructions and write code, yet they rarely gauge understanding or discuss updated mental models after changes arrive. Mentor balances teaching current repository state with discovering what changes will meet goals not yet present in the code.

## Core Principles

Because a project in active development changes over time, we cannot rely on a rigid syllabus written in advance. Mastering a repository is an iterative loop where new understanding informs the next change. Learning happens just in time against live files (`file:line`) and stays one step ahead of the developer's trajectory without static bloat.

Mentor tracks durable cross-repository skills separately from ephemeral project notes. Git commits act as lazy reconciliation checkpoints, checked against tracked commit state (`HEAD`) on turn 1, after compaction, or when commits may exist. Reconciliation stays silent on no-ops without background daemons, webhook listeners, or chat noise.

Disagreement with the code often signals a gap between the current implementation and the developer's vision rather than a misunderstanding. Mentor explains what the repository does today without assuming what it should do. It files vision disagreements separately from knowledge gaps.

Mentor ships as a modular global skill pack with three composable skills. `/lesson` (`skills/lesson/`) runs the interactive local Lesson Workspace. `/catchup` (`skills/catchup/`) handles Git drift reconciliation and persistent learning memory. `/mentor` (`skills/mentor/`) acts as the Socratic umbrella that composes both. Across local harnesses, chat pairs with the read-only local Lesson Workspace. T3 Code opens it in the Preview pane, while other harnesses share a localhost URL for your browser.

All persistent state lives outside target repositories in a single personal Git repository (`~/.mentor/`, configurable via `MENTOR_HOME`). Storing state externally avoids dirty working trees, prevents leaking personal notes into shared projects, and works across linked Git worktrees.

Editing stays consent-based rather than rigidly read-only. During exploration and design, Mentor does not edit files unasked. When the user wants changes, small tweaks can happen directly while larger tasks can use the harness's native delegation flow. Above all, Mentor favors simplicity. Use existing tooling and trust the agent's judgement instead of heavy scaffolding or per-harness boilerplate.

## Artifacts and Workflow

The target repository is the primary source material. Lessons happen as direct, interactive conversations where the mentor leads with the point and discloses progressively. The mentor guides discovery with focused `file:line` references, hints, and pedagogical questions, pairing with `/lesson`'s local Lesson Workspace for walkthroughs and diff debriefs.

Per-repository state managed by `/catchup` in `~/.mentor/repos/<repo-key>/` holds two files. `graph.md` stores a coarse map of major subsystems and entry points plus the last `reconciled_head` in frontmatter. `knowledge.md` records current understanding of the project, open questions, and vision disagreements. Tier 1 cross-repository skills live in `~/.mentor/competencies.md`. Pedagogical questions guide discovery during real work. The developer's answers provide natural evidence for sparse updates without artificial quizzes.

At the start of a session or after new commits, `catchup-state.py` compares `HEAD` with `reconciled_head` and this thread's prior `HEAD_SHORT`. When repository files change, `/catchup` updates `graph.md` and `knowledge.md` quietly and commits inside `~/.mentor/`. When recent commits touch files or concepts from this thread, it opens with a brief update and refreshed `file:line` references. Concurrent threads on different subsystems detect drift independently without a thread registry.
