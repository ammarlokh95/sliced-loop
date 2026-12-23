#!/usr/bin/env python3
"""One supervision tick, worked out without a model.

    tick.py plan [--peek] [--harness H] [--json]
                    what this tick must do: the changes, the mechanical moves it
                    made, who to dispatch, and whether the supervisor is needed
    tick.py next [--harness H] [--json]
                    who to dispatch now, on what, and (with --harness) on which
                    model (after the supervisor ran)

Most of a tick is bookkeeping a script can do, and a model reading files to do
it is where the tokens went. So:

- **Mechanical moves are made here.** A `blocked` task whose `depends_on` are
  all `done`, and which is not waiting on access only a human can grant, goes
  back to `ready`.
- **Dispatch is decided here.** Each agent that is not busy gets its
  highest-priority `ready` task whose dependencies are done, or a resume of its
  own STALE claim. The supervisor steers dispatch through status and priority;
  it does not name agents.
- **The supervisor is called only for judgment:** work awaiting acceptance, a
  newly proposed task, a question asked in a blocked task's thread, or an agent
  with nothing ready while its proposed work waits for triage. When it is
  called, it gets a digest of just those tasks — the sections it needs and the
  thread lines new since the last tick — instead of opening every file.
- **Verify once.** For work awaiting acceptance, the digest says whether the
  owner's tree changed since the task's commit. If it didn't, the worker's full
  test run stands and the supervisor doesn't repeat it.
- **Phase end.** When nothing is ready, in progress, blocked or in review and
  tasks were finished since the last phase report, the supervisor is called to
  bring PROJECT.md's status up to date and write the phase report.
- **Pause.** While a pause is in force (`loop.py --pause`), only dead claims are
  resumed and no review round runs. Once nothing is in flight, the supervisor
  writes the pause report, once.
- **Usage limit.** While a recorded usage limit is in force, the tick does
  nothing and advances nothing. Once it resets, each claim the limit
  interrupted is resumed at once.
- **The owner's tasks** (`owner: human`) are never dispatched. Once every
  checkbox in one is ticked, it is marked done; the supervisor is told, and
  tasks that depend on it unblock.
- **Away.** While the owner is away, the tick keeps `reports/away-progress.md`
  current, and the supervisor's digest carries the away rules.

`plan` advances its own snapshot (separate from `tasks.py changes`, which is
for humans) unless `--peek`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tasklib  # noqa: E402

SNAPSHOT = tasklib.state_dir() / "tick.snapshot.json"
# Which version of each task the supervisor was last shown. A task goes back to
# it only once it has changed since — otherwise a review it chose to leave
# open would summon it on every tick, and the loop would never go idle.
PRESENTED = tasklib.state_dir() / "presented.json"
SECTION_LINES = 40   # longest a digest section gets before it is cut
THREAD_TAIL = 6      # thread lines shown for a task the snapshot has not seen
# The finished tasks the last phase report covered, so the next one reports
# only what is new.
PHASE = tasklib.state_dir() / "phase.json"
OPEN = ("ready", "in-progress", "blocked", "review")
# The last advanced state, so a supervisor session a usage limit cut short can
# be rewound and its tick re-run after the reset (`rewind`).
BACKUP = tasklib.state_dir() / "tick.prev.json"


# --- reading tasks ----------------------------------------------------------

def thread_lines(body: str) -> list[str]:
    heading = re.search(r"^## Thread[^\n]*$", body, re.M)
    if not heading:
        return []
    out = []
    for line in body[heading.end():].splitlines():
        if line.startswith("## "):
            break
        if line.strip():
            out.append(line.rstrip())
    return out


def section(body: str, name: str) -> list[str]:
    m = re.search(rf"^## {re.escape(name)}[^\n]*$", body, re.M)
    if not m:
        return []
    lines = []
    for line in body[m.end():].splitlines():
        if line.startswith("## "):
            break
        lines.append(line.rstrip())
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if len(lines) > SECTION_LINES:
        lines = lines[:SECTION_LINES] + [f"… ({len(lines) - SECTION_LINES} more lines in the task file)"]
    return lines


def fingerprint(tasks: list[dict]) -> dict[str, dict]:
    snap = {}
    for t in tasks:
        try:
            digest = hashlib.sha256((tasklib.tasks_dir() / t["file"]).read_bytes()).hexdigest()[:16]
        except OSError:
            continue
        snap[t["id"]] = {"hash": digest, "status": t["status"], "owner": t["owner"],
                         "title": t["title"], "thread": len(thread_lines(t["body"]))}
    return snap


def load_snapshot() -> dict | None:
    try:
        return json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_snapshot(tasks: list[dict]) -> None:
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(json.dumps(fingerprint(tasks), indent=2, sort_keys=True), encoding="utf-8")


# --- the plan ---------------------------------------------------------------

def deps_done(t: dict, by_id: dict[str, dict]) -> bool:
    return all(by_id.get(d, {}).get("status") == "done" for d in t["depends_on"])


def unblockable(t: dict, by_id: dict[str, dict]) -> bool:
    return (t["status"] == "blocked" and bool(t["depends_on"]) and deps_done(t, by_id)
            and not tasklib.needs_access(t))


def dispatch_list(tasks: list[dict], stale_after: int = tasklib.STALE_AFTER_MINUTES) -> list[dict]:
    """Who to wake now: per agent, a resume of its dead claim, or its next task.
    Nobody while a usage limit is in force. A claim whose session the limit
    ended counts as dead at once, unless that agent still has a session running."""
    if tasklib.usage_limit():
        return []
    by_id = {t["id"]: t for t in tasks}
    running = {s["agent"] for s in tasklib.running_sessions()}
    cut = set(tasklib.interrupted())
    out = []
    for agent in tasklib.OWNERS:
        if agent in running:
            continue
        mine = [t for t in tasks if t["owner"] == agent]
        claims = [t for t in mine if t["status"] == "in-progress"]
        stale = [t for t in claims if t["id"] in cut or tasklib.claim_liveness(t, stale_after)["stale"]]
        if len(stale) < len(claims):
            continue  # a live claim: busy
        if stale:
            t = tasklib.by_priority(stale)[0]
            out.append({"agent": agent, "task": t["id"], "title": t["title"], "resume": True, "_task": t})
            continue
        ready = [t for t in tasklib.by_priority(mine) if t["status"] == "ready" and deps_done(t, by_id)]
        if ready:
            out.append({"agent": agent, "task": ready[0]["id"], "title": ready[0]["title"], "resume": False,
                        "_task": ready[0]})
    return out


def dispatch_line(d: dict, harness: str | None) -> str:
    """`DISPATCH <agent> <task>[ (resume)] [model <m>]: <title>` — the model the
    task resolves to, which an in-session dispatcher passes to its Agent tool."""
    model = tasklib.model_for_task(d["_task"], harness) if harness and d.get("_task") else ""
    return (f"DISPATCH {d['agent']} {d['task']}{' (resume)' if d['resume'] else ''}"
            f"{f' [model {model}]' if model else ''}: {d['title']}")


def public(d: dict, harness: str | None) -> dict:
    out = {k: v for k, v in d.items() if not k.startswith("_")}
    if harness and d.get("_task"):
        out["model"] = tasklib.model_for_task(d["_task"], harness)
    return out


JOB_OF = {"review": "review", "proposed": "triage", "triage": "triage", "question": "question",
          "answered": "answered"}


def jobs_for(focus: list[dict], mode: str) -> list[str]:
    """What this supervisor session is for, as `model_by_job` names it. Work
    that ran on a stronger model — its own `model:` line, or size large — is
    reviewed as `review-critical`, which no job model covers: it gets the
    supervisor's own model."""
    import config as cfg_module
    jobs = set()
    for t in focus:
        job = JOB_OF[t["why"]]
        if job == "review" and (t.get("model") or cfg_module.task_size(t) == "large"):
            job = "review-critical"
        jobs.add(job)
    if mode == "phase-end":
        jobs.add("phase-end")
    elif mode == "pause-report":
        jobs.add("pause")
    return sorted(jobs)


def supervisor_agent(harness: str | None, jobs: list[str] | None = None) -> tuple[str, str, str]:
    """(agent name to spawn, model, effort) for the supervisor in `harness`.
    With a "supervisor" block in config, `agents.py sync` writes a project-level
    agent carrying its model, and that is the one to spawn. `jobs` can pick
    another model through `model_by_job`."""
    import config as cfg_module
    spec = tasklib.CFG["plugin_agents"].get("supervisor", {})
    model = cfg_module.supervisor_model(spec, harness or "", jobs or [])
    name = "supervisor"
    if harness == "claude":
        import agents as agents_mod
        local = tasklib.ROOT / ".claude" / "agents" / "supervisor.md"
        if not (local.is_file() and agents_mod.is_generated(local)):
            name = "sliced-loop:supervisor"
    return name, model, spec.get("effort", "")


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else ""


def verify_note(t: dict) -> str:
    """Whether the worker's test run still describes the owner's tree."""
    tree = tasklib.TREES.get(t["owner"])
    if tree is None or not tree.is_dir():
        return ""
    sha = _git(tree, "log", "-1", "--format=%h", f"--grep=^{re.escape(t['id'])}:", "--", ".")
    if not sha:
        return "Verify: no commit for this task found in its tree — run the tests yourself."
    later = _git(tree, "log", "--oneline", f"{sha}..HEAD", "--", ".").splitlines()
    dirty = [l for l in _git(tree, "status", "--porcelain", "--untracked-files=all", "--", ".").splitlines()
             if not (l.startswith("??") and tasklib.tool_state_dir(l[3:]))]
    if not later and not dirty:
        return (f"Verify: the tree is unchanged since this task's commit {sha}, so the worker's "
                f"full test run stands. Don't re-run the suite; cite {sha} and its summary.")
    why = ", ".join(x for x in (f"{len(later)} later commit(s)" if later else "",
                                f"{len(dirty)} uncommitted change(s)" if dirty else "") if x)
    return f"Verify: the tree changed since this task's commit {sha} ({why}) — run the full suite once."


def load_phase() -> list[str]:
    try:
        return list(json.loads(PHASE.read_text(encoding="utf-8")).get("done", []))
    except (OSError, ValueError):
        return []


def phase_end(tasks: list[dict]) -> list[dict]:
    """Tasks finished since the last phase report, once the board has drained.
    The owner's open tasks don't hold a phase open; the agents' do."""
    if any(t["status"] in OPEN and not tasklib.is_human(t) for t in tasks):
        return []
    reported = set(load_phase())
    return [t for t in tasks if t["status"] == "done" and t["id"] not in reported and not tasklib.is_human(t)]


def load_presented() -> dict[str, str]:
    try:
        return json.loads(PRESENTED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def judgment(tasks: list[dict], changes: list[dict], new_lines: dict[str, list[str]],
             dispatch: list[dict]) -> tuple[list[str], list[dict]]:
    """(why the supervisor is needed, the tasks it needs to see)."""
    by_id = {t["id"]: t for t in tasks}
    changed = {c["id"] for c in changes}
    hashes = {tid: f["hash"] for tid, f in fingerprint(tasks).items()}
    presented = load_presented()
    seen = lambda t: presented.get(t["id"]) == hashes.get(t["id"])  # noqa: E731
    reasons, focus = [], {}

    for t in tasks:
        if seen(t):
            continue  # shown to the supervisor already, unchanged since
        if tasklib.is_human(t):
            # The owner's tasks need the supervisor only once answered.
            if t["status"] == "done" and t["id"] in changed:
                reasons.append(f"{t['id']} [human] answered by the owner")
                focus[t["id"]] = "answered"
            continue
        if t["status"] == "review":
            reasons.append(f"{t['id']} [{t['owner']}] awaits acceptance")
            focus[t["id"]] = "review"
        elif t["status"] == "proposed" and t["id"] in changed:
            reasons.append(f"{t['id']} [{t['owner']}] newly proposed by {t['requested_by'] or '?'}")
            focus[t["id"]] = "proposed"
        elif t["status"] == "blocked" and t["id"] in changed and not tasklib.needs_access(t):
            fresh = new_lines.get(t["id"], [])
            waiting_on_deps = t["depends_on"] and not deps_done(t, by_id) and not any("?" in l for l in fresh)
            if not waiting_on_deps:
                reasons.append(f"{t['id']} [{t['owner']}] blocked on a question in its thread")
                focus[t["id"]] = "question"

    dispatched = {d["agent"] for d in dispatch}
    busy = {s["agent"] for s in tasklib.running_sessions()} | {
        t["owner"] for t in tasks if t["status"] == "in-progress"}
    for agent in tasklib.OWNERS:
        if agent in dispatched or agent in busy:
            continue
        waiting = [t for t in tasks if t["owner"] == agent and t["status"] == "proposed"]
        if waiting and not all(seen(t) for t in waiting):
            reasons.append(f"{agent} has nothing ready; {len(waiting)} proposed task(s) await triage")
            for t in tasklib.by_priority(waiting)[:5]:
                focus.setdefault(t["id"], "triage")

    ordered = [by_id[i] | {"why": w} for i, w in focus.items() if i in by_id]
    return reasons, ordered


def digest(tasks: list[dict], new_lines: dict[str, list[str]]) -> str:
    """Only what the supervisor needs, per task."""
    parts = []
    for t in tasks:
        head = (f"### {t['id']} [{t['owner']}] {t['status']} · {t['priority'] or 'P?'} · {t['title']}"
                f"  ({tasklib.tasks_dir().name}/{t['file']})")
        body = [head]
        if t["depends_on"]:
            body.append(f"depends_on: {', '.join(t['depends_on'])}")
        wanted = {"review": ["Acceptance criteria"],
                  "proposed": ["Goal", "Acceptance criteria", "Contract"],
                  "triage": ["Goal"],
                  "question": [],
                  "answered": ["For the owner"]}[t["why"]]
        for name in wanted:
            lines = section(t["body"], name)
            if lines:
                body += [f"{name}:", *lines]
        fresh = new_lines.get(t["id"])
        if fresh is None:
            fresh = thread_lines(t["body"])[-THREAD_TAIL:]
            label = "Thread (latest):"
        else:
            label = "New in thread:"
        if fresh and t["why"] != "triage":
            body += [label, *fresh]
        if t["why"] == "review" and (note := verify_note(t)):
            body.append(note)
        parts.append("\n".join(body))
    return "\n\n".join(parts)


def phase_digest(finished: list[dict], tasks: list[dict]) -> str:
    waiting = [t for t in tasks if t["status"] == "proposed"]
    lines = ["### Phase end — the board has drained",
             f"Finished since the last phase report ({len(finished)}):",
             *[f"- {t['id']} [{t['owner']}] {t['title']}" for t in tasklib.by_priority(finished)[:30]],
             *([f"… and {len(finished) - 30} more"] if len(finished) > 30 else []),
             f"Still proposed: {len(waiting)}"
             + (" — " + ", ".join(t["id"] for t in tasklib.by_priority(waiting)[:12]) if waiting else "")]
    return "\n".join(lines)


def pause_digest(tasks: list[dict], since: str) -> str:
    open_ = [t for t in tasklib.by_priority(tasks) if t["status"] in OPEN]
    lines = [f"### Pause — in force since {since}; nothing is in flight now",
             "Open tasks to record the state of:",
             *[f"- {t['id']} [{t['owner']}] {t['status']} · {t['title']}  ({tasklib.tasks_dir().name}/{t['file']})"
               for t in open_]]
    return "\n".join(lines if open_ else lines[:1] + ["No open tasks."])


def away_digest(info: dict) -> str:
    budget, spent, left = tasklib.budget_left()
    limits = tasklib.away_limits()
    return "\n".join([
        f"### Away — the owner is away since {info.get('since', '?')}"
        + (f" until {info['until']}" if info.get("until") else ""),
        f"Paid live calls: ${spent:.2f} of ${budget:.2f} spent (${max(left, 0):.2f} left).",
        "Hard limits in force: " + (tasklib.away_limit_text() if limits else "none (all lifted in config)") + ".",
        "Follow the away rules in your instructions: easy-to-undo decisions, logged.",
    ])


def backup() -> None:
    """Keep the state this tick is about to advance, for `rewind`."""
    saved = {}
    for path in (SNAPSHOT, PRESENTED, PHASE):
        try:
            saved[path.name] = path.read_text(encoding="utf-8")
        except OSError:
            saved[path.name] = None
    BACKUP.parent.mkdir(parents=True, exist_ok=True)
    BACKUP.write_text(json.dumps(saved), encoding="utf-8")


def rewind() -> bool:
    """Undo the last advance: a supervisor session that a usage limit cut short
    is re-run on the same digest once it resets."""
    try:
        saved = json.loads(BACKUP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    for path in (SNAPSHOT, PRESENTED, PHASE):
        text = saved.get(path.name)
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(text, encoding="utf-8")
    BACKUP.unlink(missing_ok=True)
    return True


def away_report(tasks: list[dict], info: dict) -> Path | None:
    """reports/away-progress.md: short enough to read on a phone. Rewritten
    only when something in it changed."""
    since = str(info.get("since", ""))
    day = since[:10]
    rows = lambda ts: [f"- {t['id']} {t['title']}" for t in tasklib.by_priority(ts)]  # noqa: E731
    agents = [t for t in tasks if not tasklib.is_human(t)]
    done = [t for t in agents if t["status"] == "done" and t["updated"] >= day]
    working = [t for t in agents if t["status"] == "in-progress"]
    blocked = [t for t in agents if t["status"] == "blocked"]
    review = [t for t in agents if t["status"] == "review"]
    budget, spent, _ = tasklib.budget_left()
    decisions = tasklib.WORKSPACE / "reports" / "decisions-while-away.md"
    n_dec = len(re.findall(r"^## ", decisions.read_text(encoding="utf-8"), re.M)) if decisions.is_file() else 0
    body = [f"Away since {since}" + (f" until {info['until']}" if info.get("until") else "")
            + f" · paid calls ${spent:.2f} of ${budget:.2f}"]
    if (lim := tasklib.usage_limit()):
        body.append(f"Paused by a usage limit until {lim['until_text']}; it resumes by itself.")
    body += ["", f"## Done since you left ({len(done)})", *(rows(done) or ["- nothing yet"])]
    if working or review:
        body += ["", "## Underway", *rows(working), *[f"{r} (awaiting acceptance)" for r in rows(review)]]
    if blocked:
        body += ["", "## Blocked"]
        body += [f"- {t['id']} {t['title']} — on {', '.join(t['depends_on']) or 'a question in its thread'}"
                 for t in tasklib.by_priority(blocked)]
    waiting = tasklib.human_waiting(tasks)
    body += ["", f"## Waiting on you ({len(waiting)})"]
    if not waiting:
        body.append("- nothing")
    for t in waiting:
        items = tasklib.checklist(t)
        open_ = [x for ticked, x in items if not ticked]
        body.append(f"- **{t['id']}** {t['title']}" + (f" — {len(open_)} of {len(items)} open" if items else "")
                    + f" ({tasklib.tasks_dir().name}/{t['file']})")
        body += [f"  - [ ] {x}" for x in open_[:8]]
        cmds = re.findall(r"```[a-z]*\n(.*?)```", t["body"], re.S)
        body += [f"  - run: `{c.strip()}`" for c in cmds[:3] if "\n" not in c.strip()]
    body += ["", f"## Decisions made for you ({n_dec})",
             "See decisions-while-away.md: what was chosen, and how to undo it." if n_dec else "- none"]
    text = "\n".join(body) + "\n"
    path = tasklib.WORKSPACE / "reports" / "away-progress.md"
    try:
        old = path.read_text(encoding="utf-8").split("\n", 2)[2]
    except (OSError, IndexError):
        old = None
    if old == text:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    tasklib._write_atomic(path, f"# Away progress — {time.strftime('%Y-%m-%d %H:%M')}\n\n{text}")
    return path


def plan(peek: bool = False, stale_after: int = tasklib.STALE_AFTER_MINUTES,
         advance: bool | None = None) -> dict:
    """`peek`: change nothing. Otherwise mechanical moves are made, and the
    snapshot advances unless `advance=False` — the loop re-plans mid-tick
    without advancing, so what the agents changed is still new next tick."""
    advance = (not peek) if advance is None else advance
    if not peek:
        tasklib.record_version()  # usage.py groups sessions by the version that ran them
        tasklib.reap_sessions()   # a detached session that ended on a usage limit records it
    if (lim := tasklib.usage_limit()):
        # Nothing runs until the reset, and nothing advances: what changed is
        # still new for the first tick after it.
        return {"notices": [], "first_run": False, "changes": [], "auto": [], "dispatch": [],
                "supervisor": [], "mode": "limited", "limit": lim, "digest": "", "away": tasklib.away(),
                "waiting_on_human": [], "waiting_on_owner": [], "quiet": True}
    tasks = tasklib.load_tasks()
    previous = load_snapshot()
    first_run = previous is None
    previous = previous or {}

    changes, new_lines = [], {}
    for t in tasks:
        was = previous.get(t["id"])
        lines = thread_lines(t["body"])
        if was is None:
            if not first_run:
                changes.append({"kind": "NEW", "id": t["id"], "owner": t["owner"], "to": t["status"],
                                "title": t["title"]})
            continue
        new_lines[t["id"]] = lines[was.get("thread", 0):]
        cur = fingerprint([t]).get(t["id"], {})
        if was["status"] != t["status"]:
            changes.append({"kind": "MOVED", "id": t["id"], "owner": t["owner"], "from": was["status"],
                            "to": t["status"], "title": t["title"]})
        elif was["hash"] != cur.get("hash"):
            changes.append({"kind": "EDITED", "id": t["id"], "owner": t["owner"], "to": t["status"],
                            "title": t["title"]})
    ids = {t["id"] for t in tasks}
    for tid, was in previous.items():
        if tid not in ids:
            changes.append({"kind": "REMOVED", "id": tid, "owner": was["owner"], "to": was["status"],
                            "title": was["title"]})

    # Mechanical moves: nothing here needs judgment.
    auto = []
    # The owner's tasks first: one fully ticked is done, and what waits on it
    # unblocks in the same tick.
    for t in tasks:
        items = tasklib.checklist(t) if tasklib.is_human(t) and t["status"] != "done" else []
        if items and all(ticked for ticked, _ in items):
            auto.append({"id": t["id"], "owner": t["owner"], "from": t["status"], "to": "done",
                         "why": f"the owner ticked all {len(items)} item(s)"})
            t["status"] = "done"  # for the unblocking below, in peek too
            if not peek:
                tasklib.set_status(t["id"], "done", f"loop: all {len(items)} item(s) ticked — done")
    by_id = {t["id"]: t for t in tasks}
    for t in tasks:
        if unblockable(t, by_id):
            auto.append({"id": t["id"], "owner": t["owner"], "from": "blocked", "to": "ready",
                         "why": f"its dependencies are done ({', '.join(t['depends_on'])})"})
            if not peek:
                tasklib.set_status(t["id"], "ready", f"loop: dependencies done ({', '.join(t['depends_on'])}) "
                                                     f"— back to ready")
    if auto and not peek:
        tasks = tasklib.load_tasks()

    dispatch = dispatch_list(tasks, stale_after)
    pause = tasklib.paused()
    mode, extra = "", ""
    if pause:
        # Finish in-flight work only: resume dead claims, start nothing new,
        # hold every review round. Once nothing is in flight, report once.
        dispatch = [d for d in dispatch if d["resume"]]
        reasons, focus = [], []
        if pause.get("reported"):
            mode = "paused"
        elif tasklib.in_flight():
            mode = "pausing"
        else:
            mode = "pause-report"
            reasons = ["pause: in-flight work has finished — record the state and write the pause report"]
            extra = pause_digest(tasks, pause.get("since", "?"))
    else:
        reasons, focus = judgment(tasks, changes, new_lines, dispatch)
        if (finished := phase_end(tasks)):
            mode = "phase-end"
            reasons.append(f"phase end: {len(finished)} task(s) finished and nothing is open — "
                           f"update PROJECT.md's status and write the phase report")
            extra = phase_digest(finished, tasks)
            if advance and not peek:
                PHASE.parent.mkdir(parents=True, exist_ok=True)
                PHASE.write_text(json.dumps({"done": sorted(load_phase() + [t["id"] for t in finished])}),
                                 encoding="utf-8")
    away = tasklib.away()
    if away and reasons:
        extra = "\n\n".join(x for x in (extra, away_digest(away)) if x)
    if away and not peek:
        away_report(tasks, away)
    if advance and not peek:
        backup()
        save_snapshot(tasks)
        if reasons:
            shown = load_presented()
            hashes = {tid: f["hash"] for tid, f in fingerprint(tasks).items()}
            shown.update({t["id"]: hashes[t["id"]] for t in focus if t["id"] in hashes})
            PRESENTED.write_text(json.dumps(shown, indent=2, sort_keys=True), encoding="utf-8")

    notices = []
    if tasklib.CFG["legacy"] or tasklib.legacy_contract():
        notices.append("MIGRATE  this project predates per-tree agents — run "
                       "`agents.py migrate --harness <yours>` before dispatching")
    else:
        import agents as agents_mod
        if (why := agents_mod.stale(tasklib.CFG)):
            notices.append(f"SYNC     tree agent files need regenerating ({why[0]}"
                           f"{f' +{len(why) - 1} more' if len(why) > 1 else ''}) — run `agents.py sync`")

    body = "\n\n".join(x for x in (digest(focus, new_lines) if focus else "", extra) if x)
    return {
        "notices": notices,
        "first_run": first_run,
        "changes": changes,
        "auto": auto,
        "dispatch": dispatch,
        "supervisor": reasons,
        "mode": mode,
        "digest": body if reasons else "",
        "jobs": jobs_for(focus, mode) if reasons else [],
        "waiting_on_human": [t["id"] for t in tasks if tasklib.needs_access(t)],
        "waiting_on_owner": [t["id"] for t in tasklib.human_waiting(tasks)],
        "away": away,
        "quiet": mode == "paused" or not (first_run or changes or auto or dispatch or reasons),
    }


# --- printing ---------------------------------------------------------------

def render(p: dict, harness: str | None = None) -> str:
    out = list(p.get("notices", []))
    mode = p.get("mode", "")
    if mode == "limited":
        lim = p["limit"]
        out.append(f"LIMITED  a usage limit is in force until {lim['until_text']} — end the tick; "
                   f"the first tick after it resumes the interrupted work")
        return "\n".join(out)
    if (away := p.get("away")):
        out.append(f"AWAY     the owner is away" + (f" until {away['until']}" if away.get("until") else "")
                   + " — reports/away-progress.md is kept current")
    if mode == "pausing":
        out.append("PAUSING  finishing in-flight work; nothing new is dispatched, no review round runs")
    elif mode == "paused":
        out.append("PAUSED   the pause report is written — end the loop; `loop start` lifts the pause")
    if p["first_run"]:
        out.append("first tick — now tracking the task files")
    if p["quiet"] and mode not in ("paused", "pausing"):
        out.append("QUIET    no changes, nothing to dispatch, nothing for the supervisor")
    for c in p["changes"]:
        move = f"{c['from']} -> {c['to']}" if c["kind"] == "MOVED" else c["to"]
        out.append(f"{c['kind']:8} {c['id']} [{c['owner']}] {move}: {c['title']}")
    for a in p["auto"]:
        out.append(f"AUTO     {a['id']} [{a['owner']}] {a['from']} -> {a['to']}: {a['why']}")
    if p["supervisor"]:
        name, model, effort = supervisor_agent(harness, p.get("jobs"))
        how = ", ".join(x for x in (f"model {model}" if model else "", f"effort {effort}" if effort else "") if x)
        if p.get("jobs"):
            how += f"{'; ' if how else ''}jobs: {', '.join(p['jobs'])}"
        out.append(f"SUPERVISOR needed — spawn `{name}`{f' ({how})' if how else ''}:" if harness
                   else "SUPERVISOR needed:")
        out += [f"  - {r}" for r in p["supervisor"]]
    else:
        out.append("SUPERVISOR not needed this tick")
    for d in p["dispatch"]:
        out.append(dispatch_line(d, harness))
    if p["waiting_on_human"]:
        out.append(f"WAITING  on a human for access: {', '.join(p['waiting_on_human'])}")
    if p.get("waiting_on_owner"):
        out.append(f"OWNER    the owner's open tasks: {', '.join(p['waiting_on_owner'])}")
    if p["digest"]:
        out.append("\nDIGEST — the tasks the supervisor needs, with only what it needs:\n")
        out.append(p["digest"])
        if harness:
            import build
            out.append("\n---\nINSTRUCTIONS FOR THE SUPERVISOR:\n")
            prompt = "pause" if mode == "pause-report" else "tick"
            out.append(build.body_for("prompts", prompt, harness, absolute=True).strip())
    return "\n".join(out)


def consume(dispatch: list[dict]) -> None:
    """A resume listed to an in-session dispatcher counts as sent: it is not
    owed again because a usage limit interrupted it."""
    for d in dispatch:
        if d["resume"]:
            tasklib.resumed(d["task"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--peek", action="store_true", help="change nothing, advance nothing")
    pl.add_argument("--harness", help="include the supervisor's instructions, rendered for this harness")
    pl.add_argument("--json", action="store_true")
    nx = sub.add_parser("next")
    nx.add_argument("--harness", help="also print the model each task resolves to on this harness")
    nx.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.cmd == "next":
        d = dispatch_list(tasklib.load_tasks())
        consume(d)
        if args.json:
            print(json.dumps([public(x, args.harness) for x in d]))
        else:
            print("\n".join(dispatch_line(x, args.harness) for x in d) or "nothing to dispatch")
        return 0
    p = plan(peek=args.peek)
    if not args.peek:
        consume(p["dispatch"])
    if args.json:
        p = {**p, "dispatch": [public(x, args.harness) for x in p["dispatch"]]}
    print(json.dumps(p, indent=2) if args.json else render(p, args.harness))
    return 0


if __name__ == "__main__":
    sys.exit(main())
