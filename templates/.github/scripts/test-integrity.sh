#!/usr/bin/env bash
# Test-integrity gates for factory product repos. Deterministic: no AI, no model credentials.
# Builders write the tests that grade their own work, so these checks keep that grader honest:
#
#   test-integrity.sh static    Tests already on main are append-only (no lines changed or
#                               deleted, no files removed or renamed), no skip/only markers
#                               are added, and a PR that changes code has a test target and
#                               adds or extends tests.
#   test-integrity.sh vacuity   With the PR's code changes reverted and its tests kept, the
#                               test command must FAIL. Tests that pass without the change
#                               don't test it.
#
# Escape hatches (labels on the PR or on the issue it closes):
#   tests-change-ok   a human allows changing existing tests or adding skips; the PR is then
#                     labelled risk:high, so it also needs human-approved to merge
#   no-new-tests      behaviour-neutral change (refactor, chore, dependency bump): skips the
#                     "adds tests" and vacuity checks
#
# Env: BASE_REF (default main) · PR (number; labels are read with gh) · LABELS (space-separated,
# overrides gh, for local runs) · TEST_CMD (default "make test") · *_REGEX overrides below.
set -euo pipefail

MODE=${1:?usage: test-integrity.sh static|vacuity}
BASE="origin/${BASE_REF:-main}"
TEST_CMD=${TEST_CMD:-make test}
TEST_RE=${TEST_PATHS_REGEX:-'(^|/)(tests?|__tests__|specs?)/|(^|/)(test_[^/]*|[^/]*_test)\.[A-Za-z]+$|\.(test|spec)\.[cm]?[jt]sx?$|(^|/)conftest\.py$'}
NONCODE_RE=${NONCODE_PATHS_REGEX:-'\.(md|rst|txt)$|^docs/|^\.github/|^LICENSE|^\.gitignore$|^\.editorconfig$'}
SKIP_RE=${SKIP_MARKERS_REGEX:-'pytest\.mark\.(skip|skipif|xfail)|pytest\.(skip|xfail)\(|unittest\.skip|@skip|(^|[^A-Za-z_])(it|test|describe)\.(skip|only|todo)\(|(^|[^A-Za-z_])(xit|xdescribe|fit|fdescribe)\(|t\.Skip|@Disabled|@Ignore|#\[ignore\]'}

fail=0
err()  { echo "::error::$*"; fail=1; }
warn() { echo "::warning::$*"; }
repo_args=(); [[ -n "${GITHUB_REPOSITORY:-}" ]] && repo_args=(-R "$GITHUB_REPOSITORY")

labels() {
  if [[ -n "${LABELS+x}" ]]; then tr ' ' '\n' <<<"$LABELS"; return; fi
  [[ -n "${PR:-}" ]] || return 0
  gh pr view "$PR" "${repo_args[@]}" --json labels -q '.labels[].name'
  local issue
  issue=$(gh pr view "$PR" "${repo_args[@]}" --json body -q .body \
          | grep -Eio '(closes|fixes|resolves) #[0-9]+' | grep -Eo '[0-9]+' | head -1 || true)
  [[ -n "$issue" ]] && gh issue view "$issue" "${repo_args[@]}" --json labels -q '.labels[].name' || true
}
ALL_LABELS=$(labels | sort -u)
has_label() { grep -qx "$1" <<<"$ALL_LABELS"; }
is_test()    { [[ "$1" =~ $TEST_RE ]]; }
is_noncode() { [[ "$1" =~ $NONCODE_RE ]]; }
has_test_target() {  # $1: a git revision, or empty for the working tree
  if [[ "$TEST_CMD" != "make test" ]]; then return 0; fi
  if [[ -z "$1" ]]; then [[ -f Makefile ]] && grep -q '^test:' Makefile
  else git show "$1:Makefile" 2>/dev/null | grep -q '^test:'; fi
}

git rev-parse -q --verify "$BASE" >/dev/null || { echo "::error::$BASE not found; check out with fetch-depth: 0"; exit 1; }

tests_old_changed=()   # existing tests with lines changed/deleted, or removed/renamed
tests_touched=()       # test files added or extended
code_changed=()        # code paths changed (new path for renames)
code_restore=()        # what the vacuity check must put back: "path" from base, or "-path" to delete
while IFS=$'\t' read -r status a b; do
  case "$status" in
    R*) old=$a; new=$b
        if is_test "$old"; then tests_old_changed+=("$old (renamed to $new)"); fi
        if is_test "$new"; then tests_touched+=("$new")
        elif ! is_noncode "$new"; then code_changed+=("$new"); code_restore+=("-$new" "$old"); fi ;;
    D)  if is_test "$a"; then tests_old_changed+=("$a (deleted)")
        elif ! is_noncode "$a"; then code_changed+=("$a"); code_restore+=("$a"); fi ;;
    A|C*) p=${b:-$a}
        if is_test "$p"; then tests_touched+=("$p")
        elif ! is_noncode "$p"; then code_changed+=("$p"); code_restore+=("-$p"); fi ;;
    *)  if is_test "$a"; then
          tests_touched+=("$a")
          del=$(git diff --numstat "$BASE"...HEAD -- "$a" | awk '{print $2}')
          if [[ "$del" != "0" && -n "$del" ]]; then tests_old_changed+=("$a ($del lines changed or deleted)"); fi
        elif ! is_noncode "$a"; then code_changed+=("$a"); code_restore+=("$a"); fi ;;
  esac
done < <(git diff --name-status -M "$BASE"...HEAD)

static() {
  local hatch_used=0
  if ((${#tests_old_changed[@]})); then
    if has_label tests-change-ok; then
      warn "existing tests changed (allowed by tests-change-ok): ${tests_old_changed[*]}"; hatch_used=1
    else
      err "tests on ${BASE#origin/} are append-only; this PR changes them: ${tests_old_changed[*]}. Add new tests instead. If an existing test is wrong, a human adds the label tests-change-ok."
    fi
  fi
  if ((${#tests_touched[@]})); then
    local skips
    skips=$(git diff -U0 "$BASE"...HEAD -- "${tests_touched[@]}" | grep -E '^\+[^+]' | grep -E "$SKIP_RE" || true)
    if [[ -n "$skips" ]]; then
      if has_label tests-change-ok; then warn "skip/only markers added (allowed by tests-change-ok)"; hatch_used=1
      else err "this PR adds skip/only markers to tests:"$'\n'"$skips"; fi
    fi
  fi
  if ((hatch_used)) && [[ -n "${PR:-}" ]]; then
    gh pr edit "$PR" "${repo_args[@]}" --add-label risk:high --remove-label risk:low --remove-label risk:medium >/dev/null || true
    warn "labelled risk:high: changed tests need human-approved to merge"
  fi
  if ((${#code_changed[@]})); then
    has_test_target "" || err "this PR changes code but the repo has no 'test' target; add one (make test) in this PR"
    if ! ((${#tests_touched[@]})) && ! has_label no-new-tests; then
      err "this PR changes code (${code_changed[*]}) but adds or extends no tests. If the change is behaviour-neutral, the issue should carry the label no-new-tests."
    fi
  fi
}

vacuity() {
  if has_label no-new-tests; then echo "no-new-tests: skipped"; return; fi
  if ! ((${#code_changed[@]})) || ! ((${#tests_touched[@]})); then echo "no code change with new tests: skipped"; return; fi
  if ! has_test_target "$BASE"; then echo "${BASE#origin/} has no test target yet: skipped"; return; fi
  echo "reverting the code change, keeping the PR's tests: ${code_changed[*]}"
  for r in "${code_restore[@]}"; do
    if [[ "$r" == -* ]]; then rm -f -- "${r#-}"; else git checkout -q "$BASE" -- "$r"; fi
  done
  local log; log=$(mktemp)
  if bash -c "$TEST_CMD" >"$log" 2>&1; then
    tail -n 30 "$log"
    err "the PR's tests pass with its code change reverted, so they don't test the change. Add tests that fail without it."
  else
    echo "ok: tests fail without the change"; tail -n 10 "$log"
  fi
  git checkout -q HEAD -- . 2>/dev/null || true
}

case "$MODE" in
  static) static ;;
  vacuity) vacuity ;;
  *) echo "usage: test-integrity.sh static|vacuity" >&2; exit 2 ;;
esac
exit $fail
