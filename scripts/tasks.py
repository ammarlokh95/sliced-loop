#!/usr/bin/env python3
"""Task-state queries for the supervision loop.

    tasks.py changes [--peek]      what changed since the last check
    tasks.py status [--stale-after N]
                                   who is busy, who is idle, what is waiting
    tasks.py research [query]      research notes, filtered by title or slug
    tasks.py tick quiet|active [--limit N]
                                   count consecutive idle ticks; says STOP at the limit
    tasks.py record <agent> "<title>" --note "<what changed, what was run>"
                                   file a finished fast-path change as a `done` task
    tasks.py pause on|reported|off the pause flag the tick reads (loop.py --pause sets it too)
    tasks.py model <ID> [--harness H]
                                   the model a task runs on: its `model:`, else its
                                   agent's model for its size, else the agent's model
    tasks.py ask "<title>" --item "…" [--item "…"] [--blocks ID…] [--note "…"]
                                   open a task for the owner (HU-###): questions or
                                   inputs as checkboxes; the tasks it blocks wait on it
    tasks.py away [on [--until DATE] | off]
                                   away mode: with no argument, the rules in force
    tasks.py spend [log <usd> "<what>" [--agent A] [--task ID] | check <usd>]
                                   paid live calls: log one, check one fits the budget
    tasks.py limit [set "<message>" [--task ID…] [--rewind] | off]
                                   a usage limit: record one a session hit, or clear it

`changes` compares the task files against a snapshot and then updates it, so
each call reports only what is new since the previous call. That keeps a
supervision tick cheap and deterministic instead of asking the model to
remember what it saw fifteen minutes ago.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as cfg_module  # noqa: E402
import tasklib  # noqa: E402

SNAPSHOT = tasklib.state_dir() / "tasks.snapshot.json"


def fingerprint() -> dict[str, dict]:
    snap = {}
    for task in tasklib.load_tasks():
        try:
            digest = hashlib.sha256(
                (tasklib.tasks_dir() / task["file"]).read_bytes()
            ).hexdigest()[:16]
        except OSError:
            continue
        snap[task["file"]] = {
            "hash": digest,
            "id": task["id"],
            "status": task["status"],
            "owner": task["owner"],
            "title": task["title"],
        }
    return snap


def cmd_changes(args: argparse.Namespace) -> int:
    current = fingerprint()
    try:
        previous = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = None

    def save() -> None:
        if not args.peek:
            SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
            SNAPSHOT.write_text(json.dumps(current, indent=2, sort_keys=True), encoding="utf-8")

    if previous is None:
        save()
        print(f"first run — now tracking {len(current)} task file(s), nothing to review")
        return 0

    def tag(rec: dict) -> str:
        return f"{rec['id']} [{rec['owner']}]"

    lines = []
    for key, now in sorted(current.items()):
        was = previous.get(key)
        if was is None:
            lines.append(f"NEW      {tag(now)} {now['status']}: {now['title']}")
        elif was["status"] != now["status"]:
            lines.append(f"MOVED    {tag(now)} {was['status']} -> {now['status']}: {now['title']}")
        elif was["hash"] != now["hash"]:
            lines.append(f"EDITED   {tag(now)} {now['status']}: {now['title']}")
    for key, was in sorted(previous.items()):
        if key not in current:
            lines.append(f"REMOVED  {tag(was)} was {was['status']}: {was['title']}")

    save()
    print("\n".join(lines) if lines else "no changes")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    if tasklib.CFG["legacy"] or tasklib.legacy_contract():
        print("MIGRATE  this project uses the original two-agent layout — run "
              "`agents.py migrate --harness <yours>` before the next dispatch; until then "
              "the backend cannot write its contract and no tree agent is registered")
    else:
        import agents as agents_mod
        if (why := agents_mod.stale(tasklib.CFG)):
            more = f" (+{len(why) - 2} more)" if len(why) > 2 else ""
            print(f"SYNC     tree agent files need regenerating: {'; '.join(why[:2])}{more} — "
                  f"run `agents.py sync`, then restart the harness so it loads them")

    if (lim := tasklib.usage_limit()):
        print(f"LIMITED  a usage limit is in force until {lim['until_text']}; nothing is dispatched until then"
              + (f", then {', '.join(lim['interrupted'])} resume" if lim.get("interrupted") else ""))
    if (a := tasklib.away()):
        budget, spent, _ = tasklib.budget_left()
        print(f"AWAY     since {a['since']}" + (f" until {a['until']}" if a.get("until") else "")
              + f" · paid calls ${spent:.2f} of ${budget:.2f} · progress in reports/away-progress.md")
    if (p := tasklib.paused()):
        print(f"PAUSED   since {p['since']}: " + ("the pause report is written; starting the loop lifts it"
                                                  if p.get("reported") else
                                                  "in-flight work finishes, nothing new is dispatched"))
    tasks = tasklib.load_tasks()
    if not tasks:
        print("no tasks yet — the sliced-loop plan command turns a brief into a backlog")
        return 0

    w = max(9, *(len(o) + 1 for o in tasklib.OWNERS))
    for owner in tasklib.OWNERS:
        mine = [t for t in tasks if t["owner"] == owner]
        working = tasklib.by_priority([t for t in mine if t["status"] == "in-progress"])
        ready = tasklib.by_priority([t for t in mine if t["status"] == "ready"])
        blocked = tasklib.by_priority([t for t in mine if t["status"] == "blocked"])

        live = [(t, tasklib.claim_liveness(t, args.stale_after)) for t in working]
        stale = [(t, info) for t, info in live if info["stale"]]

        if stale:
            # A claim nothing has touched for longer than an agent session runs.
            # The session holding it is gone; without this the board reports BUSY
            # forever and the task is never dispatched again.
            detail = ", ".join(f"{t['id']} (idle {i['idle_minutes']}m)" for t, i in stale)
            state = f"STALE   abandoned claim on {detail}"
        elif working:
            state = "BUSY    on " + ", ".join(t["id"] for t in working)
            if ready:
                state += f"  ({len(ready)} ready behind it)"
        elif ready:
            nxt = ready[0]
            state = f"IDLE    next up {nxt['id']} ({nxt['priority'] or 'P?'}) {nxt['title']}"
            if len(ready) > 1:
                state += f"  (+{len(ready) - 1} more)"
        else:
            state = "IDLE    nothing ready"

        print(f"{owner:{w}} {state}")
        if stale:
            print(f"{'':{w}}         re-dispatch it as a resume — do not treat as busy")
        for t in blocked:
            if (need := tasklib.needs_access(t)):
                print(f"{'':{w}}         BLOCKED {t['id']} on access only a human can grant: {need}")
                continue
            on = ", ".join(t["depends_on"]) or "a question in its thread"
            print(f"{'':{w}}         BLOCKED {t['id']} on {on}")

    for label, status in (("awaiting acceptance", "review"), ("awaiting triage", "proposed")):
        pending = tasklib.by_priority([t for t in tasks if t["status"] == status])
        if pending:
            ids = ", ".join(f"{t['id']} ({t['priority'] or 'P?'})" for t in pending)
            print(f"supervisor {label}: {ids}")

    for t in tasklib.human_waiting(tasks):
        items = tasklib.checklist(t)
        left = sum(1 for ticked, _ in items if not ticked)
        blocks = [x["id"] for x in tasks if t["id"] in x["depends_on"] and x["status"] != "done"]
        print(f"OWNER    {t['id']} ({t['priority'] or 'P?'}) {t['title']}"
              + (f" — {left} of {len(items)} open" if items else "")
              + (f"; blocks {', '.join(blocks)}" if blocks else "")
              + f"  ({tasklib.tasks_dir().relative_to(tasklib.ROOT)}/{t['file']})")

    human = [t for t in tasks if tasklib.needs_access(t)]
    if human:
        print("waiting on a human: " + ", ".join(t["id"] for t in human)
              + " — grant the access its thread asks for, then say so there")

    sizes = tasklib.memory_sizes()
    over = [s for s in sizes if tasklib.memory_level(s[1], s[2]) == "compact"]
    near = [s for s in sizes if tasklib.memory_level(s[1], s[2]) == "warn"]
    size = lambda n, l, c: f"{n} {l} lines/{c // 1000}k chars"
    if over:
        print(f"memory NEEDS COMPACTION (>= {tasklib.COMPACT_AT} lines or "
              f"{tasklib.COMPACT_CHARS // 1000}k chars): " + ", ".join(size(*s) for s in over))
        print(f"{'':{w}}         its owner condenses it at the end of its next task")
    if near:
        print("memory approaching compaction: " + ", ".join(size(*s) for s in near))
    return 0


def cmd_tick(args: argparse.Namespace) -> int:
    r = tasklib.record_tick(args.kind == "quiet", tasklib.idle_limit(args.limit))
    if r["stop"]:
        print(f"idle tick {r['count']} of {r['limit']} — STOP: end the supervision loop")
    elif r["why"] == "idle":
        of = f" of {r['limit']}" if r["limit"] else " (no limit)"
        print(f"idle tick {r['count']}{of}")
    elif r["why"] == "active":
        print("active tick — idle count reset")
    else:
        print(f"quiet, but not idle ({r['why']}) — idle count reset")
    return 0


def next_id(prefix: str) -> str:
    nums = [int(m.group(1)) for p in tasklib.tasks_dir().glob(f"{prefix}-*.md")
            if (m := re.match(rf"^{re.escape(prefix)}-(\d+)", p.name))]
    return f"{prefix}-{max(nums, default=0) + 1:03d}"


def cmd_record(args: argparse.Namespace) -> int:
    """A fast-path change, made outside the loop, written up so the history stays whole."""
    if args.agent not in tasklib.OWNERS:
        print(f"unknown agent {args.agent!r} — one of: {', '.join(tasklib.OWNERS)}", file=sys.stderr)
        return 2
    title = " ".join(args.title.split())
    note = " ".join(args.note.split())
    tid = next_id(tasklib.AGENTS[args.agent]["prefix"])
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].rstrip("-") or "quick-fix"
    today = date.today().isoformat()
    path = tasklib.tasks_dir() / f"{tid}-{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    tasklib._write_atomic(path, f"""---
id: {tid}
title: {title}
owner: {args.agent}
status: done
priority: P3
size: small
created: {today}
updated: {today}
requested_by: human
depends_on: []
---

## Goal

{title}

## Thread

- {today} human: fast path, no supervisor round — {note}
""")
    print(f"{tid} recorded as done: {path.relative_to(tasklib.ROOT)}")
    return 0


def cmd_model(args: argparse.Namespace) -> int:
    task = next((t for t in tasklib.load_tasks() if t["id"] == args.task), None)
    if task is None:
        print(f"no task with id {args.task!r}", file=sys.stderr)
        return 2
    harness = args.harness or (cfg_module.setting("harnesses", ["claude"], tasklib.ROOT) or ["claude"])[0]
    model = tasklib.model_for_task(task, harness)
    agent = tasklib.AGENTS.get(task["owner"], {})
    if task["model"]:
        why = "the task's own model: line"
    elif cfg_module.model_for_task(agent, harness, {"size": task["size"]}) != cfg_module.model_for(agent, harness):
        why = f"{task['owner']}'s model for size {cfg_module.task_size(task)}"
    else:
        why = f"{task['owner']}'s model"
    print(f"{model or 'default'}  ({why}, on {harness})")
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    """A task for the owner: what only they can answer or provide."""
    tasks = {t["id"]: t for t in tasklib.load_tasks()}
    unknown = [b for b in args.blocks if b not in tasks]
    if unknown:
        print(f"no task with id {', '.join(unknown)}", file=sys.stderr)
        return 2
    title = " ".join(args.title.split())
    tid = next_id(cfg_module.HUMAN_PREFIX)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].rstrip("-") or "question"
    today = date.today().isoformat()
    items = "\n".join(f"- [ ] {' '.join(i.split())}" for i in args.item)
    blocks = ", ".join(args.blocks) or "nothing yet"
    path = tasklib.tasks_dir() / f"{tid}-{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    tasklib._write_atomic(path, f"""---
id: {tid}
title: {title}
owner: human
status: ready
priority: {args.priority}
created: {today}
updated: {today}
requested_by: {args.by}
depends_on: []
---

## Goal

{(' '.join(args.note.split()) if args.note else title)}

## For the owner

Tick each item once it's answered or done, and write the answer under it.
When every box is ticked, the loop marks this done and the work waiting on it
goes ahead. Blocks: {blocks}.

{items}

## Thread

- {today} {args.by}: opened for the owner
""")
    for b in args.blocks:
        t = tasks[b]
        f = tasklib.find_task_file(b)
        text = f.read_text(encoding="utf-8")
        m = tasklib.FRONTMATTER.match(text)
        deps = [*t["depends_on"], tid]
        front = tasklib._set_field(m.group(1), "depends_on", f"[{', '.join(deps)}]")
        tasklib._write_atomic(f, f"---\n{front}\n---\n{m.group(2)}")
        if t["status"] in ("ready", "proposed", "in-progress"):
            tasklib.set_status(b, "blocked", f"{args.by}: waiting on the owner — {tid}")
    print(f"{tid} opened for the owner: {path.relative_to(tasklib.ROOT)}"
          + (f"; {', '.join(args.blocks)} {'waits' if len(args.blocks) == 1 else 'wait'} on it"
             if args.blocks else ""))
    return 0


def cmd_away(args: argparse.Namespace) -> int:
    if args.state == "on":
        info = tasklib.set_away(True, args.until)
        print(f"away since {info['since']}" + (f" until {args.until}" if args.until else ""))
        return 0
    if args.state == "off":
        print("away mode off" if tasklib.set_away(False) else "away mode was not on")
        return 0
    info = tasklib.away()
    if not info:
        print("not away — the owner can be asked; the away rules don't apply")
        return 0
    budget, spent, left = tasklib.budget_left()
    limits = tasklib.away_limits()
    print(f"AWAY since {info['since']}" + (f" until {info['until']}" if info.get("until") else "") + ". Rules:")
    print("- An owner decision that blocks work: take the option easiest to undo, and log it in "
          "reports/decisions-while-away.md (what, why, how to undo). Work that needs no decision goes on.")
    print(f"- Paid live calls: ${spent:.2f} of ${budget:.2f} spent, ${max(left, 0):.2f} left. Check a call "
          f"fits first (`tasks.py spend check <usd>`), log it after (`tasks.py spend log …`).")
    print("- Paid eval or test runs beyond the fixtures: don't run them. Prepare the command with a cost "
          "estimate, as an owner task (`tasks.py ask`).")
    if limits:
        print(f"- Not while away: {tasklib.away_limit_text()} — prepare them as an owner task instead.")
    return 0


def cmd_spend(args: argparse.Namespace) -> int:
    budget, spent, left = tasklib.budget_left()
    on = tasklib.away() is not None
    if args.action == "log":
        if args.usd is None or not args.what:
            print('usage: tasks.py spend log <usd> "<what>" [--agent A] [--task ID]', file=sys.stderr)
            return 2
        tasklib.log_spend(args.usd, " ".join(args.what), args.agent, args.task)
        _, spent, left = tasklib.budget_left()
        print(f"logged ${args.usd:.2f}" + (f" — ${spent:.2f} of ${budget:.2f} spent while away"
                                           + (" (OVER BUDGET)" if left < 0 else "") if on else ""))
        return 0
    if args.action == "check":
        if args.usd is None:
            print("usage: tasks.py spend check <usd>", file=sys.stderr)
            return 2
        if not on:
            print("ok — not away, no budget in force")
            return 0
        if args.usd <= left:
            print(f"ok — ${args.usd:.2f} fits; ${left - args.usd:.2f} would be left of ${budget:.2f}")
            return 0
        print(f"OVER — ${args.usd:.2f} is more than the ${max(left, 0):.2f} left of the ${budget:.2f} away budget. "
              f"Don't make the call: prepare it as an owner task with its cost.")
        return 1
    rows = tasklib.spends((tasklib.away() or {}).get("since", ""))
    total = sum(float(r.get("usd") or 0) for r in rows)
    print(f"paid calls{' while away' if on else ''}: {len(rows)}, ${total:.2f}"
          + (f" of ${budget:.2f}" if on else ""))
    for r in rows[-10:]:
        print(f"  {r['at']}  ${float(r['usd']):.2f}  {r.get('agent') or '?'} {r.get('task') or ''}  {r['what']}")
    return 0


def cmd_limit(args: argparse.Namespace) -> int:
    if args.action == "off":
        tasklib.clear_limit()
        cut = tasklib.interrupted()
        print("usage limit cleared" + (f"; {', '.join(cut)} resume on the next tick" if cut else ""))
        return 0
    if args.action == "set":
        text = " ".join(args.message)
        hit, until, _ = tasklib.limit_in_text(text)
        until = until or tasklib.parse_reset(text)
        info = tasklib.set_limit(until, text[:200], args.task)
        if args.rewind:
            import tick
            tick.rewind()
        print(f"usage limit recorded until {info['until_text']}"
              + ("" if until else f" (no reset time in the message: retrying in "
                                  f"{tasklib.LIMIT_FALLBACK_MINUTES} minutes)")
              + (f"; owed a resume after it: {', '.join(info['interrupted'])}" if info["interrupted"] else "")
              + ("; the supervisor's tick re-runs after it" if args.rewind else ""))
        return 0
    lim = tasklib.usage_limit()
    print(f"usage limit until {lim['until_text']}: {lim.get('line', '')}" if lim else "no usage limit in force")
    if (cut := tasklib.interrupted()):
        print(f"owed a resume: {', '.join(cut)}")
    return 0


def cmd_pause(args: argparse.Namespace) -> int:
    info = tasklib.set_pause(args.state)
    if args.state == "off":
        print("pause lifted" if info else "no pause was in force")
    else:
        print(f"paused since {info['since']}" + (" — the pause report is written" if info["reported"] else
                                                  " — finishing in-flight work"))
    return 0


def cmd_research(args: argparse.Namespace) -> int:
    query = " ".join(args.query)
    matches = tasklib.research_files(query)
    if not matches:
        if query:
            print(f"no research note matches {query!r}")
            others = tasklib.research_files()
            if others:
                print("available:")
                for r in others:
                    print(f"  {r['slug']}: {r['title']}")
        else:
            print("no research notes yet — ask the research agent a question")
        return 1

    print(f"{len(matches)} match(es)" if query else f"{len(matches)} note(s)")
    for r in matches:
        print(f"\n  {r['slug']}")
        print(f"    {r['title']}")
        if r["question"]:
            print(f"    asked: {r['question']}")
        if r["confidence"]:
            print(f"    confidence {r['confidence']}")
        print(f"    {r['path']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    changes = sub.add_parser("changes", help="what changed since the last check")
    changes.add_argument("--peek", action="store_true", help="report without advancing the snapshot")
    changes.set_defaults(fn=cmd_changes)

    status = sub.add_parser("status", help="who is busy, who is idle, what is waiting")
    status.add_argument("--stale-after", type=int, default=tasklib.STALE_AFTER_MINUTES,
                        metavar="N",
                        help=f"minutes of no activity before a claim reads as abandoned "
                             f"(default {tasklib.STALE_AFTER_MINUTES})")
    status.set_defaults(fn=cmd_status)

    tick = sub.add_parser("tick", help="record a supervision tick; say when the loop should end")
    tick.add_argument("kind", choices=["quiet", "active"])
    tick.add_argument("--limit", type=int, metavar="N",
                      help=f"idle ticks before stopping (default: idle_ticks in config, else "
                           f"{tasklib.IDLE_TICKS}; 0 = never)")
    tick.set_defaults(fn=cmd_tick)

    record = sub.add_parser("record", help="file a finished fast-path change as a done task")
    record.add_argument("agent")
    record.add_argument("title")
    record.add_argument("--note", required=True, help="what changed and which tests were run")
    record.set_defaults(fn=cmd_record)

    model = sub.add_parser("model", help="the model a task runs on")
    model.add_argument("task")
    model.add_argument("--harness", help="default: the first of `harnesses` in config, else claude")
    model.set_defaults(fn=cmd_model)

    pause = sub.add_parser("pause", help="set the pause flag the tick reads")
    pause.add_argument("state", choices=["on", "reported", "off"])
    pause.set_defaults(fn=cmd_pause)

    ask = sub.add_parser("ask", help="open a task for the owner (HU-###)")
    ask.add_argument("title")
    ask.add_argument("--item", action="append", required=True, help="one question or input; repeat")
    ask.add_argument("--blocks", nargs="*", default=[], metavar="ID", help="tasks that wait on the answer")
    ask.add_argument("--note", help="the context the owner needs, in a sentence or two")
    ask.add_argument("--priority", default="P1", choices=["P0", "P1", "P2", "P3"])
    ask.add_argument("--by", default="supervisor", help="who is asking (default supervisor)")
    ask.set_defaults(fn=cmd_ask)

    away = sub.add_parser("away", help="away mode: show its rules, or turn it on or off")
    away.add_argument("state", nargs="?", choices=["on", "off"])
    away.add_argument("--until", default="", metavar="DATE")
    away.set_defaults(fn=cmd_away)

    spend = sub.add_parser("spend", help="paid live calls against the away budget")
    spend.add_argument("action", nargs="?", choices=["log", "check"])
    spend.add_argument("usd", nargs="?", type=float)
    spend.add_argument("what", nargs="*")
    spend.add_argument("--agent", default="")
    spend.add_argument("--task", default="")
    spend.set_defaults(fn=cmd_spend)

    limit = sub.add_parser("limit", help="a usage limit: show, record or clear")
    limit.add_argument("action", nargs="?", choices=["set", "off"])
    limit.add_argument("message", nargs="*", help="the limit message, e.g. \"resets 9:30pm\"")
    limit.add_argument("--task", nargs="*", default=[], metavar="ID", help="claims it interrupted")
    limit.add_argument("--rewind", action="store_true", help="the supervisor was cut short: re-run its tick")
    limit.set_defaults(fn=cmd_limit)

    research = sub.add_parser("research", help="research notes, filtered")
    research.add_argument("query", nargs="*")
    research.set_defaults(fn=cmd_research)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
