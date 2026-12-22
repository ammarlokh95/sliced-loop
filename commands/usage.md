---
description: Tokens spent and work redone, by plugin version, agent or task — to tell whether a change helped
argument-hint: "[report [--by version|agent|task] [--since DATE] | compare A B | mark VERSION --at TIME]"
---

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/usage.py" $ARGUMENTS
```

With no arguments, run `report`. Show the output as it is, then add two or three
lines on what stands out. Lead with tokens per finished task and worker sessions
per task (1 means no rework), and with the send-back rate and your prompts per
finished task. Total tokens mostly track how much work was done.

For `compare`, say which figures moved the right way, and repeat its warning if
either version has fewer than 10 finished tasks. Different work in each period
makes the comparison loose, so say so rather than claiming a change caused it.

If it reports sessions under `untracked`, they ran before this project began
recording versions. Offer `mark <version> --at <date>` to label them; don't
guess the dates yourself.

Tokens come from Claude Code's transcripts only. On another harness, only the
rework figures are meaningful.
