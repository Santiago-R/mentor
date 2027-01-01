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

Use `python install.py` on Windows or `./install.py` on Unix. The installer syncs a shared gitignored `.venv/` from `uv.lock` via `uv sync --frozen --no-dev` and downloads SHA-256-verified `diff2html` and `highlight.js` files listed in `skills/lesson/scripts/workspace/vendor-manifest.json` into gitignored `skills/lesson/scripts/workspace/vendor/`. It initializes `$MENTOR_HOME` (`~/.mentor/` by default) with `competencies.md`, `state.json`, and `repos/`. It then detects harness directories under `$HOME` (`~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, `~/.gemini/skills`, `~/.config/opencode/skills`, `~/.pi/agent/skills`, `~/.cursor/skills`) and links `skills/lesson`, `skills/catchup`, and `skills/mentor` into each. Running `git pull` updates every linked harness at once.

Useful options:

| Option | Effect |
| --- | --- |
| `--skill NAME` | Install specific skill(s) only (repeatable; defaults to all). `--skill mentor` includes its required `catchup` and `lesson` siblings; `--skill catchup` skips Lesson Workspace vendor assets. |
| `--target DIR` | Install into a specific skills directory instead of auto-detected harnesses (repeatable). |
| `--setup-only` | Sync `.venv/`, download vendor assets, and initialize `$MENTOR_HOME` without linking skills (cannot be combined with `--target`, `--skill`, or `--uninstall`). |
| `--uninstall` | Remove links pointing to this repository. |
| `MENTOR_HOME=/custom/path` | Override the default `~/.mentor` state directory (environment variable). |

## How It Works

`/catchup` keeps all learning state as plain files outside your target repositories (`~/.mentor/` by default):

```text
~/.mentor/
├── competencies.md                 # Tier 1: durable cross-repo technical competencies
├── state.json                      # Machine-managed saved HEAD keyed by immutable stable_id
└── repos/
    └── <RepoName>--<root12>.md     # Tier 2: repo understanding, open gaps, vision disagreements
```

`skills/catchup/scripts/catchup-state.py` provides three commands:
- `init`: creates `repos/`, `competencies.md`, and `state.json` under `$MENTOR_HOME`.
- `status`: returns a read-only JSON drift report against `state.json` (supports plain pre-Git directories as well as Git repos).
- `save`: records current committed `HEAD` in `state.json` when `repo_file` exists, and migrates pre-commit `--init-<path12>.md` notes and `path:<id>` checkpoints to `git:<root12>` after commit 1.

Because `state.json` is keyed strictly by immutable `stable_id` (`git:<root12>` or `path:<path12>`), renaming a repo directory or a note file never loses its checkpoint. Committed repos match notes by `*--<root12>.md` across HTTPS/SSH switches, changed remotes, moved directories, fresh clones, linked worktrees, and unrelated-history merges. Unborn and pre-Git directories use path-bound `<RepoName>--init-<path12>.md` so unrelated folders sharing a name never collide.

`/lesson` runs `skills/lesson/scripts/lesson-workspace.py` with two subcommands emitting JSON against a single shared localhost hub on `127.0.0.1:26644` (overridable via `--port`), serving each registered checkout at a stable URL `http://127.0.0.1:26644/p/<pane12>/`:
- `push --repo <path> [--port N] [lesson.json]` (reads from file path or stdin): registers the checkout in `localpane`'s SQLite store (`~/.cache/lesson/state.db` or `LESSON_CACHE_DIR`), validates the lesson JSON, pushes it live over SSE if the hub is already running, or saves it and spawns the detached hub automatically. Returns `{"status": "pushed", "running": true, "port": 26644, "path": "/p/<pane12>/", "url": "http://127.0.0.1:26644/p/<pane12>/", "reused": ...}`.
- `serve --repo <path> [--port N] [--daemon] [--open]`: registers the checkout and reuses the running hub or binds `127.0.0.1:26644` using Starlette, Uvicorn, and `sse-starlette`. It serves `skills/lesson/scripts/workspace/` alongside read-only repository files and unified or side-by-side Git diffs. Run `python3 skills/lesson/scripts/lesson-workspace.py serve --repo <path> --daemon --open` to reopen cached lessons from the lesson header dropdown.

Pre-commit lesson history stored under `path:<path12>` migrates automatically to `git:<root12>` after commit 1.

Two standalone packages in this `uv` workspace back `/catchup` and `/lesson`:
- [`packages/repopin`](./packages/repopin/README.md) (zero-dependency): worktree-, rename-, merge-, and pre-Git-safe repository identity and external drift checkpoints keyed by `stable_id`.
- [`packages/localpane`](./packages/localpane/README.md): single-hub-per-app companion server on localhost with `/p/<pane12>/` instance routing, SQLite `instances` + history, scoped `/events` SSE, stdlib-only `push`, exact same-origin protection, detached startup, and idle auto-exit.

The workspace inherits system colors and fonts via `Canvas`/`CanvasText` and `diff2html` theme variables.

> **Security note:** `serve` binds to `127.0.0.1` with `TrustedHostMiddleware` (`127.0.0.1`, `localhost`), enforces exact same-origin (`http://<host>`) on all mutating HTTP methods, and requires `Content-Type: application/json` on `POST /p/<pane12>/api/state` to block cross-site browser writes. Any local process running on the same machine can still `POST` to `/p/<pane12>/api/state`, and `GET /p/<pane12>/api/file` can read any non-`.git` regular file under a registered checkout (including `.gitignore`d files such as `.env`). Do not point it at directories holding secrets you do not want displayed in your browser.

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
uv run python -W error::DeprecationWarning -m unittest discover -s packages/repopin/tests -v
uv run python -W error::DeprecationWarning -m unittest discover -s packages/localpane/tests -v
uv run python -W error::DeprecationWarning -m unittest discover -s tests -v
```

## License

MIT. See [LICENSE](./LICENSE).
