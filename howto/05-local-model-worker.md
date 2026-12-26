# How-to 05 · Local-model worker (LM Studio)

The local model is the factory's cheapest worker: it can run all day. It's weaker than the subscription models, so it gets small, low-risk, well-specified tasks — and escalates the ones it can't finish.

## 1. LM Studio
1. Install **LM Studio 0.4.1 or newer** on the machine that will run the model (e.g. the Mac Studio). From 0.4.1 LM Studio serves an **Anthropic-compatible** `/v1/messages` endpoint, so Claude Code can talk to it directly — no proxy needed. It also serves OpenAI-compatible endpoints.
2. Download a **coding model with tool-calling support** that fits your memory, e.g. a Qwen3-Coder or Devstral family model, or gpt-oss. Prefer an MLX build on Apple silicon.
3. Load it with a **large context length** (at least 32k; 64k+ if memory allows). Coding agents send a lot of context; LM Studio recommends more than ~25k.
4. Start the server: Developer tab → Start server, or
   ```bash
   lms server start --port 1234
   ```
5. Copy the **exact model identifier** LM Studio shows. A mismatch is the most common failure.

## 2. Point Claude Code at it (test by hand)
```bash
export ANTHROPIC_BASE_URL=http://localhost:1234
export ANTHROPIC_AUTH_TOKEN=lmstudio          # any non-empty value unless you turned on auth
claude -p "Print FACTORY-RESULT: ok hello" --model <exact-model-id> --max-turns 2
```
The worker sets these variables only for the local job, so your normal `claude` command keeps using your subscription.

## 3. Configure the worker
In `~/.factory/worker.yml`:
```yaml
engines:
  local:
    command: claude
    base_url: http://localhost:1234
    model: <exact-model-id>
    auth_token: lmstudio
    context_tokens: 262144     # the context length you loaded the model with (lms load -c)
    max_turns_per_job: 60
    timeout_minutes: 90
```
`context_tokens` tells Claude Code the real window: it doesn't know local model ids and otherwise assumes 1M tokens, so auto-compact would fire too late. Load the model with `lms load <id> --context-length <n> --parallel 1 --gpu max` (one slot, so a request gets the whole window). Prefer an **MLX** build on Apple silicon and check it runs on the GPU: a model whose architecture the llama.cpp runtime doesn't fully support can fall back to the CPU and be ~15x slower.

Run **one** local job at a time per loaded model (one worker process with `--engine local`).

## 4. Start shifts
```bash
# the workhorse: build small tasks all day
python3 factory/bin/factory.py work --role builder --engine local --loop
# in a second terminal, groom the backlog
python3 factory/bin/factory.py work --role groomer --engine local --loop
```
Running the builder and groomer at once shares the model; that's fine but each will be slower.

## 5. Keep it running (macOS)
`factory/bin/local-worker.sh` is a supervisor for one model slot. It cycles reviewer → builder → groomer with `--once`, sleeps `poll_seconds` when idle, waits out network outages, restarts the LM Studio server and reloads the model if needed, kills a hung job after `timeout_minutes` + 15, and pauses (unloading the model) while `~/.factory/PAUSE_LOCAL` exists. Log: `~/.factory/logs/local-worker.log`.

It also runs `factory.py janitor` every `janitor_minutes` (worker.yml, default 60; `0` turns it off), between jobs and not while paused. GitHub runs the hourly janitor Action only every few hours, so without this a stale claim can sit for most of a day. The Action stays on as a backup; running both is safe, because the janitor only acts on claims, blockers and reminders that are still due.

Create `~/Library/LaunchAgents/com.factory.local-worker.plist` (replace YOU):
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.factory.local-worker</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/caffeinate</string><string>-s</string><string>-i</string>
    <string>/bin/zsh</string><string>/Users/YOU/factory/factory/bin/local-worker.sh</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>60</integer>
  <key>StandardOutPath</key><string>/Users/YOU/.factory/logs/local-worker.launchd.out</string>
  <key>StandardErrorPath</key><string>/Users/YOU/.factory/logs/local-worker.launchd.err</string>
</dict></plist>
```
```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.factory.local-worker.plist   # start now and at every login
launchctl kickstart -k gui/$(id -u)/com.factory.local-worker                              # restart after editing the script
launchctl bootout gui/$(id -u)/com.factory.local-worker                                   # stop and remove
```
It is a LaunchAgent (runs after login) because Claude Code and `gh` keep their logins in the keychain. With FileVault on, someone must log in after a reboot. Also run `sudo pmset -a autorestart 1` (power back on after an outage) and `sudo pmset -a sleep 0`.

## 6. Using it from another machine
Keep LM Studio on `localhost` and run the local worker **on the same machine**. The owner can reach the machine with their usual remote-access tool to check on it. If someone else must use the model remotely, use an SSH tunnel or a private VPN (e.g. Tailscale) and turn on LM Studio's authentication — never expose port 1234 to the internet.

## 7. Getting the most out of a local model
- Feed it 1–2 point tasks with a file list and a failing test to make pass.
- Keep `AGENTS.md` short and concrete; local models follow examples better than abstractions.
- Watch the escalation count in the weekly report; if it's high, slice smaller.
- Try 2–3 models for a week each and compare first-pass approval rates.
