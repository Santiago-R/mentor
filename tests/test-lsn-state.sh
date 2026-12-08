#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
STATE_SH="$ROOT_DIR/skills/lsn/scripts/lsn-state.sh"
INSTALL_SH="$ROOT_DIR/install.sh"

TMP_BASE="$(mktemp -d)"
trap 'rm -rf "$TMP_BASE"' EXIT

PASS=0
FAIL=0

assert_eq() {
  local label="$1"
  local actual="$2"
  local expected="$3"
  if [ "$actual" = "$expected" ]; then
    echo "PASS: $label"
    PASS=$((PASS + 1))
  else
    echo "FAIL: $label" >&2
    echo "  expected: [$expected]" >&2
    echo "  actual:   [$actual]" >&2
    FAIL=$((FAIL + 1))
  fi
}

assert_contains() {
  local label="$1"
  local haystack="$2"
  local needle="$3"
  if printf '%s' "$haystack" | grep -Fq -- "$needle"; then
    echo "PASS: $label"
    PASS=$((PASS + 1))
  else
    echo "FAIL: $label" >&2
    echo "  expected output to contain: [$needle]" >&2
    echo "  actual output:" >&2
    printf '%s\n' "$haystack" >&2
    FAIL=$((FAIL + 1))
  fi
}

field() {
  local output="$1"
  local key="$2"
  printf '%s\n' "$output" | awk -F= -v k="$key" '$1 == k { sub(/^[^=]*=/, ""); print; exit }'
}

make_git_repo() {
  local dir="$1"
  mkdir -p "$dir"
  git -C "$dir" init -q -b main
  git -C "$dir" config user.name "Test User"
  git -C "$dir" config user.email "test@example.com"
}

export LSN_HOME="$TMP_BASE/lsn-home"

# 1. Unborn local-only repo
REPO_LOCAL="$TMP_BASE/MyLocalApp"
make_git_repo "$REPO_LOCAL"
OUT="$("$STATE_SH" --repo "$REPO_LOCAL" status)"
assert_eq "unborn local repo key" "$(field "$OUT" REPO_KEY)" "mylocalapp--unborn"
assert_eq "unborn repo drift" "$(field "$OUT" REPO_DRIFT)" "unborn"
assert_eq "unborn initialized=false" "$(field "$OUT" INITIALIZED)" "false"

OUT_UNBORN_THREAD="$("$STATE_SH" --repo "$REPO_LOCAL" status unborn)"
assert_eq "unborn thread drift with unborn anchor" "$(field "$OUT_UNBORN_THREAD" THREAD_DRIFT)" "unborn"

# 2. First commit on local-only repo + worktree parity + subdirectory parity
mkdir -p "$REPO_LOCAL/src/auth" "$REPO_LOCAL/src/storage"
printf 'auth v1\n' > "$REPO_LOCAL/src/auth/index.txt"
printf 'storage v1\n' > "$REPO_LOCAL/src/storage/index.txt"
git -C "$REPO_LOCAL" add -A
git -C "$REPO_LOCAL" commit -q -m "initial commit"
C1="$(git -C "$REPO_LOCAL" rev-parse HEAD)"
C1_SHORT="$(git -C "$REPO_LOCAL" rev-parse --short HEAD)"

OUT_MAIN="$("$STATE_SH" --repo "$REPO_LOCAL" status)"
KEY_MAIN="$(field "$OUT_MAIN" REPO_KEY)"
assert_eq "local repo key uses root commit" "$KEY_MAIN" "mylocalapp--${C1:0:8}"
assert_eq "uninitialized repo drift" "$(field "$OUT_MAIN" REPO_DRIFT)" "uninitialized"

OUT_FIRST_FROM_UNBORN="$("$STATE_SH" --repo "$REPO_LOCAL" status unborn)"
assert_eq "first commit with unborn thread anchor is uninitialized" "$(field "$OUT_FIRST_FROM_UNBORN" THREAD_DRIFT)" "uninitialized"

OUT_SUB="$("$STATE_SH" --repo "$REPO_LOCAL/src/auth" status)"
assert_eq "subdirectory resolves identical repo key" "$(field "$OUT_SUB" REPO_KEY)" "$KEY_MAIN"

WT_DIR="$TMP_BASE/completely-different-worktree-name"
git -C "$REPO_LOCAL" worktree add -q -b feat/wt "$WT_DIR"
OUT_WT="$("$STATE_SH" --repo "$WT_DIR" status)"
assert_eq "linked worktree resolves identical repo key" "$(field "$OUT_WT" REPO_KEY)" "$KEY_MAIN"
assert_eq "linked worktree resolves identical repo name" "$(field "$OUT_WT" REPO_NAME)" "MyLocalApp"

# 3. Remote URL normalization parity (HTTPS, SSH, ssh:// with port + uppercase .GIT/)
REPO_REMOTE="$TMP_BASE/remote-test"
make_git_repo "$REPO_REMOTE"
printf 'hello\n' > "$REPO_REMOTE/README.md"
git -C "$REPO_REMOTE" add -A
git -C "$REPO_REMOTE" commit -q -m "init"

git -C "$REPO_REMOTE" remote add origin "https://github.com/AcmeOrg/Cool-Repo.git"
assert_eq "HTTPS remote key" "$(field "$("$STATE_SH" --repo "$REPO_REMOTE" status)" REPO_KEY)" "github.com--acmeorg--cool-repo"

git -C "$REPO_REMOTE" remote set-url origin "git@github.com:AcmeOrg/Cool-Repo.git"
assert_eq "SCP SSH remote key" "$(field "$("$STATE_SH" --repo "$REPO_REMOTE" status)" REPO_KEY)" "github.com--acmeorg--cool-repo"

git -C "$REPO_REMOTE" remote set-url origin "ssh://git@github.com:22/AcmeOrg/Cool-Repo.GIT/"
assert_eq "ssh:// port + uppercase .GIT/ remote key" "$(field "$("$STATE_SH" --repo "$REPO_REMOTE" status)" REPO_KEY)" "github.com--acmeorg--cool-repo"

# 4. Init, graph seeding, auto-commit isolation, and clean no-op reconciliation
INIT_OUT="$("$STATE_SH" --repo "$REPO_LOCAL" init)"
GRAPH_FILE="$(field "$INIT_OUT" GRAPH_FILE)"
COMP_FILE="$(field "$INIT_OUT" COMPETENCIES_FILE)"

[ -d "$LSN_HOME/.git" ] && assert_eq "init creates LSN_HOME git repo" "yes" "yes" || assert_eq "init creates LSN_HOME git repo" "no" "yes"
[ -f "$COMP_FILE" ] && assert_eq "init creates competencies.md" "yes" "yes" || assert_eq "init creates competencies.md" "no" "yes"

cat > "$GRAPH_FILE" <<EOF
---
repo_key: $KEY_MAIN
repo_name: MyLocalApp
remote: none
reconciled_head: $C1
branch: main
updated_at: 2026-12-02
---

# MyLocalApp — Repository Graph
EOF

COMMIT_OUT="$("$STATE_SH" --repo "$REPO_LOCAL" commit "lsn(MyLocalApp): bootstrap graph")"
assert_eq "lsn commit succeeds" "$(field "$COMMIT_OUT" LSN_COMMIT)" "committed"
assert_eq "target repo stays completely clean" "$(git -C "$REPO_LOCAL" status --porcelain)" ""

COMMIT_NOOP="$("$STATE_SH" --repo "$REPO_LOCAL" commit "noop")"
assert_eq "second lsn commit is noop" "$(field "$COMMIT_NOOP" LSN_COMMIT)" "noop"

OUT_CLEAN="$("$STATE_SH" --repo "$REPO_LOCAL" status "$C1_SHORT")"
assert_eq "initialized=true after graph seeded" "$(field "$OUT_CLEAN" INITIALIZED)" "true"
assert_eq "clean repo drift is none" "$(field "$OUT_CLEAN" REPO_DRIFT)" "none"
assert_eq "clean thread drift is none" "$(field "$OUT_CLEAN" THREAD_DRIFT)" "none"
assert_eq "clean dirty=false" "$(field "$OUT_CLEAN" DIRTY)" "false"

# 5. Concurrent multi-thread drift detection
printf 'auth v2\n' >> "$REPO_LOCAL/src/auth/index.txt"
printf 'storage v2\n' >> "$REPO_LOCAL/src/storage/index.txt"
git -C "$REPO_LOCAL" add -A
git -C "$REPO_LOCAL" commit -q -m "update auth and storage"
C2="$(git -C "$REPO_LOCAL" rev-parse HEAD)"

# Thread A sees both repo and thread behind
OUT_THREAD_A="$("$STATE_SH" --repo "$REPO_LOCAL" status "$C1_SHORT")"
assert_eq "Thread A repo drift behind" "$(field "$OUT_THREAD_A" REPO_DRIFT)" "behind"
assert_eq "Thread A thread drift behind" "$(field "$OUT_THREAD_A" THREAD_DRIFT)" "behind"
assert_contains "Thread A diff lists auth" "$OUT_THREAD_A" "src/auth/index.txt"

# Thread A advances reconciled_head to C2
sed -i "s/reconciled_head: $C1/reconciled_head: $C2/" "$GRAPH_FILE"

# Thread B (still anchored at C1_SHORT) sees REPO_DRIFT=none but THREAD_DRIFT=behind!
OUT_THREAD_B="$("$STATE_SH" --repo "$REPO_LOCAL" status "$C1_SHORT")"
assert_eq "Thread B repo drift is none" "$(field "$OUT_THREAD_B" REPO_DRIFT)" "none"
assert_eq "Thread B thread drift still detects behind" "$(field "$OUT_THREAD_B" THREAD_DRIFT)" "behind"
assert_contains "Thread B diff lists storage" "$OUT_THREAD_B" "src/storage/index.txt"

# 6. Dirty working tree detection
printf 'uncommitted change\n' >> "$REPO_LOCAL/src/auth/index.txt"
OUT_DIRTY="$("$STATE_SH" --repo "$REPO_LOCAL" status)"
assert_eq "dirty working tree detected" "$(field "$OUT_DIRTY" DIRTY)" "true"
assert_contains "dirty files include auth" "$OUT_DIRTY" "src/auth/index.txt"
git -C "$REPO_LOCAL" checkout -- src/auth/index.txt

# 7. Diverged and unreachable SHA handling
git -C "$REPO_LOCAL" checkout -q -b alt "$C1"
printf 'alt branch\n' > "$REPO_LOCAL/alt.txt"
git -C "$REPO_LOCAL" add -A
git -C "$REPO_LOCAL" commit -q -m "diverged commit"
OUT_DIV="$("$STATE_SH" --repo "$REPO_LOCAL" status)"
assert_eq "diverged branch detected" "$(field "$OUT_DIV" REPO_DRIFT)" "diverged"

sed -i "s/reconciled_head: $C2/reconciled_head: deadbeefdeadbeefdeadbeefdeadbeefdeadbeef/" "$GRAPH_FILE"
OUT_UNREACH="$("$STATE_SH" --repo "$REPO_LOCAL" status)"
assert_eq "unreachable SHA detected" "$(field "$OUT_UNREACH" REPO_DRIFT)" "unreachable"

# 8. Non-git directory exits non-zero
NON_GIT="$TMP_BASE/not-a-repo"
mkdir -p "$NON_GIT"
if "$STATE_SH" --repo "$NON_GIT" status >/dev/null 2>&1; then
  assert_eq "non-git directory fails cleanly" "succeeded" "failed"
else
  assert_eq "non-git directory fails cleanly" "failed" "failed"
fi

# 9. Installer test in isolated HOME
FAKE_HOME="$TMP_BASE/fake-home"
mkdir -p "$FAKE_HOME/.agents" "$FAKE_HOME/.claude" "$FAKE_HOME/.codex" "$FAKE_HOME/.gemini" "$FAKE_HOME/.config/opencode" "$FAKE_HOME/.pi" "$FAKE_HOME/.cursor"
INST_OUT="$(HOME="$FAKE_HOME" LSN_HOME="$FAKE_HOME/.lsn" "$INSTALL_SH" --init-home)"
assert_contains "installs to .agents" "$INST_OUT" "$FAKE_HOME/.agents/skills/lsn"
assert_contains "installs to .claude" "$INST_OUT" "$FAKE_HOME/.claude/skills/lsn"
assert_contains "installs to .codex" "$INST_OUT" "$FAKE_HOME/.codex/skills/lsn"
assert_contains "installs to .gemini/config" "$INST_OUT" "$FAKE_HOME/.gemini/config/skills/lsn"
assert_contains "installs to .config/opencode" "$INST_OUT" "$FAKE_HOME/.config/opencode/skills/lsn"
assert_contains "installs to .pi/agent" "$INST_OUT" "$FAKE_HOME/.pi/agent/skills/lsn"
assert_contains "installs to .cursor" "$INST_OUT" "$FAKE_HOME/.cursor/skills/lsn"
[ -L "$FAKE_HOME/.gemini/config/skills/lsn" ] && assert_eq "symlink created for Antigravity" "yes" "yes" || assert_eq "symlink created for Antigravity" "no" "yes"
[ -L "$FAKE_HOME/.config/opencode/skills/lsn" ] && assert_eq "symlink created for OpenCode" "yes" "yes" || assert_eq "symlink created for OpenCode" "no" "yes"
[ -L "$FAKE_HOME/.pi/agent/skills/lsn" ] && assert_eq "symlink created for Pi" "yes" "yes" || assert_eq "symlink created for Pi" "no" "yes"
[ -L "$FAKE_HOME/.cursor/skills/lsn" ] && assert_eq "symlink created for Cursor" "yes" "yes" || assert_eq "symlink created for Cursor" "no" "yes"
[ -d "$FAKE_HOME/.lsn/.git" ] && assert_eq "--init-home creates ~/.lsn git repo" "yes" "yes" || assert_eq "--init-home creates ~/.lsn git repo" "no" "yes"

# Idempotent second install
INST_OUT_2="$(HOME="$FAKE_HOME" LSN_HOME="$FAKE_HOME/.lsn" "$INSTALL_SH")"
assert_contains "re-install is idempotent" "$INST_OUT_2" "Already linked:"
assert_contains "opencode re-install is idempotent" "$INST_OUT_2" "Already linked: $FAKE_HOME/.config/opencode/skills/lsn"
assert_contains "pi re-install is idempotent" "$INST_OUT_2" "Already linked: $FAKE_HOME/.pi/agent/skills/lsn"
assert_contains "cursor re-install is idempotent" "$INST_OUT_2" "Already linked: $FAKE_HOME/.cursor/skills/lsn"

# Clean uninstall
UNINST_OUT="$(HOME="$FAKE_HOME" LSN_HOME="$FAKE_HOME/.lsn" "$INSTALL_SH" --uninstall)"
assert_contains "uninstall removes symlink" "$UNINST_OUT" "Removed:"
[ ! -L "$FAKE_HOME/.agents/skills/lsn" ] && [ ! -e "$FAKE_HOME/.agents/skills/lsn" ] && assert_eq "agents symlink removed" "yes" "yes" || assert_eq "agents symlink removed" "no" "yes"
[ ! -L "$FAKE_HOME/.config/opencode/skills/lsn" ] && [ ! -e "$FAKE_HOME/.config/opencode/skills/lsn" ] && assert_eq "opencode symlink removed" "yes" "yes" || assert_eq "opencode symlink removed" "no" "yes"
[ ! -L "$FAKE_HOME/.pi/agent/skills/lsn" ] && [ ! -e "$FAKE_HOME/.pi/agent/skills/lsn" ] && assert_eq "pi symlink removed" "yes" "yes" || assert_eq "pi symlink removed" "no" "yes"
[ ! -L "$FAKE_HOME/.cursor/skills/lsn" ] && [ ! -e "$FAKE_HOME/.cursor/skills/lsn" ] && assert_eq "cursor symlink removed" "yes" "yes" || assert_eq "cursor symlink removed" "no" "yes"

echo ""
echo "Summary: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
