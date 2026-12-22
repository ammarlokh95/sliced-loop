# Changelog

Notable changes to sliced-loop, newest first. Versions follow
`.claude-plugin/plugin.json`.

## 1.5.0 — unreleased

Choose the model per task, not only per agent: cheap models for small fixes, a
strong one where correctness matters.

### Added

- **`model_by_size`** per agent in `.sliced-loop.json`, mapping `small`,
  `medium` and `large` to models. Values are a name, or one per harness, like
  `model`, and are validated the same way.
- **A task's own `model:` line** overrides the size map, for work that is
  risky without being big. Precedence: task `model:` → `model_by_size[size]` →
  agent `model`.
- **`tasks.py model <ID>`** prints the model a task resolves to and why.
- **`usage report --by model`**, and the model column in `--by task`, show
  whether cheaper models bring more send-backs or extra sessions.
- **Tests**: `python3 -m unittest discover -s tests` covers precedence,
  validation, and the model reaching the headless command.

### Changed

- **Sizes are `small | medium | large`.** The supervisor and `plan` set one on
  every task, by scope, and add `model:` for correctness-critical work. A
  missing size, or the old `normal`, reads as `medium`.
- **Dispatch uses the task's model.** `dispatch.py` and `loop.py` pass it to
  every harness, unless a custom `headless` command names a model.
  `tick.py next --harness H` prints it on each `DISPATCH` line, and
  `supervise` passes it to Claude Code's Agent tool.

### Upgrading

Update the plugin, run `agents.py sync`, and restart the harness. Without
`model_by_size` and `model:` lines, every task runs on its agent's model as
before.

## 1.4.0 — 2026-12-22

Lessons from a real project: two trees, 30+ tasks, from a 5-hour logic engine
down to one-file UI tweaks. The process now scales down to small work, the test
suite runs once per task, and the supervisor's reports stay out of the chat.

### Added

- **Fast path for small fixes.** The new `quick <agent> "<change>"` command makes
  a one-file change (roughly under 30 lines, no contract change) in the calling
  session. It runs the covering tests and commits, with no dispatch and no
  review round. `tasks.py record` writes it up as a `done` task, so the
  history stays complete. It refuses when the agent is mid-task.
- **`size: small` tasks.** The supervisor and `plan` mark work of that size, and
  its owner closes it straight to `done` after the covering tests.
- **Pausing.** `loop pause` (`loop.py --pause`) finishes in-flight work, then
  dispatches nothing new and starts no review round. Once nothing is in flight,
  the supervisor records each open task's state in its thread, checks no server
  or test container is left running, and writes a resume report. Then the loop
  stops. `loop start` lifts the pause; `loop unpause` calls it off.
- **Phase end.** When nothing is ready, in progress, blocked or in review, the
  tick calls the supervisor once. It brings `PROJECT.md`'s status up to date
  and writes a phase report, proposing any README changes there.
- **Reports on disk.** Plan, phase and pause reports go to
  `<workspace>/reports/`. The supervisor and the main session relay a few
  lines and the path, not the report.
- **Visual check for UI work.** A `ui` task that changes what users see carries
  screenshots at 390px and 1440px in `<workspace>/.state/screenshots/<ID>/`, or
  a stated reason they were skipped. The supervisor's acceptance requires
  one or the other.
- **Usage tracking.** The new `usage` command (`scripts/usage.py`) reports
  tokens from Claude Code's transcripts, plus rework from the task files: send
  backs, extra sessions per task, splits, and your prompts per finished task.
  It groups by plugin version, agent or task, and `usage compare A B` shows
  two versions side by side. Ticks record the installed version in
  `.state/versions.jsonl`, and `usage mark` labels earlier periods. What it
  has read is cached in `.state/usage/`, so it outlives Claude Code's
  transcript cleanup.
- **`"commit_workspace": false`.** Agents commit only their source trees and
  leave workspace files for a human to commit, for projects whose root
  repository commits are deliberate. `init` asks.

### Changed

- **Tests run once.** Workers run the full suite before `review` and put the
  command and summary in the thread. For each review, the tick's digest says
  whether the tree changed since the task's commit. The supervisor re-runs the
  suite only if it did, and records `verified <commit>: <summary>` as the
  official check. The main session spot-checks only when something looks off.
- **Checkpoints and resumes.** Workers append a thread line at natural
  checkpoints. A resumed session reads the last one and checks its tree with
  `git status` and `git diff --stat` before going on. The supervisor writes
  decisions into tasks as it makes them.
- **`.env.example` is writable.** Tree agents may write the project root's
  `.env.example` and `.env.*.example`, with placeholder values only, and name
  new settings in their closing thread line. Real `.env` files stay off limits.
- **Tool state stays out of commits.** `commit.py` skips untracked tool-state
  folders (`.temp/`, `.cache/`, `.next/`, `node_modules/`, `supabase/.branches/`,
  …) with a warning and the `.gitignore` line to add. `init` proposes those
  lines.

### Upgrading

Update the plugin, run `agents.py sync` (the `status` command prints `SYNC`)
and restart the harness so the new briefs load. Existing tasks need no change;
`size:` is optional. On a project whose board has already drained, the first
tick calls one phase-end round covering every finished task.

## 1.3.0 — 2026-10-07

Cuts the token cost of each task. Nearly all of a run's tokens are spent in
the tree agents' sessions, and most of that is earlier tool output resent on
every later call.

### Added

- **Context budget in the tree-agent briefs** (`ui` and `service` roles). It
  explains that every tool result is paid for again on each later call, and
  sets the rules:
  - search first, then read just a range of the file
  - don't re-read what is already in context
  - batch independent calls
  - while iterating, run only the relevant tests, showing failures and the
    summary; run the full suite once, before `review`
  - send noisy output to a file
  - ask web fetches a narrow question
  - (`ui` agents only) take screenshots sparingly and near the end
- **Workers can split an oversized task.** A task that proves bigger than it
  looked can be handed in as a working, tested part. The criteria not reached
  move into a follow-up `proposed` task the agent opens in its own prefix,
  which depends on the original. The supervisor accepts the part when the
  criteria that stayed are met, then triages the follow-up.
- **Task sizing guidance** for the supervisor and `plan`: one focused session
  per task, split only where the halves can each be reviewed on their own.

### Changed

- **Memory files are also measured in characters.** `status` warns at 10k
  characters and asks for compaction at 12k, alongside the 80/100-line limits.
  Files of long lines used to slip past the line count. The memory-file
  guidance now asks for short lines.
- **Smaller startup reads for tree agents.** They no longer read
  `<workspace>/README.md` at the start of every session; the brief already
  carries the protocol. They scan `memory/decisions.md` by its headings and
  read the sections their task touches.

### Upgrading

Update the plugin, then run `agents.py sync` (the `status` command prints `SYNC`
when it's needed) to regenerate each project's tree-agent files. Restart the
harness so the new briefs load.
