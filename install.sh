#!/usr/bin/env bash
set -euo pipefail

# Install or uninstall the global Mentor skill across detected AI coding harnesses
# using symlinks pointing back to this repository's skills/mentor directory.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
SKILL_NAME="mentor"
SKILL_SRC="$SCRIPT_DIR/skills/$SKILL_NAME"
MENTOR_HOME="${MENTOR_HOME:-$HOME/.mentor}"

UNINSTALL="false"
INIT_HOME="false"
FORCE="false"
CUSTOM_TARGETS=()

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

Options:
  --target <dir>   Install/uninstall into a specific skills directory (repeatable).
                   If omitted, auto-detects installed harness roots under $HOME.
  --init-home      Also initialize $MENTOR_HOME (default: ~/.mentor) as a Git repo with
                   a starter competencies.md file.
  --force          Replace an existing mentor symlink pointing elsewhere.
  --uninstall      Remove installed mentor symlinks pointing to this repository.
  -h, --help       Show this help message.

Detected harness directories (when parent root exists):
  ~/.agents/skills
  ~/.claude/skills
  ~/.codex/skills
  ~/.gemini/config/skills
  ~/.gemini/skills          (only if already present)
  ~/.config/opencode/skills
  ~/.pi/agent/skills
  ~/.cursor/skills
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --target)
      [ $# -ge 2 ] || { echo "Error: --target requires a directory argument." >&2; exit 2; }
      CUSTOM_TARGETS+=("$2")
      shift 2
      ;;
    --init-home)
      INIT_HOME="true"
      shift
      ;;
    --force)
      FORCE="true"
      shift
      ;;
    --uninstall)
      UNINSTALL="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ ! -f "$SKILL_SRC/SKILL.md" ]; then
  echo "Error: skill source not found at $SKILL_SRC/SKILL.md" >&2
  exit 1
fi

discover_targets() {
  if [ ${#CUSTOM_TARGETS[@]} -gt 0 ]; then
    printf '%s\n' "${CUSTOM_TARGETS[@]}"
    return
  fi

  local found=()
  [ -d "$HOME/.agents" ] && found+=("$HOME/.agents/skills")
  [ -d "$HOME/.claude" ] && found+=("$HOME/.claude/skills")
  [ -d "$HOME/.codex" ] && found+=("$HOME/.codex/skills")
  [ -d "$HOME/.gemini" ] && found+=("$HOME/.gemini/config/skills")
  [ -d "$HOME/.gemini/skills" ] && found+=("$HOME/.gemini/skills")
  [ -d "$HOME/.config/opencode" ] && found+=("$HOME/.config/opencode/skills")
  [ -d "$HOME/.pi" ] && found+=("$HOME/.pi/agent/skills")
  [ -d "$HOME/.cursor" ] && found+=("$HOME/.cursor/skills")

  if [ ${#found[@]} -eq 0 ]; then
    found+=("$HOME/.agents/skills")
  fi

  printf '%s\n' "${found[@]}"
}

init_mentor_home() {
  mkdir -p "$MENTOR_HOME/repos"
  if [ ! -d "$MENTOR_HOME/.git" ]; then
    git -C "$MENTOR_HOME" init -q
    echo "Initialized Git repo at $MENTOR_HOME"
  fi
  if [ ! -f "$MENTOR_HOME/competencies.md" ]; then
    local today
    today="$(date -u +%Y-%m-%d)"
    cat > "$MENTOR_HOME/competencies.md" <<EOF
---
updated_at: $today
---

# General Competencies

Durable cross-repository technical understanding and mental models. Keep entries concise and evidence-based.

Solid:

Developing:

Learning Goals:
EOF
    echo "Created $MENTOR_HOME/competencies.md"
  fi
}

install_one() {
  local target_dir="$1"
  local dest="$target_dir/$SKILL_NAME"
  mkdir -p "$target_dir"

  if [ -L "$dest" ]; then
    local existing
    existing="$(readlink "$dest")"
    if [ "$existing" = "$SKILL_SRC" ]; then
      echo "Already linked: $dest -> $SKILL_SRC"
      return 0
    fi
    if [ "$FORCE" = "true" ]; then
      rm "$dest"
    else
      echo "Error: $dest points to $existing (re-run with --force to replace)." >&2
      return 1
    fi
  elif [ -e "$dest" ]; then
    echo "Error: $dest already exists as a regular file or directory; refusing to overwrite." >&2
    return 1
  fi

  ln -s "$SKILL_SRC" "$dest"
  echo "Linked: $dest -> $SKILL_SRC"
}

uninstall_one() {
  local target_dir="$1"
  local dest="$target_dir/$SKILL_NAME"

  if [ -L "$dest" ]; then
    local existing
    existing="$(readlink "$dest")"
    if [ "$existing" = "$SKILL_SRC" ] || [ "$FORCE" = "true" ]; then
      rm "$dest"
      echo "Removed: $dest"
    else
      echo "Skipped: $dest points elsewhere ($existing)"
    fi
  elif [ -e "$dest" ]; then
    echo "Skipped: $dest is not a symlink"
  else
    echo "Not installed: $dest"
  fi
}

TARGETS=()
while IFS= read -r line; do
  [ -n "$line" ] && TARGETS+=("$line")
done < <(discover_targets)

status=0
for dir in "${TARGETS[@]}"; do
  if [ "$UNINSTALL" = "true" ]; then
    uninstall_one "$dir" || status=1
  else
    install_one "$dir" || status=1
  fi
done

if [ "$UNINSTALL" = "false" ] && [ "$INIT_HOME" = "true" ]; then
  init_mentor_home
fi

exit "$status"
