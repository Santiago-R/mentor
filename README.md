# Mentor

AI coding agents ship features faster than you can absorb them. Mentor is a modular global skill pack that helps you stay in command of the codebase you are building.

Mentor ships three skills. `/lesson` and `/catchup` work standalone. `/mentor` composes both:

- `/lesson` ([skills/lesson/SKILL.md](./skills/lesson/SKILL.md)): Local HTML Lesson Workspace with focused file tabs, clickable concept cards, live SSE updates via `push`, syntax-highlighted files, and unified or side-by-side Git diffs using `diff2html` and `highlight.js`. Opens in T3 Code's side-by-side Preview pane or any local browser.
- `/catchup` ([skills/catchup/SKILL.md](./skills/catchup/SKILL.md)): Reconciles a chat session with current Git `HEAD`, uncommitted changes, and persistent learning memory stored outside your repositories (`~/.mentor/`).
- `/mentor` ([skills/mentor/SKILL.md](./skills/mentor/SKILL.md)): Umbrella repository mentor and design partner. Composes `/catchup` and `/lesson` with Socratic teaching, progressive disclosure, and light consent-based editing.

Try prompts like these:
- `/lesson walk me through how authentication works in this repo`
- `/catchup what changed in the last three commits?`
- `/mentor let's design webhook retries before we implement them`

## Installation

Prerequisites: `git`, Python 3.12+, and [`uv`](https://docs.astral.sh/uv/).

Clone this repository and link the skills into your detected harness directories:

```bash
python3 install.py
```

Use `python install.py` on Windows or `./install.py` on Unix. The installer syncs a gitignored `.venv/` from `uv.lock` via `uv sync --frozen --no-dev` and downloads SHA-256-verified `diff2html` and `highlight.js` files into gitignored `skills/lesson/scripts/workspace/vendor/`. It initializes `$MENTOR_HOME` (`~/.mentor/` by default) as a Git repository with `competencies.md` and `state.json`. It then detects harness directories under `$HOME` (`~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, `~/.gemini/skills`, `~/.config/opencode/skills`, `~/.pi/agent/skills`, `~/.cursor/skills`) and links `skills/lesson`, `skills/catchup`, and `skills/mentor` into each. Running `git pull` updates every linked harness at once.

Useful options:

| Option | Effect |
| --- | --- |
| `--skill NAME` | Install specific skill(s) only (repeatable; defaults to all). `--skill mentor` includes its required `catchup` and `lesson` siblings; `--skill catchup` skips Lesson Workspace vendor assets. |
| `--target DIR` | Install into a specific skills directory instead of auto-detected harnesses (repeatable). |
| `--setup-only` | Sync `.venv/`, download vendor assets, and initialize `$MENTOR_HOME` without linking skills. |
| `--uninstall` | Remove links pointing to this repository. |
| `MENTOR_HOME=/custom/path` | Override the default `~/.mentor` state directory (environment variable). |

## How It Works

`/catchup` keeps all learning state outside your target repositories in a personal Git repository (`~/.mentor/` by default):

```text
~/.mentor/
├── competencies.md                 # Tier 1: durable cross-repo technical competencies
├── state.json                      # Machine-managed saved HEAD per repo key
└── repos/
    └── <RepoName>--<root8>.md      # Tier 2: repo understanding, open gaps, vision disagreements
```

`skills/catchup/scripts/catchup-state.py` provides three commands:
- `init`: initializes `$MENTOR_HOME`.
- `status`: returns a read-only JSON drift report against `state.json`.
- `save`: records current committed `HEAD` when `repo_file` exists, migrates `--init-<path8>` after the first commit, and commits only Mentor-managed files in `$MENTOR_HOME`.

Notes for committed repos live at `<RepoName>--<root8>.md` and match by `*--<root8>.md`. They stay linked across HTTPS/SSH switches, changed remotes, moved directories, fresh clones, and linked worktrees. Before commit 1, unborn repos use path-bound `<RepoName>--init-<path8>.md` so unrelated repos sharing a directory name never collide.

`/lesson` runs `skills/lesson/scripts/lesson-workspace.py` with two subcommands emitting JSON:
- `push --repo <path> [lesson.json]` (stdlib-only; reads from file path or stdin): validates the lesson JSON and `POST`s it directly to a running checkout server so SSE clients refresh live. If no server is running, it saves to per-repo SQLite history at `~/.cache/mentor/lessons.db` (or `MENTOR_CACHE_DIR` / platform cache dir).
- `serve --repo <path> [--open]`: reuses a running checkout server or binds `127.0.0.1` using Starlette, Uvicorn, and `sse-starlette` (auto-executing via `.venv/`). It serves `skills/lesson/scripts/workspace/` alongside read-only repository files and unified or side-by-side Git diffs. Run `python3 skills/lesson/scripts/lesson-workspace.py serve --repo <path> --open` to reopen cached lessons from the lesson header dropdown.

Two standalone packages in this `uv` workspace back `/catchup` and `/lesson`:
- [`packages/repopin`](./packages/repopin/README.md) (zero-dependency): worktree-, rename-, and pre-Git-safe repository identity and external drift checkpoints.
- [`packages/localpane`](./packages/localpane/README.md): ephemeral companion server on localhost with FastAPI-style routing, stdlib-only `push`, live SSE updates, and idle auto-exit.

The workspace inherits system colors and fonts via `Canvas`/`CanvasText` and `diff2html` theme variables.

> **Security note:** `serve` binds to `127.0.0.1` with `TrustedHostMiddleware` (`127.0.0.1`, `localhost`) and rejects cross-origin `Origin` headers on `POST /api/lesson`. Any local process can still `POST` to the loopback port, and `GET /api/file` can read any non-`.git` regular file under `--repo` (including `.gitignore`d files such as `.env`). Do not point it at directories holding secrets you do not want displayed in your browser.

## Design Principles

Mentor focuses on repository learning as AI implements code and new features. It addresses knowledge debt during AI-assisted development. When developers do not understand a system, they struggle to steer its future evolution.

Mastering the systems we create with AI keeps us at the wheel. We need to understand each system at the depth our goals require, no more and no less.

Repository learning is now the main bottleneck in AI coding. Development moves through cycles of domain design, direction, code changes, and debriefing those changes. Existing agents can take instructions and write code, yet they rarely gauge understanding or discuss updated mental models after changes arrive. Mentor balances teaching current repository state with discovering what changes will meet goals not yet present in the code.

Because a project in active development changes over time, we cannot rely on a rigid syllabus written in advance. Mastering a repository is an iterative loop where new understanding informs the next change. Learning needs to happen just in time against live files and stay one step ahead of the developer's trajectory.

The target repository is the primary source material. Lessons are shown interactively and the mentor discloses progressively, guiding discovery with focused code references, hints, and pedagogical questions. The developer's answers during real work provide natural evidence for sparse memory updates without artificial quizzes.

Disagreement with the code often signals a gap between the current implementation and the developer's vision rather than a misunderstanding. Mentor explains what the repository does today without assuming what it should do. It files vision disagreements separately from knowledge gaps.

Mentor tracks durable cross-repository skills separately from ephemeral project notes. Git commits act as lazy reconciliation checkpoints, checked against tracked commit state (`HEAD`) on turn 1, after compaction, or when commits may exist. Reconciliation stays silent on no-ops. Storing persistent state outside target repositories avoids dirty working trees, prevents leaking personal notes into shared projects, and works across linked Git worktrees.

During exploration and design, Mentor leaves repository files untouched unless asked. When the user requests changes, they stay uncommitted if the user wants to debrief the diff first.

## Testing

Run the automated test suites for both workspace packages and the Mentor skills:

```bash
uv run python -m unittest discover -s packages/repopin/tests
uv run python -m unittest discover -s packages/localpane/tests
uv run python -m unittest discover -s tests
```

## License

MIT. See [LICENSE](./LICENSE).
