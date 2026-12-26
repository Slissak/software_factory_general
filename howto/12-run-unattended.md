# How-to 12 · Run the factory unattended

`local-worker.sh` only runs the local model. It can't review its own PRs, and it never merges. Without the service below, every locally built card waits until someone starts a Claude reviewer and the integrator by hand.

## 1. Install the autopilot (macOS, once)
On the machine that already runs `local-worker.sh`, first stop any `factory.py work --loop` you started by hand, then:
```bash
cd ~/factory && git pull
python3 factory/bin/autopilot.py --plist > ~/Library/LaunchAgents/com.factory.autopilot.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.factory.autopilot.plist
tail -f ~/.factory/logs/autopilot.log
```
Run `--plist` from a terminal where `claude` and `gh` work: it saves that terminal's `PATH` for the service.

It runs these lanes in parallel, next to the local worker:

| Lane | What it does |
|---|---|
| flow | Merges approved PRs, flags PRs only you can move, runs the janitor every 30 minutes |
| claude (and codex, if in `worker.yml`) | Reviews first, then builds, within that engine's `pace` |

- **Pause:** `touch ~/.factory/PAUSE` (running jobs finish). Resume: delete the file.
- **Stop:** `launchctl bootout gui/$(id -u)/com.factory.autopilot`
- **Go faster:** raise `pace.max_jobs_per_window` for `claude` in `worker.yml`. It is the main speed limit, and it uses more of your subscription. Restart the service after changing `worker.yml`: `launchctl kickstart -k gui/$(id -u)/com.factory.autopilot`.

## 2. Answer questions from your phone
Everything that waits for you has the label `needs-human`, on an issue or a PR. Reply on GitHub:

| It asks | You do |
|---|---|
| A question on an issue | Comment `answer: <your answer>`. The janitor puts the card back to work, and the next agent sees your answer |
| To approve a high-risk PR | Read it, then add the label `human-approved` |
| To review a PR no engine may review | Read it, then add `verdict:approved` (plus `human-approved` if it is high risk) |
| A `type:decision` issue | Comment `decision: <option>`, then run the architect ([howto 08](08-human-decisions.md)) |

GitHub does not notify you about comments made by your own login. If the workers use your login, its `@mention`s never reach your phone, so something else has to watch the label.

## 3. What no longer stalls or loops
| Before | Now |
|---|---|
| An approved PR with red CI waited forever | It goes back to a builder with the failing checks listed |
| A killed review or groom left a claim nobody released | Any worker releases it after `claims.timeout_minutes` |
| A reviewer with no usable verdict retried the same PR forever | It gives up after 2 tries, and another engine or a human takes it |
| A failing card was retried without end | After 4 failures, handoffs or script errors a human is asked |
| High-risk PRs built by Claude had no allowed reviewer | They are flagged `needs-human` |

## Still manual
Slicing the next milestone, splitting `needs-split` cards, and the planning roles. When Backlog runs empty, the factory is idle until someone runs `factory.py run --role slicer`.
