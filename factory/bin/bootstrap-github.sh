#!/usr/bin/env bash
# Bootstrap a product repo + board for the software factory.
#
#   factory/bin/bootstrap-github.sh <org> <repo-name> [--private|--public] [--project-number N]
#
# Creates (idempotently where possible):
#   - the repo (if missing), with the factory templates committed on main
#   - all factory labels
#   - a GitHub Project "Factory: <repo>" with fields Stage, Points, Risk, Engine
#   - links the project to the repo
# Prints the project number to put in factory/factory.yml.
set -euo pipefail

ORG="${1:?usage: bootstrap-github.sh <org> <repo> [--private|--public] [--project-number N]}"
NAME="${2:?repo name required}"
shift 2
VIS="--private"
PROJECT_NUMBER=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --public|--private) VIS="$1"; shift ;;
    --project-number) PROJECT_NUMBER="$2"; shift 2 ;;
    *) echo "unknown arg $1" >&2; exit 2 ;;
  esac
done
REPO="$ORG/$NAME"
KIT="$(cd "$(dirname "$0")/../.." && pwd)"

need() { command -v "$1" >/dev/null || { echo "missing: $1" >&2; exit 1; }; }
need gh; need git; need jq

echo "== checking gh auth scopes"
gh auth status >/dev/null || { echo "run: gh auth login" >&2; exit 1; }

echo "== repo $REPO"
if ! gh repo view "$REPO" >/dev/null 2>&1; then
  gh repo create "$REPO" "$VIS" --add-readme --description "Built by the software factory"
fi

echo "== installing templates"
TMP="$(mktemp -d)"
gh repo clone "$REPO" "$TMP/repo" -- --quiet
mkdir -p "$TMP/repo/docs/adr"
cp -R "$KIT/templates/.github" "$TMP/repo/"
cp "$KIT/templates/AGENTS.md" "$TMP/repo/AGENTS.md" 2>/dev/null || true
[[ -f "$TMP/repo/CLAUDE.md" ]] || cp "$KIT/templates/CLAUDE.md" "$TMP/repo/CLAUDE.md"
[[ -f "$TMP/repo/CHANGELOG.md" ]] || cp "$KIT/templates/CHANGELOG.md" "$TMP/repo/CHANGELOG.md"
mkdir -p "$TMP/repo/templates/docs"
cp "$KIT/templates/docs/"*.md "$TMP/repo/templates/docs/"
(
  cd "$TMP/repo"
  git add -A
  if ! git diff --cached --quiet; then
    git commit -q -m "chore: install software factory templates"
    git push -q origin HEAD
  fi
)
rm -rf "$TMP"

echo "== labels"
label() { gh label create "$1" -R "$REPO" --color "$2" --description "$3" --force >/dev/null; }
for t in epic task bug decision chore docs; do label "type:$t" "1d76db" "Type"; done
label "risk:low" "0e8a16" "Low risk"; label "risk:medium" "fbca04" "Medium risk"; label "risk:high" "b60205" "High risk: human approval to merge"
for e in any local claude codex; do label "engine:$e" "5319e7" "Engine that may build this"; done
label "rework" "d93f0b" "Review requested changes"
label "needs-split" "e99695" "Too big; Slicer must split"
label "blocked" "000000" "Waiting on another issue"
label "needs-human" "b60205" "Waiting for a human decision"
label "plan-approved" "0e8a16" "Humans approved docs/plan.md"
label "adrs-done" "0e8a16" "All architecture decisions recorded"
label "human-approved" "0e8a16" "A human approved this high-risk change"
label "verdict:approved" "0e8a16" "Reviewer approved"
label "verdict:changes" "d93f0b" "Reviewer requested changes"
label "priority:now" "b60205" "Do this first"
label "replan" "c5def5" "Planner should revise the plan"
label "verify" "c5def5" "Verifier should check the milestone"
label "no-new-tests" "c5def5" "Behaviour-neutral change: CI does not require new tests"
label "tests-change-ok" "b60205" "A human allows changing existing tests (makes the PR risk:high)"

echo "== project"
if [[ -z "$PROJECT_NUMBER" ]]; then
  PROJECT_NUMBER="$(gh project create --owner "$ORG" --title "Factory: $NAME" --format json | jq -r .number)"
fi
FIELDS="$(gh project field-list "$PROJECT_NUMBER" --owner "$ORG" --format json -L 100 | jq -r '.fields[].name')"
mkfield() { # name type [options]
  if ! grep -qx "$1" <<<"$FIELDS"; then
    if [[ -n "${3:-}" ]]; then
      gh project field-create "$PROJECT_NUMBER" --owner "$ORG" --name "$1" --data-type "$2" --single-select-options "$3" >/dev/null
    else
      gh project field-create "$PROJECT_NUMBER" --owner "$ORG" --name "$1" --data-type "$2" >/dev/null
    fi
    echo "   field $1 created"
  fi
}
mkfield "Stage"  SINGLE_SELECT "Inbox,Backlog,Ready,In Progress,In Review,Merging,Done,Blocked,Needs Human"
mkfield "Points" NUMBER
mkfield "Risk"   SINGLE_SELECT "Low,Medium,High"
mkfield "Engine" SINGLE_SELECT "Any,Local,Claude,Codex"
gh project link "$PROJECT_NUMBER" --owner "$ORG" --repo "$REPO" >/dev/null 2>&1 || true

cat <<EOF

Done.
  repo:            https://github.com/$REPO
  project number:  $PROJECT_NUMBER

Next:
  1. Add this entry under "products:" in factory/factory.yml, then commit and push:

       - name: $NAME
         repo: $REPO
         project_owner: $ORG
         project_number: $PROJECT_NUMBER

  2. Open the project in the browser → Board view → "Column by" → Stage.
  3. Add the secret FACTORY_GH_TOKEN to $REPO (see howto/01-github-setup.md, step 6).
EOF
