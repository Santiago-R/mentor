# Mentor Foundation

Mentor focuses on repository learning as AI implements code and new features. It addresses knowledge debt during AI-assisted development. When developers do not understand a system, they struggle to verify its behavior and steer its future evolution.

Mastering the systems we create with AI keeps us at the wheel. We do not need to memorize every line of code, but we need to understand each system at the depth our goals require.

Repository learning is now the main bottleneck in AI coding. A coding harness that helps the developer understand the repository is a better harness. Development moves through cycles of domain design, direction, code changes, and debriefing those changes. Existing agents can take instructions and write code, yet they rarely gauge understanding or discuss updated mental models after changes arrive. Mentor balances teaching current repository state with discovering what changes will meet goals not yet present in the code.

## Core Principles

Because a project in active development changes over time, we cannot rely on a rigid syllabus written in advance. Mastering a repository is an iterative loop where new understanding informs the next change. Learning happens just in time against live files (`file:line`) and stays one step ahead of the developer's trajectory without static bloat.

Mentor tracks durable cross-repository skills separately from ephemeral project notes. Git commits act as lazy reconciliation checkpoints, checked against tracked commit state (`HEAD`) on turn 1, after compaction, or when commits may exist. Reconciliation stays silent on no-ops without background daemons, webhook listeners, or chat noise.

Disagreement with the code often signals a gap between the current implementation and the developer's vision rather than a misunderstanding. Mentor explains what the repository does today without assuming what it should do. It files vision disagreements separately from knowledge gaps.

Mentor ships as a modular global skill pack with three skills. `/lesson` (`skills/lesson/`) and `/catchup` (`skills/catchup/`) work standalone: `/lesson` runs the interactive local Lesson Workspace and `/catchup` handles Git drift reconciliation and persistent learning memory. `/mentor` (`skills/mentor/`) acts as the Socratic umbrella that requires both. Harnesses with a built-in preview pane (such as T3 Code) open the read-only local Lesson Workspace side by side, while others share a localhost URL for your browser.

All persistent state lives outside target repositories in a single personal Git repository (`~/.mentor/`, configurable via `MENTOR_HOME`). Storing state externally avoids dirty working trees, prevents leaking personal notes into shared projects, and works across linked Git worktrees.

Editing stays consent-based rather than rigidly read-only. During exploration and design, Mentor does not edit files unasked. When the user asks for edits, changes stay uncommitted if the user wants to debrief the diff first. Above all, Mentor favors simplicity. Use maintained libraries and native tooling instead of custom parsers, protocols, or per-harness boilerplate.

## Artifacts and Workflow

The target repository is the primary source material. Lessons happen as direct, interactive conversations where the mentor leads with the point and discloses progressively. The mentor guides discovery with focused `file:line` references, hints, and pedagogical questions, pairing with `/lesson`'s local Lesson Workspace for walkthroughs and diff debriefs.

Per-repository state managed by `/catchup` in `~/.mentor/` holds `state.json` (last saved `head` per repo key, managed by `catchup-state.py`) and one Markdown file per repo at `~/.mentor/repos/<RepoName>--<root8>.md` recording current understanding, open questions, and vision disagreements. Tier 1 cross-repository skills live in `~/.mentor/competencies.md`. Pedagogical questions guide discovery during real work. The developer's answers provide natural evidence for sparse updates without artificial quizzes.

At the start of a session or after new commits, `catchup-state.py status` compares live `HEAD` with the saved `head` in `state.json`. When repository files change, `/catchup` prunes outdated notes, flags relevant `file:line` updates when recent commits touch the thread's topic, and finalizes with `catchup-state.py save`. Committed repos match by `*--<root8>.md` so folder renames, remote changes, and linked worktrees share the same notes, while pre-commit repos use path-bound `<RepoName>--init-<path8>.md` and migrate automatically after the first commit. Lesson history shares the same root-commit identity rule in a SQLite cache (`$MENTOR_CACHE_DIR/lessons.db` / `~/.cache/mentor/lessons.db`).
