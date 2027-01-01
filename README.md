# Mentor

AI coding agents ship features faster than you can absorb them. Mentor is a modular global skill pack that helps you stay in command of the codebase you are building.

Mentor ships two skills. `/lesson` works standalone. `/mentor` composes `/lesson`:

- `/lesson` ([skills/lesson/SKILL.md](./skills/lesson/SKILL.md)): Local HTML Lesson Workspace with focused file tabs, clickable concept cards, live SSE updates via `push`, syntax-highlighted files, and unified or side-by-side Git diffs using `diff2html` and `highlight.js`. Opens in T3 Code's side-by-side Preview pane or any local browser.
- `/mentor` ([skills/mentor/SKILL.md](./skills/mentor/SKILL.md)): Repository mentor and design partner with Socratic teaching, progressive disclosure, light consent-based editing, natural live-code/Git awareness, and sparse external learning memory in `~/.mentor/`.

Try prompts like these:
- `/lesson walk me through how authentication works in this repo`
- `/mentor let's design webhook retries before we implement them`

## Installation

Prerequisites: `git`, Python 3.12+, and [`uv`](https://docs.astral.sh/uv/).

Clone this repository and link the skills into your detected harness directories:

```bash
python3 install.py
```

Use `python install.py` on Windows or `./install.py` on Unix. The installer syncs a shared gitignored `.venv/` from `uv.lock` via `uv sync --frozen --no-dev`, installs the `repopin` CLI on `PATH` via `uv tool install --editable --force packages/repopin`, and downloads SHA-256-verified `diff2html` and `highlight.js` files listed in `skills/lesson/scripts/workspace/vendor-manifest.json` into gitignored `skills/lesson/scripts/workspace/vendor/`. By default it links `skills/lesson` and `skills/mentor` into `~/.agents/skills`, plus `$CLAUDE_CONFIG_DIR/skills` (`~/.claude/skills`) and `~/.gemini/config/skills` when those config directories exist, and prunes dangling symlinks pointing into removed skills in this repository. Pass `--target DIR` to link into any other harness directory. Running `git pull` updates every linked harness at once.

Useful options:

| Option | Effect |
| --- | --- |
| `--skill NAME` | Install specific skill(s) only (repeatable; defaults to all). `--skill mentor` includes its required `lesson` sibling. |
| `--target DIR` | Install into a specific skills directory instead of auto-detected harnesses (repeatable). |
| `--setup-only` | Sync `.venv/`, install `repopin` CLI, and download vendor assets without linking skills (cannot be combined with `--target`, `--skill`, or `--uninstall`). |
| `--uninstall` | Remove skill links pointing to this repository. |
| `MENTOR_HOME=/custom/path` | Override the default `~/.mentor` memory directory (environment variable). |

## How It Works

`/mentor` stores durable learning memory lazily as plain Markdown outside your target repositories (`~/.mentor/` by default):

```text
~/.mentor/
├── competencies.md             # Tier 1: durable cross-repo technical competencies
└── repos/
    └── <root12>/
        └── notes.md            # Tier 2: repo understanding, open gaps, vision disagreements
```

`/mentor` runs `repopin` to get `root_short` (`<root12>`) and `name`, skipping per-repo notes until a repository has its first commit. The directory layout is deterministic across renames, clones, worktrees, remote switches, and unrelated-history merges without scanning or renaming note files. Rather than maintaining commit checkpoints, `/mentor` checks live files and native `git status`, `git diff`, or `git log` whenever code may have shifted and prunes stale entries as it goes.

`/lesson` runs `skills/lesson/scripts/lesson-workspace.py` with two subcommands emitting JSON against a single shared localhost hub on `127.0.0.1:26644` (overridable via `--port`), serving each registered checkout at a stable URL `http://127.0.0.1:26644/p/<pane12>/`:
- `push --repo <path> [--port N] [lesson.json]` (reads from file path or stdin): registers the checkout in `localpane`'s SQLite store (`~/.cache/lesson/state.db` or `LESSON_CACHE_DIR`), validates the lesson JSON, pushes it live over SSE if the hub is already running, or saves it and spawns the detached hub automatically. Returns `{"status": "pushed", "running": true, "port": 26644, "path": "/p/<pane12>/", "url": "http://127.0.0.1:26644/p/<pane12>/", "reused": ...}`.
- `serve --repo <path> [--port N] [--daemon] [--open]`: registers the checkout and reuses the running hub or binds `127.0.0.1:26644` using Starlette, Uvicorn, and `sse-starlette`. It serves `skills/lesson/scripts/workspace/` alongside read-only repository files and unified or side-by-side Git diffs. Run `python3 skills/lesson/scripts/lesson-workspace.py serve --repo <path> --daemon --open` to reopen cached lessons from the lesson header dropdown.

Each checkout's lesson history is keyed directly by its `checkout_root` (`pane_id`), so pre-Git, unborn, and committed checkouts keep the same URL and history without migration.

Two standalone packages in this `uv` workspace back `/mentor` and `/lesson`:
- [`packages/repopin`](./packages/repopin/README.md) (zero-dependency): worktree-, rename-, merge-, and pre-Git-safe repository identity (`identify()` and `repopin` CLI).
- [`packages/localpane`](./packages/localpane/README.md): single-hub-per-app companion server on localhost with `/p/<pane12>/` instance routing, SQLite `instances` + history keyed by `pane_id`, scoped `/events` SSE, stdlib-only `push`, exact same-origin protection, detached startup, and idle auto-exit.

The workspace inherits system colors and fonts via `Canvas`/`CanvasText` and `diff2html` theme variables.

> **Security note:** `serve` binds to `127.0.0.1` with `TrustedHostMiddleware` (`127.0.0.1`, `localhost`), enforces exact same-origin (`http://<host>`) on all mutating HTTP methods, and requires `Content-Type: application/json` on `POST /p/<pane12>/api/state` to block cross-site browser writes. Any local process running on the same machine can still `POST` to `/p/<pane12>/api/state`, and `GET /p/<pane12>/api/file` can read any non-`.git` regular file under a registered checkout (including `.gitignore`d files such as `.env`). Do not point it at directories holding secrets you do not want displayed in your browser.

## Design Principles

Mentor focuses on repository learning as AI implements code and new features. It addresses knowledge debt during AI-assisted development. When developers do not understand a system, they struggle to steer its future evolution.

Mastering the systems we create with AI keeps us at the wheel. We need to understand each system at the depth our goals require, no more and no less.

Repository learning is now the main bottleneck in AI coding. Development moves through cycles of domain design, direction, code changes, and debriefing those changes. Existing agents can take instructions and write code, yet they rarely gauge understanding or discuss updated mental models after changes arrive. Mentor balances teaching current repository state with discovering what changes will meet goals not yet present in the code.

Because a project in active development changes over time, we cannot rely on a rigid syllabus written in advance. Mastering a repository is an iterative loop where new understanding informs the next change. Learning needs to happen just in time against live files and stay one step ahead of the developer's trajectory.

The target repository is the primary source material. Lessons are shown interactively and the mentor discloses progressively, guiding discovery with focused code references, hints, and pedagogical questions. The developer's answers during real work provide natural evidence for sparse memory updates without artificial quizzes.

Disagreement with the code often signals a gap between the current implementation and the developer's vision rather than a misunderstanding. Mentor explains what the repository does today without assuming what it should do. It files vision disagreements separately from knowledge gaps.

Mentor tracks durable cross-repository skills separately from ephemeral project notes. Instead of formal checkpoint watermarks, it stays grounded in live code and native Git (`git status`, `git diff`, `git log`), pruning stale notes naturally as the codebase evolves. Storing persistent memory outside target repositories avoids dirty working trees, prevents leaking personal notes into shared projects, and works across linked Git worktrees.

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
