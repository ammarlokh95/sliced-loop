# Sliced loop

**Build a full-stack feature with agents that can't quietly break each other's
half.**

One agent holding a whole codebase drifts. It patches a screen to hide a server
bug, invents an endpoint shape and builds both sides against the invention,
marks its own work done, and forgets everything when the session ends.

This plugin splits the work the way a team would, then enforces the split. Every
source tree — a web app, an API, a mobile app, a billing service — gets its own
engineer, who cannot see anyone else's tree; they coordinate through written API
contracts. A supervisor decides what gets built and accepts it, but never writes
code — so nobody grades their own homework.

## Contents

- [What it actually does](#what-it-actually-does)
- [Features](#features)
- [Install](#install)
  - [Claude Code](#claude-code)
  - [OpenCode, Codex, Gemini CLI, Cursor](#opencode-codex-gemini-cli-cursor)
  - [Then, in the repository you want it to work on](#then-in-the-repository-you-want-it-to-work-on)
- [Usage](#usage)
  - [Claude Code](#claude-code-1)
  - [OpenCode](#opencode)
  - [Codex](#codex)
  - [Gemini CLI](#gemini-cli)
  - [Cursor](#cursor)
  - [The loop](#the-loop)
  - [When the loop stops](#when-the-loop-stops)
  - [Pausing](#pausing)
  - [Usage limits](#usage-limits)
  - [The owner's tasks](#the-owners-tasks)
  - [Away mode](#away-mode)
  - [Small fixes](#small-fixes)
  - [Measuring usage](#measuring-usage)
  - [Agents](#agents)
  - [Designs](#designs)
- [The moving parts](#the-moving-parts)
- [The board is local](#the-board-is-local)
- [Configuration](#configuration)
- [Repositories and commits](#repositories-and-commits)
- [What it creates](#what-it-creates)
- [Requirements](#requirements)
- [Limitations](#limitations)
- [Upgrading](#upgrading)

## What it actually does

You give it a brief — a `PROJECT.md`, a Jira epic, a file, or a sentence.

1. **It plans.** The supervisor turns the brief into a backlog covering the
   whole initial scope, cut into *vertical slices*: "a customer can see their
   past orders", never "the order model". Each slice becomes a task for the
   service that owns the API contract, and a task for each UI that shows it.
2. **It builds.** On a timer, a supervision tick looks at the board, promotes
   what's genuinely unblocked, and wakes the agent that owns the next task. A
   service ships an endpoint and publishes its contract; each UI reads that
   contract and builds against it. Every tree works at once.
3. **It reviews.** Finished work goes to the supervisor, which checks it against
   the acceptance criteria written when the task was created — not against how
   it would have built it — and either accepts it or sends it back with a
   specific gap named.
4. **It keeps going** until the scope is done, without you in the loop.

You can watch it on a drag-and-drop board, and drag a card yourself to override
anything it decided.

## Features

**Enforced boundary.** A hook blocks each engineer from reading any other tree
— before the read happens. Need an endpoint? Open a task stating the contract.

**One agent per tree, as many trees as you have.** Two is the common case; add
a mobile app or a second service whenever you like. Each agent gets a role (`ui`
or `service`), an optional focus that shapes its brief, and optionally its own
model. The supervisor's model can be set too.

**Vertical slices.** Every task is one user-visible outcome through the trees it
needs, so something works after the first slice instead of the last.

**Whole scope planned up front.** Read the backlog end to end and you see the
finished project. Details that depend on later learning are marked provisional,
not guessed.

**Nobody accepts their own work.** The supervisor decides what and when;
specialists decide how. It can reject a task as not worth doing — not an
implementation it would have written differently. Its check is the official
one, and tests run once: it re-runs the worker's suite only if the tree changed
since the task's commit. UI work that changes what users see comes with
screenshots at a phone and a desktop width.

**Process sized to the task.** A one-file fix marked `size: small` skips the
review round, and `quick` makes a small fix in your own session with no loop at
all. Either way it is recorded as a task.

**A commit per task.** Each agent commits its own work when it finishes a task:
code to its tree's own repository, and workspace files to the root's. A commit
never carries another agent's files. Nothing is pushed.

**One task per session.** Ending the session is what discards the context. What
was learned carries in a per-agent memory file, condensed by its owner past
~100 lines or ~12k characters.

**Dead sessions recovered.** A claim nothing has touched for longer than a
session runs is re-dispatched as a resume. Otherwise one rate limit strands a
task forever while every tick reports success. Agents leave a checkpoint line in
the thread as they go, so a resume picks up where the last session stopped.

**Usage limits waited out.** When a session hits its usage limit, the loop
reads the reset time, sleeps through it, and resumes the interrupted tasks
right after.

**Your questions in one place.** What only you can answer goes in an owner task
with checkboxes. The work that needs it waits; the rest carries on. Ticking the
last box releases it.

**Away mode.** Tell it you're away until a date. It takes only decisions that
are easy to undo, logs each with how to undo it, keeps paid calls within a
budget, deploys and signs up for nothing, and keeps a phone-sized progress
report.

**Reports on disk, not in your chat.** Plans, phase ends and pauses are written
to `<workspace>/reports/`; you get a few lines and the path.

**Designs, or a request for access.** Point it at a Figma file or a Claude
artifact, and the UI agent builds from the frame the task names. If it can't
open the design, it blocks and asks you for access instead of guessing.

**Any layout.** A config file names your trees and their agents. Without it the
plugin is inert, so installing it can't disturb your other repos.

**You outrank it.** Drag a card on the board; it writes straight into the task
file as a manual override.

## Install

sliced-loop runs on **Claude Code**, **OpenCode**, **Codex**, **Gemini CLI** and
**Cursor**. However you install it, it does nothing in a repository until you run
`init` there, so installing it can't disturb your other repos.

### Claude Code

```
/plugin marketplace add ammarlokh95/sliced-loop
/plugin install sliced-loop@sliced-loop
```

From a local clone instead, point at the folder:

```
/plugin marketplace add /path/to/sliced-loop
```

A local marketplace reads from that path, so don't move the folder while it is
installed. `/plugin marketplace update sliced-loop` pulls later changes.

### OpenCode, Codex, Gemini CLI, Cursor

Clone this repo, then install for your harness:

```
git clone https://github.com/ammarlokh95/sliced-loop
python3 sliced-loop/scripts/install.py opencode     # or codex, gemini, cursor
```

That renders the prompts for that harness and puts them where it looks:

| harness | where it goes |
|---------|---------------|
| OpenCode | `~/.config/opencode/` — or one repo's `.opencode/` with `--project DIR` |
| Codex | `~/.codex/` agents, skills and a hook — or one repo with `--project DIR` |
| Gemini CLI | a linked extension (`gemini extensions link`); it asks you to consent to its hook |
| Cursor | a local plugin, `~/.cursor/plugins/local/sliced-loop` |

The installed files point at the clone by absolute path. Don't move the clone
while it is installed, and re-run the install after pulling. The install never
overwrites a file it didn't create. `--uninstall` removes exactly what it wrote.

**Codex:** use `install.py`, not `codex plugin marketplace add`. Codex will read
this repo's Claude manifest, but it doesn't load agents from a plugin. After
installing, approve the scope hook in `/hooks`. Codex skips a hook nobody has
reviewed, and until you approve it the specialists are unconfined.

### Then, in the repository you want it to work on

`init` sets the repository up so each source tree gets its own confined agent.
Run it (the exact command per harness is under [Usage](#usage)):

1. **Name the trees.** It proposes one agent per source directory it finds. For
   each, you confirm its role (`ui` or `service`). You can also give it a focus
   and a model (see [Agents](#agents)).
2. **Register them.** Each agent gets a memory file, a contract (for services)
   and its own git repository.
3. **Create the workspace.** This is where the backlog, contracts and memory
   live.
4. **Point at designs.** Optional: Figma files or Claude artifacts for the UI
   (see [Designs](#designs)).
5. **Restart the harness** so it loads the agents and hooks. In Claude Code,
   `claude --continue` keeps the conversation.

## Usage

The workflow is the same everywhere:

1. `init` sets up the repository.
2. `plan` turns a brief into a backlog covering the whole initial scope.
3. `loop start` (e.g. `/sliced-loop:loop start`) runs the supervision loop in
   the background until the project goes idle. `loop stop` ends it and
   `loop status` shows it (see [The loop](#the-loop)).

`plan` takes a brief in any of four forms. With no argument it reads
`<workspace>/PROJECT.md`. If that file is missing, it tells you rather than
inventing a project. It also takes a Jira story or epic (`ABC-123`), a file
path, or prose in quotes. A brief you wrote is treated as authoritative: it gets
structured and sharpened, never quietly narrowed.

Everything else is optional:

| command | what it does |
|---------|--------------|
| `loop` | start, stop, pause or check the background loop (see [The loop](#the-loop)) |
| `quick` | make a small fix now, with no dispatch or review (see [Small fixes](#small-fixes)) |
| `usage` | tokens spent and work redone, by version, agent or task (see [Measuring usage](#measuring-usage)) |
| `status` | who is busy, who is idle, what waits on the supervisor — and on you |
| `changes` | what moved in the task files since the last check |
| `board` | drag-and-drop board; a human move outranks the rules |
| `add-agent` | add a source tree, with its own agent (see [Agents](#agents)) |
| `run` | start a service and a UI, wired to each other |
| `research` | ask a question, or search what's been answered |

Only the command syntax and the loop differ between harnesses.

### Claude Code

```
/sliced-loop:init
/sliced-loop:plan                     # reads PROJECT.md
/sliced-loop:plan ABC-123             # a Jira story or epic
/sliced-loop:plan notes/brief.md      # a file
/sliced-loop:plan "build a ..."       # prose
/sliced-loop:loop start               # the loop, in the background
```

The other commands are `/sliced-loop:status`, `/sliced-loop:board` and so on.
You can also loop inside your session, with `/loop 15m /sliced-loop:supervise`.
That costs more: every tick, and every report it gets back, stays in your
conversation.

### OpenCode

```
/sliced-loop-init
/sliced-loop-plan notes/brief.md
/sliced-loop-loop start
```

Commands are `/sliced-loop-<name>`.

### Codex

```
$sliced-loop-init
$sliced-loop-plan notes/brief.md
$sliced-loop-loop start
```

The commands are skills, invoked as `$sliced-loop-<name>`.

### Gemini CLI

```
/sliced-loop:init
/sliced-loop:plan notes/brief.md
/sliced-loop:loop start
```

The command names are the same as in Claude Code.

Gemini's hooks can't tell which subagent is acting, so a specialist never runs
inside your session. Each one runs as its own headless session. It gets its
brief and one task, runs detached, and logs to `<workspace>/.state/logs/`.
`research` works the same way: it starts the research session and returns, and
`/sliced-loop:research` with no argument lists the finding once it is written.

### Cursor

```
/sliced-loop-init
/sliced-loop-plan notes/brief.md
/sliced-loop-loop start
```

Commands are `/sliced-loop-<name>`.

As on Gemini CLI, the specialists and `research` run as separate headless
sessions (`agent -p`), for the same reason.

### The loop

Start it from chat with the `loop` command. It runs in the background, outside
your conversation, and keeps going after the chat ends:

| arguments | what it does |
|-----------|--------------|
| *(none)* or `start` | start it: a tick every 15 minutes, stopping after 5 idle ticks |
| `start <every>` | with that time between ticks: `90s`, `10m`, `1h` |
| `start <every> <idle-ticks>` | …and stop after that many idle ticks in a row; `0` never stops |
| `stop` | stop it; a running tick finishes first |
| `pause` | finish the current tasks, write a resume report, then stop (see [Pausing](#pausing)) |
| `unpause` | call a pause off before it completes |
| `away [<date>]` | you're away until that date: see [Away mode](#away-mode) |
| `back` | end away mode |
| `status` | whether it's running, its settings, and its latest tick lines |

For example, `/sliced-loop:loop start 10m 8`. It's the same as running
`loop.py --harness <yours> --every 10m --idle-ticks 8 --detach` from a terminal.
Drop `--detach` to watch it in the foreground instead.

Each tick runs outside your conversation, and a model runs only where judgment
is needed:

1. **Look.** A script checks the board, with no model call. Most ticks end here.
2. **Mechanical moves.** The script sets tasks whose dependencies are done back
   to `ready`.
3. **Supervisor, only if needed.** Needed means work awaiting acceptance, a new
   proposal, a question, an agent with nothing ready, or the end of a phase
   (nothing left open). It gets a digest of just those tasks, not the files.
   For work awaiting acceptance, the digest says whether the tree changed since
   the task's commit, so it knows whether to re-run the tests. It isn't asked
   again about a task that hasn't changed since. At a phase end it updates
   `PROJECT.md`'s status and writes a phase report.
4. **Dispatch.** The script gives each idle agent its highest-priority ready
   task, in its own fresh headless session, all at once. When they finish,
   the next round goes out, up to six sessions a tick.

Logs go to `<workspace>/.state/logs/`; the loop's own lines go to `loop.log`
there. To pick a model or flags, override the headless command per harness in
`.sliced-loop.json`:

```json
"headless": { "gemini": ["gemini", "--yolo", "-m", "gemini-3-pro", "-p", "{prompt}"] }
```

Headless sessions run unattended: `claude -p --permission-mode
bypassPermissions`, `--yolo`, `--auto`, `--force`. The scope hook still confines
every agent.

### When the loop stops

Every loop ends itself after **5 idle ticks in a row**. A tick is idle when
nothing changed, no idle agent has ready work, nothing is stale, **and** no
specialist is mid-task. A long task keeps the loop alive, even if its task file
doesn't change for an hour. Anything that moves resets the count.

A task waiting on you for access is still idle, so an unanswered access request
lets the loop wind down instead of ticking all night. Grant it, then start the
loop again.

To change the limit:

| where | how |
|-------|-----|
| one loop | `loop start 15m 10`, or `loop.py … --idle-ticks 10` (in-session: `/loop 15m /sliced-loop:supervise 10`) |
| the project's default | `"idle_ticks": 10` in `.sliced-loop.json` |

`0` means never stop. The command line wins over the config, and the config
wins over the default of 5.

### Pausing

`loop pause` means "finish the current tasks, then stop":

1. From the next tick, no new task is dispatched and no review round runs.
   Sessions already running finish, and a dead claim is still resumed.
2. Once nothing is in flight, the supervisor runs once. It records each open
   task's exact state in its thread and checks that nothing the agents started
   is still running (servers, test containers). Then it writes a resume report
   to `<workspace>/reports/`.
3. The loop stops. `loop start` lifts the pause and carries on. `loop unpause`
   calls the pause off before it completes.

### Usage limits

A session that hits its usage limit ("You've hit your 5-hour limit · resets
9:30pm") ends mid-task. The loop handles that itself:

1. It reads the reset time from the session's output and records it in
   `<workspace>/.state/limit.json`. With no time in the message, it tries
   again in an hour.
2. It runs nothing until the reset, then wakes a minute after it. Those ticks
   count as neither idle nor active, so a five-hour wait doesn't end the loop.
3. A supervisor cut short is rewound, so the first tick after the reset gives
   it the same digest.
4. Each task the limit interrupted is resumed at once, from its last thread
   checkpoint, without waiting the 45 minutes a silent claim takes to go
   stale. A task whose agent still has a session running is never
   dispatched again.

In a chat session running `supervise` under `/loop`, the same applies once the
command records the limit: `tasks.py limit set "<error text>" --task <ID>`
(`--rewind` for a supervisor). `tasks.py limit` shows it and `limit off` lifts
the wait early.

### The owner's tasks

Questions only you can answer, and inputs only you can give (a price, an API
key, approval for a paid run), go in an **owner task**: `owner: human`, ID
`HU-###`, one checkbox per item.

```
tasks.py ask "Pricing for launch" --item "Monthly price?" --item "Free tier limits?" --blocks BE-012 FE-020
```

Owner tasks are never dispatched. `status` lists them as `OWNER` lines, and the
board shows them as waiting on you. The tasks they block depend on them and
stay blocked. Write your answer under each item and tick it. Once every box is
ticked, the next tick marks the task done, unblocks what waited on it, and
calls the supervisor with your answers.

To move a question parked on an agent's task, change that task's `owner:` to
`human`, or open an owner task and point to it from the old thread.

### Away mode

`loop away 2026-12-30` tells the supervisor and the agents that you can't be
asked until then. `loop back` ends it early.

- **Decisions.** One that blocks work takes the option easiest to undo, and is
  logged in `<workspace>/reports/decisions-while-away.md` with how to undo it.
  One that can't be undone cheaply becomes an owner task. Work that needs no
  decision carries on.
- **Spending.** Paid live calls stay within a budget, which is 0 unless you set
  one:

  ```json
  "away": { "paid_budget_usd": 1 }
  ```

  Agents check a call fits (`tasks.py spend check <usd>`) and log it
  (`tasks.py spend log`, to `.state/spend.jsonl`). Paid eval or test runs
  beyond the fixtures are never run while you're away. They're prepared as an
  owner task with the command and a cost estimate.
- **Hard limits.** No sign-ups, accepting terms, directory submissions, deploys
  or changes to hosted services. `"away": {"allow": ["deploys"]}` lifts one
  (`signups`, `terms`, `submissions`, `deploys`, `hosted`). The scope hook also
  refuses common deploy and hosted-service commands from a tree agent while
  you're away. Like every shell check, it's a guard rail.
- **Progress.** Each tick rewrites `<workspace>/reports/away-progress.md` when
  something changed: what's done, underway, blocked, waiting on you (with any
  prepared commands), and how many decisions were made for you. It's short
  enough to read on a phone.

### Small fixes

A one-file change of roughly under 30 lines, with no contract change, costs more
as a full task than it's worth. There are two lighter routes:

- **`quick <agent> "<change>"`** makes the edit in your own session, runs the
  tests that cover it and commits it. It also records the change as a `done`
  task (`tasks.py record`), so the history stays whole. It refuses when that
  agent is mid-task, or when the change isn't small.
- **`size: small`** on a task, set by the supervisor when it triages, lets the
  owner close it straight to `done` after running the covering tests, with no
  review round.

### Measuring usage

`usage` tells you whether a change to the plugin, or to how you run it, made
things cheaper or more reliable. It reads two sources, with no model involved:

- **Tokens**, from Claude Code's session transcripts. That covers your main
  session, every in-session agent and every headless session the loop started.
- **Rework**, from the task files: reviews sent back, extra sessions on one task
  (resumes and rework), tasks split by their owner, and your own prompts per
  finished task.

```
usage report                      # by plugin version (default), or --by agent / task / model
usage compare 1.3.0 1.4.0         # side by side, with the change and better/worse
usage mark 1.3.0 --at 2026-12-01  # label sessions from before versions were recorded
```

Each tick records the installed plugin version when it changes, so sessions
group by the version that ran them. Your main session is split by the hour, as
it often spans an upgrade.

Claude Code deletes transcripts after 30 days by default. `usage` keeps what it
has read in `<workspace>/.state/usage/`, so run it now and then. The figures
that matter most are tokens per finished task, worker sessions per task, the
send-back rate and your prompts per finished task. Total tokens mostly track
how much work was done.

### Agents

Every source tree has one agent, and it can only touch that tree:

- **role:** a `ui` builds an interface from the services' contracts. A
  `service` builds a server and publishes its contract.
- **focus** (optional): what the tree holds, e.g. "React Native app". It shapes
  the agent's brief and where the supervisor sends work.
- **model** (optional): the LLM that runs it. Give one name, or one per
  harness: `{"claude": "sonnet", "opencode": "anthropic/claude-sonnet-4-5"}`.
- **model_by_size** (optional): a model per task size, in either form, e.g.
  `{"small": "haiku", "large": "opus"}`. A size it doesn't name uses `model`.

**Model per task.** Each task has a `size:`: `small`, `medium` (the default)
or `large`. The supervisor sets it by scope. A task runs on the first of
these that is set:

1. its own `model:` line, which the supervisor adds for correctness-critical
   work of any size (core logic, money, auth, migrations)
2. its agent's `model_by_size` entry for its size
3. its agent's `model`

For example, cheap models on small fixes and a strong one where it counts:

```json
"backend": { "path": "api", "role": "service", "model": "sonnet",
             "model_by_size": { "small": "haiku", "large": "opus" } }
```

`tasks.py model <ID>` prints the model a task resolves to, and why. The
headless loop passes it to every harness, unless your custom `headless` command
names a model itself. In a Claude Code session, `supervise` passes it to the
Agent tool, which takes the short names (`haiku`, `sonnet`, `opus`).
OpenCode and Codex in-session agents always run on their agent file's model.
To see whether cheaper models on small tasks cost more in rework, run
`usage report --by model`.

**The supervisor's model.** The supervisor plans the slices, judges designs
and accepts every task, so a stronger model pays off there more than anywhere.
It runs on `sonnet` at high effort unless the config says otherwise:

```json
"supervisor": { "model": "opus", "effort": "high" },
"research":   { "model": "sonnet" }
```

`model` takes a name or one per harness. `effort` is `low`, `medium`, `high`,
`xhigh` or `max` (Claude Code and Codex).

Not every job needs the strong model. Planning, answering the agents'
questions and triage shape the project; checking routine work and writing a
phase report mostly don't. `model_by_job` runs those on a smaller one:

```json
"supervisor": { "model": "opus", "effort": "high",
                "model_by_job": { "review": "sonnet", "phase-end": "sonnet", "pause": "sonnet" } }
```

The jobs are `review`, `triage`, `question`, `answered` (your answers on an
owner task), `phase-end` and `pause`. Each tick knows its jobs before it starts
the supervisor, so there's no handover cost:
- a job's model is used only when every job in that session maps to the same
  one. A tick mixing a review with a question runs on `model`.
- work that ran on a stronger model (its own `model:` line, or size `large`)
  is reviewed on `model` whatever `review` says.
- `plan` always runs on `model`.

The loop and Claude Code chat sessions apply job models. In an OpenCode or
Codex chat, the supervisor runs on its agent file's `model`.

`usage compare` before and after shows whether the send-back rate moved
against the tokens saved. `agents.py sync` writes a
project-level copy of the agent carrying them, so the model applies whether
the loop starts the supervisor or a chat session does. The headless loop also
passes them on the command line. Remove the block, sync, and the plugin's own
agent applies again.

**Adding a source directory later.** Use this for a mobile app, a second
service, an admin panel:

1. Run `add-agent` (e.g. `/sliced-loop:add-agent mobile apps/mobile ui`). It
   asks for anything missing.
2. It registers the agent, creates its memory file and repository, and writes
   its definition.
3. Restart the harness (Claude Code, OpenCode, Codex). Gemini CLI and Cursor
   pick it up right away.
4. Run `plan` with a brief for the new tree to give it work.

`agents.py list` shows every agent. The generated agent files are gitignored,
because they hold machine-specific paths. After cloning or a plugin update,
`status` says `SYNC`; run `agents.py sync`.

### Designs

If the UI should follow a design, tell `init` where it lives: a Figma file, a
Claude artifact, or anything else with a link. It's recorded in
`<workspace>/design/DESIGN.md`, and the supervisor attaches the relevant part to
each UI task.

A UI agent reads a design through whatever access its session has:
- Figma: a Figma MCP server.
- A Claude artifact: the Artifact tool in Claude Code.
- A public page: a web fetch.
- A file you exported into `<workspace>/design/`.

When a task points at a design it can't open, it **asks for access instead of
guessing**. It blocks the task with a `needs-access:` line that names exactly
what it needs. `status` and the loop's tick line report that as waiting on you.
Connect the server, share the link, or drop an export into `design/`, then note
in the task's thread that it's done. The supervisor unblocks it on the next
tick.

## The moving parts

One agent per source tree, two of the plugin's own, one workspace, one loop.

| agent | sees | does |
|-------|------|------|
| each `ui` agent | its own tree + the workspace | builds an interface against the published contracts |
| each `service` agent | its own tree + the workspace | builds a server, publishes its contract |
| `supervisor` | everything | plans, prioritises, accepts, unblocks — writes no code |
| `research` | the workspace only | answers a question with cited evidence |

The **workspace** is the only place the engineers meet. It holds the backlog,
each service's published API contract, the shared decisions every agent must
honour, and a memory file per agent.

The **loop** runs in the background, started with the `loop` command. Each tick
reads what changed since the last one, so a quiet tick costs almost nothing —
most of them are quiet. A tick with something in it makes the mechanical moves,
calls the supervisor only if a decision is needed, then wakes whoever has work,
each in a fresh session.

A **task** is a Markdown file with frontmatter: owner, status, priority,
dependencies, acceptance criteria, and a thread the agents append to. That file
is the whole coordination mechanism — there is no database and no state you
can't read or edit by hand.

## The board is local

The board lives in the plugin, not your project — nothing is copied into your
repo, and the only files it writes are the task files a drag edits.

Runtime state (the tick snapshot, anything cached later) goes in
`<workspace>/.state/`, which `init` gitignores. All of it is regenerable.

## Configuration

`.sliced-loop.json` at the repository root names every tree and its agent.
`init` and `add-agent` write it:

```json
{
  "workspace": ".claude/sliced-loop",
  "agents": {
    "frontend": { "path": "apps/web",     "role": "ui" },
    "backend":  { "path": "services/api", "role": "service", "model": "opus" },
    "mobile":   { "path": "apps/mobile",  "role": "ui", "focus": "React Native app", "model": "sonnet" }
  },
  "harnesses": ["claude"]
}
```

`harnesses` lists where agent files are generated; `agents.py sync --harness X`
adds one. Other optional keys: `idle_ticks` (see [When the loop stops](#when-the-loop-stops)),
`commit: false` to stop agents committing, `commit_workspace: false` to commit
only the trees (see [Repositories and commits](#repositories-and-commits)),
`headless` (see [The loop](#the-loop)), `supervisor` and `research` (see
[Agents](#agents)), and `away` (see [Away mode](#away-mode)). No agent can be
named `human` or use the `HU` prefix: those are the owner's tasks.

Any layout works, as long as no tree sits inside another or inside the
workspace. The hook, the CLI, the board and every agent brief read this file
rather than assuming. Without it the plugin is inert.

The original two-key form, `{"frontend": "web", "backend": "api"}`, still reads
as a `ui` and a `service` agent. See [Upgrading](#upgrading).

**The workspace sits inside `.claude/` on purpose:** out of your root listing,
but still in the repo. The backlog, memory files and published contract describe
the code, so they belong in version control beside it. If you gitignore
`.claude/` wholesale, `init` catches it and offers a fix — otherwise a teammate
who clones gets no backlog and the agents start blind.

## Repositories and commits

`init` and `add-agent` give every tree its own repository:

```
<root>/            repository — .sliced-loop.json and the workspace
├── <tree>/        its own repository, ignored by the root one
├── <tree>/        …one per agent
└── <tree>/
```

Each agent commits when it finishes a task, through `scripts/commit.py`. Its
code goes to its tree's repository, where nothing else writes. Its task file,
memory and contract or design exports go to the root repository. The message
is built from the task: the subject is `FE-004: <title>`, and the body gives
the status change and the agent's closing thread line. The research and
supervisor agents commit their workspace files the same way.

`commit.py` stages an explicit list of the agent's own files, never `git add
-A`. The workspace is shared, and agents run concurrently. It retries if another
agent holds git's lock, and runs pre-commit hooks rather than skipping them.
Nothing is ever pushed.

It never sweeps in an untracked tool-state folder, such as `supabase/.temp/`,
`.next/`, `.cache/` or `node_modules/`. It skips the folder and prints the
`.gitignore` line to add, and `init` offers those lines up front.

Real `.env` files are off limits to every agent. The one file outside its tree
an agent may write is the project root's `.env.example` (or `.env.*.example`),
with placeholder values only. That way a new setting reaches it, and the agent
names the setting in its closing thread line.

A few cases differ:
- **An existing monorepo.** If the root repository already tracks a tree,
  `init` asks before splitting it out. Splitting removes the tree from the root
  repository's index, and the new repository starts fresh. If you'd rather keep
  one repository, agents still commit only their own files in it.
- **A project inside a larger repository.** It uses that repository for the
  workspace.
- **Deliberate root commits.** If you commit the root repository by hand, say
  once per phase, set `"commit_workspace": false`. Agents then commit only
  their trees, and the workspace files wait for you.
- **Turning commits off.** Set `"commit": false` in `.sliced-loop.json`.

## What it creates

```
<workspace>/
├── PROJECT.md          what this is, scope, constraints, status
├── README.md           the coordination protocol
├── TEMPLATE.md         the task template
├── tasks/              one Markdown file per task
├── capabilities/       <service>/ — each service's published contract
├── memory/             <agent>.md per agent · decisions.md
├── design/             DESIGN.md — where the designs live, and how to reach them
├── reports/            the supervisor's plan, phase and pause reports
└── research/           findings, with sources
```

## Requirements

Python 3 for the tooling. `run` assumes npm in both trees it starts. Nothing
else — the plugin has no dependencies of its own.

## Limitations

- **Bash is a guard rail, not a jail.** File tools are enforced exactly; shell
  commands are only pattern-checked, and a shell has routes text can't see.
- **The loop is a background process on your machine.** It survives the chat,
  but not a reboot, and ends itself after 5 idle ticks. `loop status` shows
  whether it's running.
- **Running `supervise` by hand on Gemini CLI or Cursor doesn't chain.** It
  starts agents detached, so their next tasks wait for the next tick. `loop.py`
  chains on every harness.
- **A new agent needs a restart** on Claude Code, OpenCode and Codex, which load
  subagents at startup.
- **Codex and Cursor output is built from their docs.** It hasn't been run
  against those CLIs yet. The OpenCode and Gemini output loads in their CLIs.
- **Acceptance is only as good as the criteria** written into the task. Vague
  criteria, vague acceptance.
- **Screenshots need a browser tool** in the UI agent's session. Without one,
  the agent says so in the thread and the supervisor accepts on the tests
  alone.
- **`usage` reads Claude Code transcripts only.** On other harnesses it reports
  rework but not tokens, and a comparison is only as fair as the work in each
  period is alike.
- **Away mode's limits are rules, not walls.** The agents follow them, and the
  scope hook catches the common deploy and hosted-service commands, but a paid
  call or a sign-up through some other route isn't detected. The spend log
  holds only what agents report.
- **A usage limit is read from the session's output.** The loop recognises
  Claude Code's limit messages and common rate-limit errors. Another harness
  wording it differently is treated as an ordinary failure, and its task
  resumes once its claim goes stale.
- **`size: small` and `quick` trust the size call.** Nobody reviews that work
  before it lands, so the supervisor keeps both to one file, about 30 lines,
  and no contract change.

## Upgrading

Projects set up before per-tree agents (plugin 1.0.x) keep working, but need one
migration. `status` says `MIGRATE` until it's done:

```
python3 /path/to/sliced-loop/scripts/agents.py migrate --harness claude   # or your harness
```

It does three things:
- rewrites `.sliced-loop.json` with an `agents` map.
- moves the backend's contract from `capabilities/` to `capabilities/backend/`,
  with `git mv` so its history follows.
- writes the `frontend` and `backend` agent files.

Commit the result and restart the harness. The plugin no longer ships
`frontend` and `backend` itself. On Claude Code the plugin's agents are
namespaced (`sliced-loop:frontend`), and the scope hook never recognised those
names, so the two specialists ran unconfined there. Registered per project,
under their bare names, they're confined.
