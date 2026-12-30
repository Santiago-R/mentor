# Mentor

AI coding agents ship features faster than you can absorb them. Mentor is a modular global skill pack that helps you stay in command of the codebase you are building.

It ships three skills: `/lesson` and `/catchup` work standalone, and `/mentor` composes both:

- `/lesson` ([skills/lesson/SKILL.md](./skills/lesson/SKILL.md)): Interactive local HTML Lesson Workspace with live `watchfiles` + SSE updates, focused file tabs, clickable concept cards, Pygments syntax highlighting, and interactive unified/side-by-side Git diffs via `diff2html`. Opens in T3 Code's side-by-side Preview pane or any local browser.
- `/catchup` ([skills/catchup/SKILL.md](./skills/catchup/SKILL.md)): Reconciles a chat session with current Git `HEAD`, uncommitted changes, and persistent learning memory stored outside your repositories (`~/.mentor/`).
- `/mentor` ([skills/mentor/SKILL.md](./skills/mentor/SKILL.md)): Umbrella repository mentor and design partner. Composes `/catchup` and `/lesson` with Socratic teaching, progressive disclosure, and light consent-based editing.

Try prompts like these:
- `/lesson walk me through how authentication works in this repo`
- `/catchup what changed in the last three commits?`
- `/mentor let's design webhook retries before we implement them`

## Installation

Prerequisites: `git` and Python 3.11+ (optional: `uv` for faster environment setup).

Clone this repository and link the skills into your detected harness directories:

```bash
python3 install.py --init-home
```

Use `python install.py --init-home` on Windows or `./install.py --init-home` on Unix. `install.py` sets up a gitignored `.venv/` (via `uv` if installed, else `venv` + `pip`) from `pyproject.toml`, downloads SHA-256-verified `diff2html` and `highlight.js` theme assets into gitignored `skills/lesson/scripts/workspace/vendor/`, auto-detects installed harness directories under `$HOME` (`~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills`, `~/.gemini/skills`, `~/.config/opencode/skills`, `~/.pi/agent/skills`, `~/.cursor/skills`), and links `skills/lesson`, `skills/catchup`, and `skills/mentor` into each. Running `git pull` updates every linked harness at once.

Useful options:
- `python3 install.py --skill lesson` installs only specific skill(s) (repeatable; defaults to all). `--skill mentor` automatically includes its required `catchup` and `lesson` siblings.
- `python3 install.py --target ~/.claude/skills` installs into a specific skills directory (repeatable).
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

`skills/catchup/scripts/catchup-state.py` provides two commands: `status` (read-only JSON drift report against `state.json`) and `save` (records current committed `HEAD`, migrates `--unborn.md` after the first commit, and commits `$MENTOR_HOME`). Files use the real repository name plus an 8-char root-commit SHA (`<RepoName>--<root8>.md`) and are looked up by `*--<root8>.md`, so HTTPS/SSH switches, remote renames, folder renames, re-clones, and linked worktrees share the same notes.

`/lesson` runs `skills/lesson/scripts/lesson-workspace.py` on `127.0.0.1` using Starlette, Uvicorn, `watchfiles`, `sse-starlette`, and Pygments (auto-executing via `.venv/`), serving `skills/lesson/scripts/workspace/` (`index.html`, `style.css`, `app.js`, and locally installed `vendor/` `diff2html` assets) alongside read-only repository files and unified/side-by-side Git diffs. Recent lessons are cached per repository outside the repo and `~/.mentor/.git` (under `~/.cache/mentor/lessons/` or `MENTOR_CACHE_DIR`) so you can switch back to earlier walkthroughs from the top-right dropdown, or reopen them anytime via `/lesson show` or `python3 skills/lesson/scripts/lesson-workspace.py --open`. It inherits system colors and fonts by default. Put optional CSS overrides in `~/.mentor/lesson.css` (`$MENTOR_HOME/lesson.css`).

See [docs/foundation.md](./docs/foundation.md) for the design principles and rationale behind this workflow.

## Testing

Run the automated test suite for `catchup-state.py`, `lesson-workspace.py`, and `install.py` against isolated temporary repositories:

```bash
python3 -m unittest discover -s tests
```

## License

MIT. See [LICENSE](./LICENSE).
