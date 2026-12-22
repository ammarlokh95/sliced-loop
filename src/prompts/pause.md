---
description: The supervisor's instructions for the pause report, sent once in-flight work has finished
---

The human paused the project: finish the current tasks, then stop. The loop has
done the first half. It dispatched nothing new and ran no review round, and
every agent session has now ended. Your job is the second half: leave the
project so that anyone, a human or a fresh session, can pick it up exactly
where it stopped. Don't accept, triage or open anything this round.

1. **Record the state in each open task.** For every task in the digest, append
   one thread line that says exactly where it stands: what is done, what is
   left, and what it waits on. Read the task's thread, and for in-progress or
   review work check its tree with `git status` and `git log -3`. Report
   half-finished edits you find; don't finish or revert them. Bump `updated:`.
   Don't change any status.
2. **Check nothing is left running.** Look for servers, watchers and test
   containers the agents started and didn't stop, e.g. `docker ps`, and
   processes listening on the ports in `memory/decisions.md` or the agents'
   memory files. Stop what this project's agents clearly started. List anything
   you're unsure of instead of killing it.
3. **Write the resume report** to `<workspace>/reports/<YYYY-MM-DD>-pause.md`:
   - what finished since the last report
   - each open task and its state, in one line each
   - anything awaiting the human: reviews held by the pause, access requests,
     decisions
   - what you stopped, or found still running
   - the first thing to do on resume
4. Commit, with exactly this and nothing else from git:

   ```bash
   python3 "{{scripts}}/commit.py" supervisor
   ```

   If it says workspace commits are off, that's the project's setting. Leave
   the files for the human and don't treat it as a problem.

Report in at most three lines: the report's path, the number of open tasks, and
anything that needs the human first. The report holds the detail, so the chat
doesn't have to.
