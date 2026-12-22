---
description: Fast path for a small fix — make it here, test it, record it as a done task, no supervisor round
argument-hint: "<agent> \"<the change>\""
---

Make this small change directly, without a dispatch or a review round:
**$ARGUMENTS**

The first word is the agent whose tree it belongs in (`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/agents.py" list`
names them). The rest is the change.

## 1. Is it small enough?

The fast path is for a change that touches **one file, roughly under 30 lines,
with no contract change**: a copy fix, a style tweak, a wrong default, an
off-by-one. Anything bigger gets less scrutiny here than it needs. Say so and
offer to open a task instead (or `/sliced-loop:plan` for new scope), then stop.

Check the agent isn't mid-task. Its tree would be changing under you, and the
commit below would sweep its half-finished work in:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks.py" status
```

If it's `BUSY`, stop and say so. Offer to wait, or to file the change as a
`proposed` task for it.

## 2. Make the change

Work as that agent would. Read `<workspace>/memory/<agent>.md` first, for the
tree's conventions and test command. Change only files in its tree; a change to
a published contract isn't small. Then run the tests that cover the change, and
its typecheck or lint if it has one, printing only failures and the summary.

If the change turns out bigger than it looked, stop. Leave the edit
uncommitted, say what you found, and offer to turn it into a task.

## 3. Record it and commit

Write it up as a finished task, so the history stays complete. Give the title
as a short imperative and the note as what changed and what you ran:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks.py" record <agent> "<title>" --note "<file changed; test command: summary>"
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/commit.py" <agent> <the ID it printed>
```

Report in two lines: the task ID with the commit it printed, and the test
summary.
