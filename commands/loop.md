---
description: Start, stop or check the supervision loop, which runs in the background outside this chat
argument-hint: "[start [every] [idle-ticks] | stop | pause | unpause | away [until] | back | status]"
---

Control this project's supervision loop. It runs in the background, outside
this conversation. Each tick is a fresh headless session, so nothing piles up
here, and the loop keeps running after this chat ends.

`$ARGUMENTS` is one of:

| arguments | what it does |
|-----------|--------------|
| *(nothing)* or `start` | start the loop: a tick every 15 minutes, stopping after 5 idle ticks |
| `start <every>` | start it with that time between ticks: `90s`, `10m`, `1h` |
| `start <every> <idle-ticks>` | …and stop after that many idle ticks in a row; `0` never stops |
| `stop` | stop it; a tick already running finishes first |
| `pause` | finish the current tasks, then stop: in-flight work finishes, nothing new starts, and the supervisor writes a resume report to `<workspace>/reports/` |
| `unpause` | call a pause off before it completes |
| `away [<date>]` | the owner is away (until that date, e.g. `2026-12-30`): owner decisions take the easy-to-undo option and are logged, paid calls stay within budget, no sign-ups, deploys or hosted changes, and `<workspace>/reports/away-progress.md` is kept current |
| `back` | end away mode |
| `status` | whether it's running, its settings, and its latest tick lines |

For example, `start 10m 8` ticks every 10 minutes and stops after 8 idle ticks.
A tick is idle when nothing changed, nothing was dispatched, the supervisor
wasn't needed, and no agent was mid-task. Without `<idle-ticks>`, the limit is
`idle_ticks` in `.sliced-loop.json`, or 5.

Work out the action from `$ARGUMENTS`, then run exactly one of these:

```bash
# start, with the defaults
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/loop.py" --harness claude --detach
# start with <every>, and optionally <idle-ticks>
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/loop.py" --harness claude --detach --every <every> [--idle-ticks <idle-ticks>]
# stop
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/loop.py" --stop
# pause / unpause
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/loop.py" --pause
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/loop.py" --unpause
# away / back
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/loop.py" --away [--until <date>]
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/loop.py" --back
# status
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/loop.py" --status
```

If the arguments don't fit the table, e.g. an interval without a unit or an
unknown word, say what's accepted and run nothing.

Report the result in one or two lines, using what the command printed. After a
start, add that `/sliced-loop:loop status` shows its progress, and that its log is at
`<workspace>/.state/logs/loop.log`. If it says a loop is **already running**,
report that; don't stop and restart it unless the user asks.

After `away`, relay what it printed: the budget (`"away": {"paid_budget_usd": N}`
in `.sliced-loop.json`, default 0), the limits in force, and where progress is
reported. If no loop is running, offer to start one, since away mode only
matters while work runs. After `back`, point to the two reports in
`<workspace>/reports/` and the owner's open tasks in `/sliced-loop:status`.

The loop also waits out usage limits by itself: a session that ends on one
records the reset time, ticks are skipped until then, and the interrupted
tasks resume from their last checkpoint. `status` shows it.

After a pause, say that the loop stops by itself once the report is written,
and that `/sliced-loop:loop start` resumes the project. A pause with no loop
running is carried out by the next start or supervise tick.
