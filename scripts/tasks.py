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

    research = sub.add_parser("research", help="research notes, filtered")
    research.add_argument("query", nargs="*")
    research.set_defaults(fn=cmd_research)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
