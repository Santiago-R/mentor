# Mentor Foundation

Mentor focuses on repository learning as AI implements code and new features. It addresses knowledge debt during AI-assisted development. When developers do not understand a system, they struggle to verify its behavior and steer its future evolution.

Mastering the systems we create with AI keeps us at the wheel. We do not need to memorize every line of code, but we need to understand each system at the depth our goals require.

Repository learning is now the main bottleneck in AI coding. A coding harness that helps the developer understand the repository is a better harness. Development moves through cycles of domain design, direction, code changes, and debriefing those changes. Existing agents can take instructions and write code, yet they rarely gauge understanding or discuss updated mental models after changes arrive. Mentor balances teaching current repository state with discovering what changes will meet goals not yet present in the code. Through this collaboration between developer and AI mentor, clear specifications emerge to hand off to an AI coding agent.

## Core Principles

Because a project in active development changes over time, we cannot rely on a rigid syllabus written in advance. Mastering a repository is an iterative loop where new understanding informs the next change. Learning happens just in time against live files (`file:line`) and stays one step ahead of the developer's trajectory without static bloat.

Mentor records durable cross-repository skills separately from ephemeral project notes. Git commits act as lazy reconciliation checkpoints, checked against tracked commit state (`HEAD`) on turn 1, after handoffs or compaction, or when commits may exist. Reconciliation stays silent on no-ops without background daemons, webhook listeners, or chat noise.

Disagreement with the code often signals a gap between the current implementation and the developer's vision rather than a misunderstanding. Mentor explains what the repository does today without assuming what it should do. It records vision disagreements separately from knowledge gaps.

Mentor ships as an installable global skill pack with a harness-agnostic core (`skills/mentor/SKILL.md`), small per-harness adapters (`skills/mentor/references/harnesses/`), and two minimal scripts (`mentor-state.py` and `mentor-workspace.py`). Across local harnesses, chat pairs with a read-only local Lesson Workspace. T3 Code opens it in the Preview pane, while other harnesses share a localhost URL for your browser. T3 Code orchestration also supports Git worktrees and async `delegate_task` handoffs.

The mentor treats the target repository as strictly read-only and explores local files directly without research subagents. It leans on existing repository documentation (`README.md` and docs) rather than duplicating them into static lesson files. When a change is ready to build, the mentor passes a self-contained specification prompt to the coding subagent or prints a fenced prompt fallback.

All Mentor state lives outside target repositories in a single personal Git repository (`~/.mentor/`, configurable via `MENTOR_HOME`). Storing state externally avoids dirty working trees, prevents leaking personal notes into shared projects, and works across linked Git worktrees. Users retain full model and harness choice while relying on existing harness permission boundaries. Above all, Mentor favors simplicity. Use existing tooling and trust the agent's judgement instead of heavy validation scaffolding. Drop anything that adds unnecessary complexity.

## Artifacts and Workflow

The target repository is the primary source material. Lessons happen as direct, interactive conversations where the mentor leads with the point and discloses progressively. The mentor guides discovery with focused `file:line` references, hints, and pedagogical questions. It also uses the local Lesson Workspace, tables, or diffs to clarify the current step.

Per-repository state in `~/.mentor/repos/<repo-key>/` holds two files. `graph.md` stores a coarse map of major subsystems and entry points plus the last `reconciled_head` in frontmatter. The mentor seeds `graph.md` lazily on first use and keeps it high-level enough to survive routine refactoring. `knowledge.md` records current understanding of the project, open questions, and vision disagreements. Tier 1 cross-repository skills live in `~/.mentor/competencies.md`. Pedagogical questions guide discovery during real work. The developer's answers provide natural evidence for sparse updates to `knowledge.md` and `competencies.md` without flashcard drills or artificial quizzes.

At the start of a session or after new commits, `mentor-state.py` compares `HEAD` with `reconciled_head` and this thread's prior `HEAD_SHORT`. When repository files change, Mentor updates `graph.md` and `knowledge.md` quietly and commits inside `~/.mentor/`. When recent commits touch files or concepts from this thread, the mentor opens with a brief update and refreshed `file:line` references. Concurrent lesson threads on different subsystems detect drift independently without a thread registry.

Mentor runs as a single unified skill (`skills/mentor/`) in Default Mode. When exploring or debriefing changes, the mentor uses a direct Socratic posture that invites the developer to trace, predict, and connect pieces. When specifying a new change, it assumes reasonable familiarity and teaches only the repository details needed for sound design choices. When implementation is ready, it passes a self-contained specification prompt to the coding subagent. Target edits stay uncommitted so the developer can debrief the `git diff` before committing.
