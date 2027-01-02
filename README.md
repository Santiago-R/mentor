# Mentor

AI coding agents ship features faster than you can absorb them. `/mentor` ([skills/mentor/SKILL.md](./skills/mentor/SKILL.md)) keeps you in command of the code you build. It helps you understand live code at the depth your goal needs, debrief changes, or plan next steps.

```text
/mentor explain this repo
/mentor let's improve the data pipeline
/mentor debrief uncommitted changes
```

What to expect:

- Answers directly from live files and Git state with `file:line` pointers, revealing detail step by step.
- Opens an interactive pane for a visual walkthrough (syntax-highlighted files, guided steps, git diffs).
- Treats disagreement with current behavior as a design gap to evaluate.
- Leaves repository files untouched during exploration and design.
- Stores sparse learning notes outside your repositories at `~/.mentor/competencies.md` and `~/.mentor/repos/<root12>/notes.md` (set `MENTOR_HOME` to override).

## Installation

Prerequisites: `git`, Python 3.12+, and [`uv`](https://docs.astral.sh/uv/).

```bash
python3 install.py
```

By default, skills link into `~/.agents/skills`, plus `$CLAUDE_CONFIG_DIR/skills` (`~/.claude/skills`) and `~/.gemini/config/skills` when present. `git pull` updates every linked harness at once.

| Option | Effect |
| --- | --- |
| `--skill NAME` | Install or uninstall specific skill(s) (repeatable). `mentor` includes `lesson`. |
| `--target DIR` | Link into a specific skills directory instead of defaults (repeatable). |
| `--setup-only` | Set up `.venv/`, `repopin`, and frontend assets without linking skills. |
| `--uninstall` | Remove skill links pointing to this repository. |
| `MENTOR_HOME` | Override the `~/.mentor` memory directory. |

> **Security:** The local browser workspace binds to `127.0.0.1`. It can read any non-`.git` file under the target directory (including `.env`), and any local process can push state to it.

## Standalone Components

`/lesson` ([skills/lesson/SKILL.md](./skills/lesson/SKILL.md)) also works on its own for interactive walkthroughs and diff debriefs without mentoring:

```text
/lesson walk me through how authentication works in this repo
```

Two standalone packages back the skills:

- [`repopin`](./packages/repopin/README.md): returns a stable ID for any Git repository across renames, clones, worktrees, remote changes, and merges.
- [`localpane`](./packages/localpane/README.md): gives any CLI tool or script a live localhost browser UI with SSE updates and per-key history.

## Future Directions

- Different lesson surface. Experiment with co-scrolling narrative beats beside a sticky code pane that updates files, diffs, and highlights as you scroll. Add concrete execution traces and focused code references ("show, don't tell") alongside highlighted code.
- Pull-based interactive lessons. Add user-fillable fields in `/lesson` for prediction checks, line questions, and Anki review cards backed by `~/.mentor/`. The browser saves answers locally and the agent pulls them on your next chat turn.

## Testing

```bash
uv run python -W error::DeprecationWarning -m unittest discover -s packages/repopin/tests -v
uv run python -W error::DeprecationWarning -m unittest discover -s packages/localpane/tests -v
uv run python -W error::DeprecationWarning -m unittest discover -s tests -v
```

## License

MIT. See [LICENSE](./LICENSE).
