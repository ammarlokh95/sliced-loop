---
description: Who is busy, who is idle, what is waiting on the supervisor
---

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks.py" status
```

Report the output as-is. It says, for each agent: `BUSY` on a task, `IDLE` with
what is next, or **`STALE`** — a claim nothing has touched for longer than an
agent session runs, left behind by a session that died. A `STALE` agent is idle,
not busy, and its task needs re-dispatching as a resume.

It also lists what is awaiting acceptance or triage, and flags any memory file
that has grown past its compaction threshold.

Lines that start with these words need the human, so put them first:
- **`OWNER`**: an owner task (`HU-`) holding questions or inputs only the human
  can give, with how many items are open and what it blocks. They answer under
  each item and tick it; ticking the last one releases the work waiting on it.
- **`LIMITED`**: a usage limit is in force; the loop resumes by itself after
  the time it gives.
- **`AWAY`**: away mode is on, with the paid-call budget spent so far.
