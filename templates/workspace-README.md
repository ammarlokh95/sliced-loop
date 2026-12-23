# <workspace>

The shared workspace. It is the **only** place the agents meet — each is
confined to its own source tree and cannot read another's, so every requirement, answer,
and status change passes through here.

```
<workspace>/
├── PROJECT.md          what this is, scope, constraints, status
├── TEMPLATE.md         copy this to open a task
├── tasks/              one Markdown file per task
├── capabilities/       <service>/ — what each service exposes (it writes, the rest read)
├── memory/             <agent>.md per agent · decisions.md
├── design/             DESIGN.md — where the designs live and how to reach them
├── reports/            plan, phase and pause reports · away-progress.md and
│                       decisions-while-away.md while the owner is away
└── research/           findings, with sources
```

## Task files

One file per task — `tasks/<ID>-<slug>.md`. File-per-task means two agents never
write the same file. Each agent has a task-ID prefix — `FE-###`, `BE-###`,
`MO-###`; `agents.py list` shows them — and the next ID is the highest existing
number for that prefix:

```bash
ls tasks/ | grep -o '^BE-[0-9]*' | sort -V | tail -1
```

## Status lifecycle

| status        | meaning                                              | who sets it |
|---------------|------------------------------------------------------|-------------|
| `proposed`    | filed, not yet prioritized                            | anyone      |
| `ready`       | prioritized and available to claim                    | supervisor  |
| `in-progress` | claimed and being worked                              | owner       |
| `blocked`     | waiting on `depends_on`, or on an unanswered question | owner       |
| `review`      | work complete, awaiting acceptance                    | owner       |
| `done`        | accepted                                              | supervisor (owner, for `size: small`) |

The owner moves its own task through `in-progress`, `blocked`, and `review`.
Only the supervisor promotes `proposed` → `ready` and accepts `review` → `done`.
The exception is a task the supervisor marked `size: small` (one file, roughly
under 30 lines, no contract change). Its owner runs the tests that cover it
and closes it straight to `done`.

`size:` is `small`, `medium` (the default) or `large`, by scope. It can also
pick the model the task runs on, when `.sliced-loop.json` gives the agent a
`model_by_size`. A `model:` line in the task outranks that. The supervisor sets
it for work where correctness matters more than size suggests.
That split is deliberate: the supervisor decides **what** gets built next and in
what order; the owning agent decides **how**, and that decision is not
overridden.

A task that proves bigger than it looked may be split by its owner: it hands in
a working, tested part and moves the criteria it did not reach into a new
`proposed` task of its own that depends on this one, saying so in the thread.
The supervisor accepts the part and triages the rest.

Always bump `updated:` and append a `## Thread` line when you change anything.
Append one at natural checkpoints too, so a session cut off by a usage limit
leaves a precise trail.

## Verifying once

The owner runs the full test suite once, before `review`, and puts the command
and its summary in the thread. The supervisor's acceptance is the official
check. It re-runs the suite only if the tree changed since the task's commit,
and records `verified <commit>: <summary>` in the thread. A `ui` task that
changes what users see also carries screenshots at a mobile and a desktop
width, in `.state/screenshots/<ID>/`, or a reason they were skipped.

## Settings

Real `.env` files are off limits to every agent. A new environment variable goes
into a `.env.example` (in the agent's tree, or the project root's) with a
placeholder value, and is named in the task's thread. The supervisor lists the
new ones in its phase report.

## Memory

Three files, so a fresh session starts productive instead of re-deriving what it
already knew:

| file | owner | contents |
|------|-------|----------|
| `memory/<agent>.md` | that agent | its stack, layout, conventions, decisions, gotchas |
| `memory/decisions.md` | supervisor | cross-boundary rules every agent must honour |

Rewritten in place — superseded lines replaced, never stacked. No hard limit:
keep what a fresh session needs. The `status` command warns at 80 lines or 10k
characters and flags at 100 lines or 12k, and the owning agent then **condenses** the file while closing out
its next task. Ownership is enforced: no agent can write another's.

## Cross-agent requests

No agent edits another's code. To get something from another tree, open a task
owned by its agent with `status: proposed` and `requested_by:` yourself, then
link it from your own task's `depends_on:` and set yourself to `blocked`.

A request to a service must state the contract precisely — method, path,
auth, request body, response JSON with field types, status codes, error shape,
pagination. "I need the user's orders" is not a request; the endpoint signature
is.

## The owner's tasks

What only the owner can answer or provide (a price, a key, an account, approval
for a paid run) goes in an **owner task**: `owner: human`, ID `HU-###`, one
checkbox per item. It's never dispatched; `status` and the board show it as
waiting on you. Tasks that need it list it in `depends_on` and stay blocked.
Answer under each item and tick it; once every box is ticked, the loop marks
the task done, the tasks waiting on it go ahead, and the supervisor acts on the
answers. Open one with
`tasks.py ask "<title>" --item "<question>" --blocks <ID>`. To move a question
parked on an agent's task, set that task's `owner:` to `human`.

## Away mode

`loop away <date>` tells everyone the owner can't be asked. Until `loop back`
or that date:
- a decision that blocks work takes the option easiest to undo, logged in
  `reports/decisions-while-away.md` with how to undo it; one that can't be
  undone cheaply becomes an owner task. Other work carries on.
- paid live calls stay within `"away": {"paid_budget_usd": N}` in
  `.sliced-loop.json`. Each is logged with `tasks.py spend log`, to
  `.state/spend.jsonl`. Paid eval or test runs beyond the fixtures aren't run,
  only prepared as an owner task with the command and a cost estimate.
- no sign-ups, accepting terms, directory submissions, deploys or changes to
  hosted services, unless `"away": {"allow": [...]}` lifts one.
- `reports/away-progress.md` is kept current for reading on a phone.

## Answering a question

Questions live in the `## Thread` of the task they concern. Append, never
rewrite history. When a thread unblocks you, move yourself off `blocked` in the
same edit.

## capabilities/

Each service publishes its contract in `capabilities/<service>/`: `openapi.yaml`
is its API surface and `CAPABILITIES.md` the human-readable summary. The service
updates both whenever an endpoint lands, changes, or is deprecated — part of
finishing the task, not a follow-up. Every other agent reads them as the
contract and cannot write there; if something is wrong, it opens a task for
that service's agent.

## Designs and access

`design/DESIGN.md` lists every design source: its link, what it covers, how an
agent opens it (Figma MCP, the Artifact tool, a web fetch, or an export in
`design/`), and whether that has been verified. A UI task that follows a
design names the exact frame or section in its `## Design` section.

An agent that cannot open a source it needs **does not guess the design**. It
sets its task `blocked` and appends one thread line saying exactly what is
missing:

```
- 2026-09-24 mobile: needs-access: figma checkout-flow — no Figma MCP server in this session; connect one, or export "Cart / mobile" to design/checkout/
```

Only a human can grant access, so the status command reports these tasks as
waiting on you. Once access is granted, add a thread line saying so, e.g.
`- <date> human: access granted — Figma MCP connected`. The supervisor then
moves the task back to `ready`.
