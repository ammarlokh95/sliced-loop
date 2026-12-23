#!/usr/bin/env python3
"""How many tokens the project spent, and how much of the work had to be redone.

    usage.py report [--by version|agent|task|model] [--since DATE] [--json]
    usage.py compare A B          two plugin versions side by side, with the change
    usage.py mark VERSION --at T  backfill the version timeline (e.g. before tracking)

Two sources, read without a model:

- **Tokens** come from Claude Code's session transcripts
  (`~/.claude/projects/<project>/`), the main session, every subagent session
  (in-session tree agents and the supervisor) and every headless session the
  loop started. Each model call records its input, cache and output tokens.
  Other harnesses keep no transcript this reads, so their tokens are not
  counted; the rework figures below still are.
- **Rework** comes from the task files: reviews sent back, tasks split, extra
  sessions on one task (resumes and rework), and the human's prompts to the main
  session per finished task.

Claude Code deletes old transcripts (`cleanupPeriodDays`, 30 by default), so
each run caches what it read in `<workspace>/.state/usage/sessions.json` and
keeps it after the transcript is gone. Run `report` now and then to keep it.

Sessions are grouped by the plugin version that was installed when they
started. Every tick records a version change in `.state/versions.jsonl`; for
the time before that, `mark` sets it by hand.

Comparing versions is fair only on similar work: compare per task, and treat
one project as a signal, not proof.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import config as cfg_module  # noqa: E402
import tasklib  # noqa: E402

CACHE = tasklib.state_dir() / "usage" / "sessions.json"
TOKEN_KEYS = ("input", "cache_write", "cache_read", "output")
SENT_BACK = re.compile(r"review\s*(->|→)\s*`?(ready|in-progress)|\bsen[dt](ing)?\s+(it\s+)?back\b"
                       r"|\bback to `?(ready|in-progress)", re.I)
RESUME = re.compile(r"\bresum(e|ed|ing)\b", re.I)
THREAD_LINE = re.compile(r"^-\s+\d{4}-\d{2}-\d{2}\s+([\w-]+):")


# --- where the transcripts are ----------------------------------------------

def transcript_dir(root: Path) -> Path:
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    return base / re.sub(r"[^A-Za-z0-9]", "-", str(root.resolve()))


def parse_time(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


# --- reading one transcript ---------------------------------------------------

def _text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return ""
    return " ".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def _who(agent_type: str, first_prompt: str) -> str:
    name = agent_type.removeprefix("sliced-loop:")
    if name in (*tasklib.OWNERS, "supervisor", "research"):
        return name
    if agent_type:
        return "other"
    # A headless session the loop started: the prompt says who it is.
    if (m := re.search(r"You are the `([a-z][a-z0-9-]*)` agent", first_prompt)):
        return m.group(1)
    if "supervision tick" in first_prompt or "INSTRUCTIONS FOR THE SUPERVISOR" in first_prompt:
        return "supervisor"
    if (task := _task(first_prompt)):
        prefix = task.split("-")[0]
        return next((n for n, a in tasklib.AGENTS.items() if a["prefix"] == prefix), "other")
    return "other"


def _task(text: str) -> str:
    prefixes = "|".join(re.escape(a["prefix"]) for a in tasklib.AGENTS.values())
    m = re.search(rf"\b(?:{prefixes})-\d+\b", text) if prefixes else None
    return m.group(0) if m else ""


def read_session(path: Path, kind: str, agent_type: str = "") -> dict | None:
    calls: dict[str, dict] = {}
    first_prompt, human, start, end, models = "", 0, None, None, {}
    prompt_hours: dict[str, int] = {}
    entry = ""
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if kind == "main" and r.get("isSidechain"):
                continue
            t = parse_time(r.get("timestamp"))
            if t:
                start = t if start is None or t < start else start
                end = t if end is None or t > end else end
            entry = entry or r.get("entrypoint") or ""
            msg = r.get("message") if isinstance(r.get("message"), dict) else {}
            if r.get("type") == "assistant" and isinstance(msg.get("usage"), dict):
                u = msg["usage"]
                calls[msg.get("id") or r.get("uuid", "")] = {
                    "input": u.get("input_tokens", 0) or 0,
                    "cache_write": u.get("cache_creation_input_tokens", 0) or 0,
                    "cache_read": u.get("cache_read_input_tokens", 0) or 0,
                    "output": u.get("output_tokens", 0) or 0,
                    "model": msg.get("model", ""),
                    "hour": t.strftime("%Y-%m-%dT%H") if t else "",
                }
            elif r.get("type") == "user" and not r.get("isMeta") and not r.get("isCompactSummary") \
                    and r.get("rowSource") != "harness":
                text = _text(msg).strip()
                if text and not first_prompt:
                    first_prompt = text
                if text and not text.startswith("<"):
                    human += 1
                    if t:
                        hour = t.strftime("%Y-%m-%dT%H")
                        prompt_hours[hour] = prompt_hours.get(hour, 0) + 1
    if not calls:
        return None
    if kind == "main" and entry and entry != "cli":
        kind = "headless"
    totals = {k: sum(c[k] for c in calls.values()) for k in TOKEN_KEYS}
    hours: dict[str, dict] = {}
    for c in calls.values():
        models[c["model"]] = models.get(c["model"], 0) + 1
        h = hours.setdefault(c["hour"], {k: 0 for k in (*TOKEN_KEYS, "calls", "human_prompts")})
        for k in TOKEN_KEYS:
            h[k] += c[k]
        h["calls"] += 1
    for hour, n in prompt_hours.items():
        hours.setdefault(hour, {k: 0 for k in (*TOKEN_KEYS, "calls", "human_prompts")})["human_prompts"] = n
    return {
        "kind": kind,
        "agent": "main" if kind == "main" else _who(agent_type, first_prompt),
        "task": "" if kind == "main" else _task(first_prompt),
        "start": start.isoformat() if start else "",
        "end": end.isoformat() if end else "",
        "calls": len(calls),
        "model": max(models, key=models.get) if models else "",
        "human_prompts": human if kind == "main" else 0,
        **totals,
        # The main session can run for days across plugin upgrades, so it is
        # also kept by the hour, and split by version per hour.
        **({"hours": hours} if kind == "main" else {}),
    }


def scan(root: Path) -> dict[str, dict]:
    """Every session, read from the transcripts where they still exist, else the cache."""
    try:
        cache = json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    folder = transcript_dir(root)
    found: list[tuple[Path, str, str]] = []
    if folder.is_dir():
        for top in folder.glob("*.jsonl"):
            found.append((top, "main", ""))
        for sub in folder.glob("*/subagents/*.jsonl"):
            meta = sub.with_suffix(".meta.json")
            try:
                agent_type = json.loads(meta.read_text(encoding="utf-8")).get("agentType", "")
            except (OSError, ValueError):
                agent_type = ""
            found.append((sub, "subagent", agent_type))
    for path, kind, agent_type in found:
        key = str(path.relative_to(folder))
        stat = path.stat()
        stamp = f"{stat.st_mtime_ns}:{stat.st_size}"
        if cache.get(key, {}).get("stamp") == stamp:
            continue
        rec = read_session(path, kind, agent_type)
        if rec:
            cache[key] = {**rec, "stamp": stamp}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True), encoding="utf-8")
    return cache


# --- versions -----------------------------------------------------------------

def timeline() -> list[tuple[datetime, str]]:
    out = []
    path = tasklib.versions_file()
    for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if (t := parse_time(r.get("at"))):
            out.append((t, str(r.get("version", "?"))))
    return sorted(out)


def version_at(t: str, line: list[tuple[datetime, str]]) -> str:
    when = parse_time(t)
    current = "untracked"
    for at, version in line:
        if when and at <= when:
            current = version
    return current


# --- rework, from the task files ----------------------------------------------

def rework(tasks: list[dict]) -> dict[str, dict]:
    out = {}
    import tick as tickmod
    for t in tasks:
        # Thread lines only, and not the loop's own: it moves blocked tasks
        # back to ready when their dependencies land, which is not rework.
        lines = [l for l in tickmod.thread_lines(t["body"])
                 if (m := THREAD_LINE.match(l.strip())) and m.group(1) != "loop"]
        out[t["id"]] = {
            "status": t["status"],
            "owner": t["owner"],
            "size": t["size"],
            "sent_back": sum(1 for l in lines if SENT_BACK.search(l)),
            "resumed": sum(1 for l in lines if RESUME.search(l)),
            "split": t["requested_by"] == t["owner"] and bool(t["depends_on"]),
            "quick": t["requested_by"] == "human" and t["size"] == "small",
        }
    return out


# --- the report ---------------------------------------------------------------

def tokens(s: dict) -> int:
    return sum(s[k] for k in TOKEN_KEYS)


def summarise(sessions: list[dict], work: dict[str, dict]) -> dict:
    """The figures for one group of sessions."""
    workers = [s for s in sessions if s["agent"] in tasklib.OWNERS]
    per_task: dict[str, list[dict]] = {}
    for s in workers:
        if s["task"]:
            per_task.setdefault(s["task"], []).append(s)
    done = [tid for tid in per_task if work.get(tid, {}).get("status") == "done"]
    reviewed = [tid for tid in per_task if tid in work and work[tid]["status"] in ("review", "done")]
    sup = [s for s in sessions if s["agent"] == "supervisor"]
    main = [s for s in sessions if s["agent"] == "main"]
    task_tokens = [sum(tokens(s) for s in per_task[t]) for t in done]
    total = sum(tokens(s) for s in sessions)
    return {
        "sessions": len(sessions),
        "tokens": total,
        "output": sum(s["output"] for s in sessions),
        "cache_read_share": round(sum(s["cache_read"] for s in sessions) / total, 3) if total else 0,
        "by_agent": {a: sum(tokens(s) for s in sessions if s["agent"] == a)
                     for a in sorted({s["agent"] for s in sessions})},
        "tasks_done": len(done),
        "tokens_per_done_task_median": int(statistics.median(task_tokens)) if task_tokens else 0,
        "tokens_per_done_task_mean": int(statistics.mean(task_tokens)) if task_tokens else 0,
        "supervisor_tokens_per_done_task": int(sum(tokens(s) for s in sup) / len(done)) if done else 0,
        "calls_per_worker_session": round(statistics.mean(s["calls"] for s in workers), 1) if workers else 0,
        "sessions_per_task": round(statistics.mean(len(v) for v in per_task.values()), 2) if per_task else 0,
        "sent_back_rate": round(sum(1 for t in reviewed if work[t]["sent_back"]) / len(reviewed), 3)
        if reviewed else 0,
        "split_tasks": sum(1 for t in per_task if work.get(t, {}).get("split")),
        "small_tasks": sum(1 for t in per_task if work.get(t, {}).get("size") == "small"),
        "human_prompts": sum(s["human_prompts"] for s in main),
        "human_prompts_per_done_task": round(sum(s["human_prompts"] for s in main) / len(done), 2)
        if done else 0,
    }


ROWS = [
    ("sessions", "sessions", "{:,}"),
    ("tokens", "tokens, all (input + cache + output)", "{:,}"),
    ("output", "output tokens", "{:,}"),
    ("cache_read_share", "share of tokens read from cache", "{:.0%}"),
    ("tasks_done", "tasks finished", "{:,}"),
    ("tokens_per_done_task_median", "worker tokens per finished task, median", "{:,}"),
    ("tokens_per_done_task_mean", "worker tokens per finished task, mean", "{:,}"),
    ("supervisor_tokens_per_done_task", "supervisor tokens per finished task", "{:,}"),
    ("calls_per_worker_session", "model calls per worker session", "{}"),
    ("sessions_per_task", "worker sessions per task (1 = no rework)", "{}"),
    ("sent_back_rate", "reviewed tasks sent back at least once", "{:.0%}"),
    ("split_tasks", "tasks split by their owner", "{:,}"),
    ("small_tasks", "size: small tasks", "{:,}"),
    ("human_prompts", "your prompts to the main session", "{:,}"),
    ("human_prompts_per_done_task", "your prompts per finished task", "{}"),
]
LOWER_IS_BETTER = {"tokens_per_done_task_median", "tokens_per_done_task_mean",
                   "supervisor_tokens_per_done_task", "calls_per_worker_session", "sessions_per_task",
                   "sent_back_rate", "human_prompts_per_done_task"}


def grouped(by: str, since: str | None) -> tuple[dict[str, list[dict]], dict[str, dict]]:
    root = tasklib.ROOT
    sessions = list(scan(root).values())
    if since:
        cut = parse_time(since if "T" in since else since + "T00:00:00+00:00")
        sessions = [s for s in sessions if (t := parse_time(s["start"])) and cut and t >= cut]
    line = timeline()
    split = []
    for s in sessions:
        if by != "version" or "hours" not in s:
            s["version"] = version_at(s["start"], line)
            split.append(s)
            continue
        parts: dict[str, dict] = {}
        for hour, h in sorted(s["hours"].items()):
            v = version_at(hour + ":00:00+00:00", line)
            part = parts.setdefault(v, {**s, **{k: 0 for k in (*TOKEN_KEYS, "calls", "human_prompts")},
                                        "version": v, "start": hour + ":00:00+00:00"})
            for k in (*TOKEN_KEYS, "calls", "human_prompts"):
                part[k] += h[k]
        split += parts.values()
    sessions = split
    key = {"version": lambda s: s["version"], "agent": lambda s: s["agent"],
           "task": lambda s: s["task"] or f"({s['agent']})",
           # The model a session mostly ran on: shows whether cheaper models on
           # small tasks cost more in send-backs and extra sessions.
           "model": lambda s: s["model"] or "?"}[by]
    groups: dict[str, list[dict]] = {}
    for s in sorted(sessions, key=lambda s: s["start"]):
        groups.setdefault(key(s), []).append(s)
    return groups, rework(tasklib.load_tasks())


def cmd_report(args: argparse.Namespace) -> int:
    groups, work = grouped(args.by, args.since)
    if not groups:
        print(f"no Claude Code transcripts found in {transcript_dir(tasklib.ROOT)}")
        return 1
    if args.by == "task":
        rows = []
        for tid, ss in groups.items():
            w = work.get(tid, {})
            rows.append((tid, len(ss), sum(tokens(s) for s in ss), sum(s["output"] for s in ss),
                         w.get("status", ""), w.get("sent_back", 0), w.get("size", ""),
                         ",".join(sorted({s["model"].removeprefix("claude-") for s in ss if s["model"]}))))
        if args.json:
            print(json.dumps(rows))
            return 0
        print(f"{'task':12} {'sessions':>8} {'tokens':>12} {'output':>9}  status       sent back  size     model")
        for r in sorted(rows, key=lambda r: -r[2]):
            print(f"{r[0]:12} {r[1]:>8} {r[2]:>12,} {r[3]:>9,}  {r[4]:12} {r[5]:>9}  {r[6]:8} {r[7]}")
        return 0
    data = {name: summarise(ss, work) for name, ss in groups.items()}
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    names = list(data)
    w = max(12, *(len(n) + 2 for n in names))
    print(f"{'':44}" + "".join(f"{n:>{w}}" for n in names))
    for key, label, fmt in ROWS:
        print(f"{label:44}" + "".join(f"{fmt.format(data[n][key]):>{w}}" for n in names))
    if args.by == "version":
        print("\ntokens by agent:")
        agents = sorted({a for d in data.values() for a in d["by_agent"]})
        for a in agents:
            print(f"  {a:42}" + "".join(f"{data[n]['by_agent'].get(a, 0):>{w},}" for n in names))
    print(f"\ntranscripts: {transcript_dir(tasklib.ROOT)} (Claude Code only); "
          f"cache: {CACHE.relative_to(tasklib.ROOT)}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    groups, work = grouped("version", args.since)
    missing = [v for v in (args.a, args.b) if v not in groups]
    if missing:
        print(f"no sessions under version {', '.join(missing)} — have: {', '.join(groups) or 'none'}. "
              f"Backfill with `usage.py mark <version> --at <time>`.", file=sys.stderr)
        return 1
    a, b = summarise(groups[args.a], work), summarise(groups[args.b], work)
    print(f"{'':44}{args.a:>14}{args.b:>14}{'change':>10}")
    for key, label, fmt in ROWS:
        x, y = a[key], b[key]
        change = f"{(y - x) / x:+.0%}" if isinstance(x, (int, float)) and x else ""
        better = ""
        if change and key in LOWER_IS_BETTER and y != x:
            better = "  better" if y < x else "  worse"
        print(f"{label:44}{fmt.format(x):>14}{fmt.format(y):>14}{change:>10}{better}")
    if min(a["tasks_done"], b["tasks_done"]) < 10:
        print("\nfewer than 10 finished tasks on one side — too few to read much into")
    return 0


def cmd_mark(args: argparse.Namespace) -> int:
    at = parse_time(args.at if "T" in args.at else args.at + "T00:00:00+00:00")
    if not at:
        print(f"not a time: {args.at!r} (try 2026-12-01 or 2026-12-01T09:30)", file=sys.stderr)
        return 2
    tasklib.record_version(args.version, at.isoformat(), force=True)
    print(f"sessions from {at.isoformat()} count as {args.version} (until the next change)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("report", help="tokens and rework, grouped")
    rp.add_argument("--by", choices=["version", "agent", "task", "model"], default="version")
    rp.add_argument("--since", help="only sessions from this date or time")
    rp.add_argument("--json", action="store_true")
    rp.set_defaults(fn=cmd_report)
    cp = sub.add_parser("compare", help="two plugin versions side by side")
    cp.add_argument("a")
    cp.add_argument("b")
    cp.add_argument("--since")
    cp.set_defaults(fn=cmd_compare)
    mk = sub.add_parser("mark", help="say which version was installed from a given time")
    mk.add_argument("version")
    mk.add_argument("--at", required=True)
    mk.set_defaults(fn=cmd_mark)
    args = parser.parse_args()
    cfg_module.require()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
