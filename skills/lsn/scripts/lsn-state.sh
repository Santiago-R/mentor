#!/usr/bin/env bash
set -euo pipefail

# LSN state helper: deterministic repo-key resolution, lazy reconciliation
# drift detection (repo-level and thread-level), initialization, and safe
# auto-commits inside $LSN_HOME (never mutating the target repository).

LSN_HOME="${LSN_HOME:-$HOME/.lsn}"
TARGET_DIR=""

usage() {
  cat <<'EOF' >&2
Usage:
  lsn-state.sh [--repo <path>] status [thread-head]
  lsn-state.sh [--repo <path>] init
  lsn-state.sh [--repo <path>] commit [message]

Environment:
  LSN_HOME   Override state directory (default: ~/.lsn)
EOF
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --repo)
      [ $# -ge 2 ] || usage
      TARGET_DIR="$2"
      shift 2
      ;;
    -h|--help)
      usage
      ;;
    *)
      break
      ;;
  esac
done

[ $# -ge 1 ] || usage
CMD="$1"
shift

git_target() {
  if [ -n "$TARGET_DIR" ]; then
    git -C "$TARGET_DIR" "$@"
  else
    git "$@"
  fi
}

sanitize_slug() {
  printf '%s' "$1" \
    | tr '[:upper:]' '[:lower:]' \
    | sed -E 's/[^a-z0-9._-]+/-/g; s/^-+//; s/-+$//'
}

normalize_remote_url() {
  local url="$1"
  # Strip scheme (https://, http://, ssh://, git://)
  url="$(printf '%s' "$url" | sed -E 's#^[a-zA-Z][a-zA-Z0-9+.-]*://##')"
  # Strip optional userinfo (git@, user:pass@)
  url="$(printf '%s' "$url" | sed -E 's#^[^/@]+@##')"
  # Drop numeric port (host:2222/path -> host/path), then convert SCP colon (host:owner/repo -> host/owner/repo)
  url="$(printf '%s' "$url" | sed -E 's#^([^/:]+):[0-9]+/#\1/#; s#^([^/:]+):#\1/#')"
  # Lowercase, strip trailing slashes and optional .git suffix
  url="$(printf '%s' "$url" | tr '[:upper:]' '[:lower:]' | sed -E 's#/+$##; s#\.git$##')"
  # Convert slashes to -- and sanitize remaining characters
  printf '%s' "$url" \
    | sed -E 's#/+#--#g; s/[^a-z0-9._-]+/-/g; s/^-+//; s/-+$//'
}

resolve_repo_identity() {
  if ! TOPLEVEL="$(git_target rev-parse --show-toplevel 2>/dev/null)"; then
    echo "Error: not inside a Git repository." >&2
    exit 1
  fi

  local common_dir_raw
  common_dir_raw="$(git_target rev-parse --git-common-dir)"
  if [[ "$common_dir_raw" = /* ]]; then
    COMMON_DIR="$(cd "$common_dir_raw" && pwd -P)"
  else
    local base_dir="${TARGET_DIR:-$PWD}"
    COMMON_DIR="$(cd "$base_dir/$common_dir_raw" && pwd -P)"
  fi

  if [ "$(basename "$COMMON_DIR")" = ".git" ]; then
    REPO_NAME="$(basename "$(dirname "$COMMON_DIR")")"
  else
    REPO_NAME="$(basename "$COMMON_DIR" .git)"
  fi

  REMOTE_URL="$(git_target remote get-url origin 2>/dev/null || true)"
  if [ -n "$REMOTE_URL" ]; then
    REPO_KEY="$(normalize_remote_url "$REMOTE_URL")"
  else
    local root_commit
    root_commit="$(git_target rev-list --max-parents=0 HEAD 2>/dev/null | tail -n 1 || true)"
    local safe_name
    safe_name="$(sanitize_slug "$REPO_NAME")"
    [ -n "$safe_name" ] || safe_name="repo"
    if [ -n "$root_commit" ]; then
      REPO_KEY="${safe_name}--${root_commit:0:8}"
    else
      REPO_KEY="${safe_name}--unborn"
    fi
  fi

  REPO_DIR="$LSN_HOME/repos/$REPO_KEY"
  COMPETENCIES_FILE="$LSN_HOME/competencies.md"
  GRAPH_FILE="$REPO_DIR/graph.md"
  KNOWLEDGE_FILE="$REPO_DIR/knowledge.md"
}

read_frontmatter_field() {
  local file="$1"
  local key="$2"
  [ -f "$file" ] || return 0
  awk -v k="$key" '
    NR == 1 {
      if ($0 ~ /^---[[:space:]]*$/) { in_fm = 1; next }
      exit
    }
    in_fm && $0 ~ /^---[[:space:]]*$/ { exit }
    in_fm && $0 ~ ("^[[:space:]]*" k "[[:space:]]*:") {
      sub("^[[:space:]]*" k "[[:space:]]*:[[:space:]]*", "")
      gsub(/^[[:space:]"'"'"']+|[[:space:]"'"'"']+$/, "")
      print
      exit
    }
  ' "$file"
}

print_drift_section() {
  local prefix="$1"
  local base_sha="$2"
  local head_sha="$3"

  if [ -z "$head_sha" ]; then
    echo "${prefix}_DRIFT=unborn"
    return
  fi

  if [ -z "$base_sha" ] || [ "$base_sha" = "unborn" ]; then
    echo "${prefix}_DRIFT=uninitialized"
    return
  fi

  if ! git_target cat-file -e "${base_sha}^{commit}" 2>/dev/null; then
    echo "${prefix}_DRIFT=unreachable"
    return
  fi

  local base_full
  base_full="$(git_target rev-parse --verify "${base_sha}^{commit}")"

  if [ "$base_full" = "$head_sha" ]; then
    echo "${prefix}_DRIFT=none"
    return
  fi

  local drift_kind="diverged"
  if git_target merge-base --is-ancestor "$base_full" "$head_sha" 2>/dev/null; then
    drift_kind="behind"
  fi
  echo "${prefix}_DRIFT=${drift_kind}"

  if [ "$drift_kind" = "behind" ]; then
    echo "${prefix}_COMMITS_BEGIN"
    git_target log --oneline -n 20 "${base_full}..${head_sha}" 2>/dev/null || true
    echo "${prefix}_COMMITS_END"
  fi

  echo "${prefix}_DIFF_STAT_BEGIN"
  git_target diff --stat "${base_full}..${head_sha}" 2>/dev/null || true
  echo "${prefix}_DIFF_STAT_END"
}

cmd_status() {
  local thread_head="${1:-}"
  resolve_repo_identity

  local head_full=""
  local head_short=""
  local branch=""
  if git_target rev-parse --verify HEAD >/dev/null 2>&1; then
    head_full="$(git_target rev-parse HEAD)"
    head_short="$(git_target rev-parse --short HEAD)"
    branch="$(git_target symbolic-ref --short HEAD 2>/dev/null || echo "(detached)")"
  else
    branch="$(git_target symbolic-ref --short HEAD 2>/dev/null || echo "(unborn)")"
  fi

  local dirty="false"
  local dirty_summary=""
  if dirty_summary="$(git_target status --short 2>/dev/null)" && [ -n "$dirty_summary" ]; then
    dirty="true"
  fi

  local initialized="false"
  local reconciled_head=""
  if [ -f "$GRAPH_FILE" ]; then
    initialized="true"
    reconciled_head="$(read_frontmatter_field "$GRAPH_FILE" "reconciled_head")"
  fi

  echo "LSN_HOME=$LSN_HOME"
  echo "COMPETENCIES_FILE=$COMPETENCIES_FILE"
  echo "REPO_NAME=$REPO_NAME"
  echo "REPO_KEY=$REPO_KEY"
  echo "REPO_TOPLEVEL=$TOPLEVEL"
  echo "REMOTE_URL=$REMOTE_URL"
  echo "REPO_DIR=$REPO_DIR"
  echo "GRAPH_FILE=$GRAPH_FILE"
  echo "KNOWLEDGE_FILE=$KNOWLEDGE_FILE"
  echo "INITIALIZED=$initialized"
  echo "BRANCH=$branch"
  echo "HEAD=$head_full"
  echo "HEAD_SHORT=$head_short"
  echo "DIRTY=$dirty"
  echo "RECONCILED_HEAD=$reconciled_head"

  if [ "$dirty" = "true" ]; then
    echo "DIRTY_FILES_BEGIN"
    printf '%s\n' "$dirty_summary" | head -n 30
    echo "DIRTY_FILES_END"
  fi

  print_drift_section "REPO" "$reconciled_head" "$head_full"

  if [ -n "$thread_head" ]; then
    echo "THREAD_HEAD=$thread_head"
    print_drift_section "THREAD" "$thread_head" "$head_full"
  fi
}

cmd_init() {
  resolve_repo_identity
  mkdir -p "$REPO_DIR"

  if [ ! -d "$LSN_HOME/.git" ]; then
    git -C "$LSN_HOME" init -q
  fi

  if [ ! -f "$COMPETENCIES_FILE" ]; then
    local today
    today="$(date -u +%Y-%m-%d)"
    cat > "$COMPETENCIES_FILE" <<EOF
---
updated_at: $today
---

# General Competencies

Durable, cross-repository technical understanding and mental models. Keep entries concise and evidence-based.

## Solid

## Developing

## Learning Goals
EOF
  fi

  echo "LSN_HOME=$LSN_HOME"
  echo "REPO_KEY=$REPO_KEY"
  echo "REPO_DIR=$REPO_DIR"
  echo "COMPETENCIES_FILE=$COMPETENCIES_FILE"
  echo "GRAPH_FILE=$GRAPH_FILE"
  echo "KNOWLEDGE_FILE=$KNOWLEDGE_FILE"
}

cmd_commit() {
  local message="${1:-lsn: update learning state}"

  if [ ! -d "$LSN_HOME/.git" ]; then
    echo "LSN_COMMIT=skipped_not_git_repo"
    return 0
  fi

  if [ -z "$(git -C "$LSN_HOME" status --porcelain 2>/dev/null)" ]; then
    echo "LSN_COMMIT=noop"
    return 0
  fi

  git -C "$LSN_HOME" add -A

  local git_args=()
  if ! git -C "$LSN_HOME" config user.name >/dev/null 2>&1; then
    git_args+=(-c user.name="LSN")
  fi
  if ! git -C "$LSN_HOME" config user.email >/dev/null 2>&1; then
    git_args+=(-c user.email="lsn@local")
  fi

  git -C "$LSN_HOME" "${git_args[@]}" commit -q -m "$message"
  echo "LSN_COMMIT=committed"
  echo "LSN_COMMIT_SHA=$(git -C "$LSN_HOME" rev-parse --short HEAD)"
}

case "$CMD" in
  status)
    cmd_status "${1:-}"
    ;;
  init)
    cmd_init
    ;;
  commit)
    cmd_commit "${1:-}"
    ;;
  *)
    usage
    ;;
esac
