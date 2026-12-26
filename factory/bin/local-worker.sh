#!/bin/zsh
# Factory local worker supervisor (run by launchd: ~/Library/LaunchAgents/com.factory.local-worker.plist).
# One process, one model slot: cycles reviewer -> builder -> groomer with --once, forever.
# Survives: crashes (launchd KeepAlive restarts us), reboots (RunAtLoad at login),
# network outages (waits for GitHub before each cycle), LM Studio restarts (re-starts the
# server and re-loads the model), hung jobs (watchdog kills a job after JOB_MAX_MIN).
# Pause: touch ~/.factory/PAUSE_LOCAL (e.g. during M1 trial runs); the model is unloaded.
# Also runs the janitor every janitor_minutes (worker.yml, default 60, 0 = off): GitHub runs the
# hourly janitor Action only every few hours, so stale claims would otherwise sit for most of a day.
set -u
export PATH="/Library/Frameworks/Python.framework/Versions/3.14/bin:$HOME/.local/bin:$HOME/.lmstudio/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

FACTORY="$HOME/factory"
CFG="$HOME/.factory/worker.yml"
LOG="$HOME/.factory/logs/local-worker.log"
PAUSE="$HOME/.factory/PAUSE_LOCAL"
HEARTBEAT="$HOME/.factory/local-worker.heartbeat"
PORT=$(awk '/^  local:/{f=1} f&&/^    base_url:/{n=split($2,a,":"); print a[n]; exit}' "$CFG")
MODEL=$(awk '/^  local:/{f=1} f&&/^    model:/{print $2; exit}' "$CFG")
CTX=$(awk '/^  local:/{f=1} f&&/^    context_tokens:/{print $2; exit}' "$CFG")
POLL=$(awk '/^poll_seconds:/{print $2}' "$CFG"); POLL=${POLL:-300}
GRAPHQL_FLOOR=600   # GraphQL points to keep in reserve; one idle cycle reads the board three times
# Watchdog limit: the engine's own timeout (factory.py's default is 90 min when unset) + 15.
JOB_TIMEOUT=$(awk '/^  local:/{f=1} f&&/^    timeout_minutes:/{print $2; exit}' "$CFG")
JOB_MAX_MIN=$(( ${JOB_TIMEOUT:-90} + 15 ))
JANITOR_MIN=$(awk '/^janitor_minutes:/{print $2}' "$CFG"); JANITOR_MIN=${JANITOR_MIN:-60}
JANITOR_STAMP="$HOME/.factory/janitor.last"

log() { print -r -- "[$(date -u +%FT%TZ)] $*" >> "$LOG"; }

rotate_log() {  # keep the log under ~20 MB
  [[ -f "$LOG" && $(stat -f %z "$LOG") -gt 20000000 ]] && mv -f "$LOG" "$LOG.1"
}

wait_for_github() {  # network outage: back off up to 10 min between checks
  local delay=30
  until gh api -H "Accept: application/vnd.github+json" /rate_limit >/dev/null 2>&1; do
    log "GitHub unreachable; retry in ${delay}s"
    sleep $delay; (( delay = delay < 600 ? delay * 2 : 600 ))
  done
  # The board is read through GraphQL, whose hourly budget is separate from REST's.
  # Below the floor, sleep until it resets instead of failing every board read.
  local rl left reset wait
  rl=$(gh api graphql -f query='{rateLimit{remaining resetAt}}' \
       --jq '.data.rateLimit | "\(.remaining) \(.resetAt | fromdate)"' 2>/dev/null) || return 0
  read -r left reset <<< "$rl"
  if (( left < GRAPHQL_FLOOR )); then
    (( wait = reset - $(date +%s) + 30 )); (( wait < 60 )) && wait=60
    log "GraphQL budget low ($left left); sleeping ${wait}s until reset"
    sleep $wait
  fi
}

ensure_model() {  # LM Studio may have restarted or been quit
  if ! curl -s --max-time 5 "http://localhost:$PORT/v1/models" >/dev/null; then
    log "LM Studio server down; starting it"
    lms server start --port $PORT >> "$LOG" 2>&1
    sleep 10
  fi
  if ! lms ps 2>/dev/null | grep -q "^$MODEL "; then
    log "loading $MODEL (context $CTX)"
    lms load "$MODEL" --context-length "$CTX" --parallel 1 --gpu max --identifier "$MODEL" -y >> "$LOG" 2>&1 \
      || { log "model load failed"; return 1; }
  fi
}

run_job() {  # one --once job with a watchdog; returns 0 if the log shows it did work
  local role=$1 before after pid
  before=$(wc -l < "$LOG")
  python3 "$FACTORY/factory/bin/factory.py" work --role "$role" --engine local --once >> "$LOG" 2>&1 &
  pid=$!
  # SIGTERM lets factory.py stop the engine's whole process group and release its claim;
  # SIGKILL is the fallback if it hasn't exited a minute later.
  ( sleep $(( JOB_MAX_MIN * 60 )); kill -TERM $pid 2>/dev/null; sleep 60; kill -KILL $pid 2>/dev/null ) &
  local dog=$!
  wait $pid; kill $dog 2>/dev/null
  after=$(wc -l < "$LOG")
  # "engine local start" means a job actually ran this pass
  tail -n $(( after - before )) "$LOG" | grep -q "engine local start"
}

run_janitor_if_due() {  # no model needed; a watchdog stops it after 15 min
  (( JANITOR_MIN > 0 )) || return 0
  local last=0 pid dog
  [[ -f "$JANITOR_STAMP" ]] && last=$(<"$JANITOR_STAMP")
  (( $(date +%s) - ${last:-0} >= JANITOR_MIN * 60 )) || return 0
  date +%s > "$JANITOR_STAMP"
  python3 "$FACTORY/factory/bin/factory.py" janitor >> "$LOG" 2>&1 &
  pid=$!
  ( sleep 900; kill -TERM $pid 2>/dev/null ) &
  dog=$!
  wait $pid || log "janitor exited with $?"
  kill $dog 2>/dev/null
}

log "supervisor start (model $MODEL, ctx $CTX, poll ${POLL}s, janitor every ${JANITOR_MIN} min)"
cd "$FACTORY" || exit 1
while true; do
  rotate_log
  date +%s > "$HEARTBEAT"
  if [[ -f "$PAUSE" ]]; then
    lms ps 2>/dev/null | grep -q "^$MODEL " && { log "paused; unloading model"; lms unload "$MODEL" >> "$LOG" 2>&1; }
    sleep 60; continue
  fi
  wait_for_github
  run_janitor_if_due
  ensure_model || { sleep 120; continue; }
  did=0
  for role in reviewer builder groomer; do
    run_job $role && did=1
  done
  (( did )) || sleep $POLL
done
