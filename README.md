# Mentor

AI coding agents ship features faster than you can absorb them. Mentor is a modular global skill pack that helps you stay in command of the codebase you are building.

It ships three skills: `/lesson` and `/catchup` work standalone, and `/mentor` composes both:

- `/lesson` ([skills/lesson/SKILL.md](./skills/lesson/SKILL.md)): Interactive local HTML Lesson Workspace with live SSE updates via `push`, focused file tabs, clickable concept cards, and syntax-highlighted files plus interactive unified/side-by-side Git diffs powered by `diff2html` and its bundled `highlight.js`. Opens in T3 Code's side-by-side Preview pane or any local browser.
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

Use `python install.py` on Windows or `./install.py` on Unix. `install.py` syncs a gitignored `.venv/` from the tracked `uv.lock` via `uv sync --frozen --no-dev`, downloads SHA-256-verified `diff2html` and `highlight.js` theme assets into gitignored `skills/lesson/scripts/workspace/vendor/`, initializes `$MENTOR_HOME` (`~/.mentor/` by default) as a Git repository with `competencies.md` and `state.json`, auto-detects installed harness directories under `$HOME` (`~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, `~/.gemini/skills`, `~/.config/opencode/skills`, `~/.pi/agent/skills`, `~/.cursor/skills`), and links `skills/lesson`, `skills/catchup`, and `skills/mentor` into each. Running `git pull` updates every linked harness at once.

Useful options:
- `python3 install.py --skill lesson` installs only specific skill(s) (repeatable; defaults to all). `--skill mentor` automatically includes its required `catchup` and `lesson` siblings.
- `python3 install.py --skill catchup` links only `/catchup` and initializes `$MENTOR_HOME` without downloading Lesson Workspace vendor assets.
- `python3 install.py --target ~/.claude/skills` installs into a specific skills directory (repeatable).
- `python3 install.py --setup-only` installs `.venv/`, downloads vendor assets, and initializes `$MENTOR_HOME` without linking skills.
- `python3 install.py --uninstall` removes links pointing to this repository.
- `MENTOR_HOME=/custom/path` overrides the default `~/.mentor` state directory.

## How It Works

`/catchup` keeps all learning state outside your target repositories in a personal Git repository (`~/.mentor/` by default):

```text
~/.mentor/
├── competencies.md                 # Tier 1: durable cross-repo technical competencies
├── state.json                      # Machine-managed saved HEAD per repo key
└── repos/
    └── <RepoName>--<root8>.md      # Tier 2: repo understanding, open gaps, vision disagreements
```

`skills/catchup/scripts/catchup-state.py` provides three commands: `init` (initializes `$MENTOR_HOME`), `status` (read-only JSON drift report against `state.json`), and `save` (records current committed `HEAD` when `repo_file` exists, migrates `--init-<path8>` after the first commit, and commits only Mentor-managed files in `$MENTOR_HOME`). Committed repos use `<RepoName>--<root8>.md` and are looked up by `*--<root8>.md`, so HTTPS/SSH switches, remote renames, folder renames, re-clones, and linked worktrees share the same notes. Unborn repos use path-bound `<RepoName>--init-<path8>.md` until commit 1 so unrelated repos sharing a folder name never collide.

`/lesson` runs `skills/lesson/scripts/lesson-workspace.py` with two subcommands emitting JSON:
- `push --repo <path> [lesson.json]` (stdlib-only; reads from file path or stdin): validates the lesson JSON, `POST`s it directly to a running checkout server so SSE clients refresh live, or saves it to per-repo SQLite history at `~/.cache/mentor/lessons.db` (or `MENTOR_CACHE_DIR` / platform cache dir) if no server is running.
- `serve --repo <path> [--open]`: reuses a running checkout server or binds `127.0.0.1` using Starlette, Uvicorn, and `sse-starlette` (auto-executing via `.venv/`), serving `skills/lesson/scripts/workspace/` alongside read-only repository files and unified/side-by-side Git diffs. Run `python3 skills/lesson/scripts/lesson-workspace.py serve --repo <path> --open` to reopen cached lessons from the lesson header dropdown (run inside the target repo or pass `--repo <path>`).

Both `/catchup` and `/lesson` are powered by two standalone `uv` workspace packages under `packages/`:
- [`packages/repopin`](./packages/repopin/README.md) (zero-dependency): worktree-, rename-, and pre-Git-safe repository identity and external commit drift checkpoints.
- [`packages/localpane`](./packages/localpane/README.md): ephemeral localhost companion server with FastAPI-style routing, stdlib-only `push`, live SSE updates, and idle auto-exit.

The workspace inherits system colors and fonts via `Canvas`/`CanvasText` and `diff2html` theme variables.

> **Security note:** `serve` binds to `127.0.0.1` with `TrustedHostMiddleware` (`127.0.0.1`, `localhost`) and rejects cross-origin `Origin` headers on `POST /api/lesson`, but any local process can `POST` to the loopback port and `GET /api/file` can read any non-`.git` regular file under `--repo` — including `.gitignore`d files such as `.env`. Do not point it at directories holding sensitive secrets you do not want displayed in your browser.

See [docs/foundation.md](./docs/foundation.md) for the design principles and rationale behind this workflow.

## Testing

Run the automated test suites for both workspace packages and the Mentor skills:

```bash
uv run python -m unittest discover -s packages/repopin/tests
uv run python -m unittest discover -s packages/localpane/tests
uv run python -m unittest discover -s tests
```

## License

MIT. See [LICENSE](./LICENSE).
