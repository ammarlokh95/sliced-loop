"""Reading and editing this project's task files.

Shared by the board server and the task CLI. Standard library only.

Layout, relative to the workspace named in `.sliced-loop.json`:

    <workspace>/tasks/<ID>-<slug>.md
              /capabilities/
              /memory/{<agent>,decisions}.md
              /research/
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as cfg_module  # noqa: E402

STATUSES = ["proposed", "ready", "in-progress", "blocked", "review", "done"]
# The agents that own source trees come from .sliced-loop.json: see AGENTS.

COMPACT_AT = 100  # lines; past this the owning agent condenses the file
WARN_AT = 80      # lines; early warning so compaction is never a surprise
# Characters too: a file of long lines passes the line check while costing every
# session that reads it the same as a far longer one.
COMPACT_CHARS = 12_000
WARN_CHARS = 10_000

# An agent session runs minutes, not hours. Past this with nothing touched at
# all, an `in-progress` claim belongs to a session that died — rate limit,
# crash, closed terminal — and the task needs re-dispatching, not protecting.
STALE_AFTER_MINUTES = 45
# Consecutive quiet ticks after which the supervision loop ends itself. Override
# with `idle_ticks` in .sliced-loop.json, or per loop on its command line.
IDLE_TICKS = 5
SKIP_DIRS = {"node_modules", "dist", "build", "coverage", ".git",
             ".next", ".vite", ".turbo", "__pycache__", "target", "vendor"}

FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)
INLINE_COMMENT = re.compile(r"\s+#.*$")
PRIORITY_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}

CFG = cfg_module.load()
ROOT = CFG["root"]
WORKSPACE = CFG["workspace_path"]
AGENTS = CFG["agents"]
# Every agent that owns a source tree, and so can own tasks.
OWNERS = tuple(AGENTS)
TREES = {name: a["path_abs"] for name, a in AGENTS.items()}


def contract_dir(name: str) -> Path:
    """Where a `service` agent publishes its contract. Every agent reads all of
    them; only the owner writes its own."""
    return WORKSPACE / "capabilities" / name


def memory_file(name: str) -> Path:
    return WORKSPACE / "memory" / f"{name}.md"


def services() -> list[str]:
    return [n for n, a in AGENTS.items() if a["role"] == "service"]


def legacy_contract() -> bool:
    """A workspace from before per-service contracts: files directly in
    capabilities/ instead of capabilities/<service>/."""
    folder = WORKSPACE / "capabilities"
    return folder.is_dir() and any(p.is_file() for p in folder.iterdir())


def tasks_dir() -> Path:
    return WORKSPACE / "tasks"


def state_dir() -> Path:
    """Local runtime state: the tick snapshot, anything the board caches.

    Everything here is regenerable and machine-local, so it is gitignored. Any
    future runtime artifact belongs here too — nothing the tooling produces at
    run time should ever land somewhere a commit would pick it up.
    """
    return WORKSPACE / ".state"


# --- parsing ----------------------------------------------------------------

def parse_frontmatter(text: str) -> tuple[dict, str]:
    m = FRONTMATTER.match(text)
    if not m:
        return {}, text

    fields: dict[str, object] = {}
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        key, _, raw = line.partition(":")
        value = INLINE_COMMENT.sub("", raw).strip().strip("'\"")
        key = key.strip()
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            fields[key] = [v.strip().strip("'\"") for v in inner.split(",") if v.strip()]
        else:
            fields[key] = value
    return fields, m.group(2)


def load_tasks() -> list[dict]:
    out = []
    folder = tasks_dir()
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.md")):
        if path.name == "TEMPLATE.md":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        fields, body = parse_frontmatter(text)
        status = str(fields.get("status", "proposed"))
        out.append({
            "id": str(fields.get("id") or path.stem),
            "file": path.name,
            "title": str(fields.get("title", path.stem)),
            "owner": str(fields.get("owner", "")),
            "status": status if status in STATUSES else "proposed",
            "priority": str(fields.get("priority", "")),
            "created": str(fields.get("created", "")),
            "updated": str(fields.get("updated", "")),
            "requested_by": str(fields.get("requested_by", "")),
            "depends_on": fields.get("depends_on") or [],
            "size": str(fields.get("size", "")),
            "model": str(fields.get("model", "")),
            "body": body.strip(),
            "malformed": not fields,
        })
    return out


def by_priority(tasks: list[dict]) -> list[dict]:
    return sorted(tasks, key=lambda t: (PRIORITY_RANK.get(t["priority"], 9), t["id"]))


def find_task_file(task_id: str) -> Path | None:
    """Resolve by reading frontmatter — never by joining user input into a path."""
    folder = tasks_dir()
    if not folder.is_dir():
        return None
    for path in folder.glob("*.md"):
        if path.name == "TEMPLATE.md":
            continue
        try:
            fields, _ = parse_frontmatter(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if str(fields.get("id", "")).strip() == task_id:
            return path
    return None


# --- editing ----------------------------------------------------------------

def _set_field(frontmatter: str, key: str, value: str) -> str:
    pattern = re.compile(rf"^{re.escape(key)}:[^\n]*$", re.M)
    if pattern.search(frontmatter):
        return pattern.sub(f"{key}: {value}", frontmatter, count=1)
    return f"{frontmatter}\n{key}: {value}"


def _append_thread(body: str, line: str) -> str:
    heading = re.search(r"^## Thread[^\n]*$", body, re.M)
    if not heading:
        return f"{body.rstrip()}\n\n## Thread\n\n{line}\n"
    following = re.compile(r"^## ", re.M).search(body, heading.end())
    cut = following.start() if following else len(body)
    section = body[heading.end():cut].rstrip()
    return f"{body[:heading.end()]}{section}\n{line}\n\n{body[cut:].lstrip()}".rstrip() + "\n"


def _write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def set_status(task_id: str, new_status: str, note: str) -> dict:
    """Move a task and record why in its thread — for the loop's own moves."""
    return move_task(task_id, new_status, note=note)


def move_task(task_id: str, new_status: str, note: str | None = None) -> dict:
    if new_status not in STATUSES:
        return {"ok": False, "error": f"unknown status {new_status!r}"}

    path = find_task_file(task_id)
    if path is None:
        return {"ok": False, "error": f"no task with id {task_id!r}"}

    text = path.read_text(encoding="utf-8")
    m = FRONTMATTER.match(text)
    if not m:
        return {"ok": False, "error": f"{path.name} has no frontmatter"}

    frontmatter, body = m.group(1), m.group(2)
    fields, _ = parse_frontmatter(text)
    old_status = str(fields.get("status", "?"))
    if old_status == new_status:
        return {"ok": True, "unchanged": True}

    today = date.today().isoformat()
    frontmatter = _set_field(frontmatter, "status", new_status)
    frontmatter = _set_field(frontmatter, "updated", today)
    line = f"- {today} {note}" if note else f"- {today} board: {old_status} → {new_status} (manual override)"
    body = _append_thread(body, line)

    _write_atomic(path, f"---\n{frontmatter}\n---\n\n{body.lstrip()}")
    return {"ok": True, "id": task_id, "from": old_status, "to": new_status}


# --- access requests --------------------------------------------------------

NEEDS_ACCESS = re.compile(r"needs-access:\s*(.+)$", re.I)
ACCESS_GRANTED = re.compile(r"access (granted|given|connected)", re.I)


def needs_access(task: dict) -> str:
    """What a blocked task is waiting for a human to grant, or ''.

    An agent that cannot open a design it needs blocks with a `needs-access:`
    thread line rather than guessing. Only a human can resolve that, so it is
    reported apart from ordinary blocks. A later thread line saying access was
    granted clears it, and the supervisor moves the task back to `ready`.
    """
    if task.get("status") != "blocked":
        return ""
    heading = re.search(r"^## Thread[^\n]*$", task.get("body", ""), re.M)
    if not heading:
        return ""
    need = ""
    for line in task["body"][heading.end():].splitlines():
        if line.startswith("## "):
            break
        if (m := NEEDS_ACCESS.search(line)):
            need = m.group(1).strip()
        elif need and ACCESS_GRANTED.search(line):
            need = ""
    return need[:160]


# --- claim liveness ---------------------------------------------------------

def _newest_mtime(root: Path) -> float:
    newest = 0.0
    if not root.is_dir():
        return newest
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            try:
                newest = max(newest, (Path(dirpath) / name).stat().st_mtime)
            except OSError:
                continue
    return newest


def claim_liveness(task: dict, stale_after: int = STALE_AFTER_MINUTES) -> dict:
    """Is this `in-progress` claim held by a session that is still alive?

    A working agent writes to its own source tree continuously; a dead one
    leaves the claim behind and nothing else moves. The freshest write across
    the task file and the agent's tree is the signal — no heartbeat to keep.
    """
    now = time.time()
    touched = 0.0
    try:
        touched = (tasks_dir() / task["file"]).stat().st_mtime
    except OSError:
        pass

    tree = TREES.get(task.get("owner", ""))
    if tree is not None:
        touched = max(touched, _newest_mtime(tree))

    idle = (now - touched) / 60 if touched else float("inf")
    return {
        "idle_minutes": int(idle) if idle != float("inf") else -1,
        "stale": idle > stale_after,
    }


# --- research ---------------------------------------------------------------

def research_files(query: str = "") -> list[dict]:
    out = []
    folder = WORKSPACE / "research"
    if not folder.is_dir():
        return out
    needle = query.strip().lower()
    for path in sorted(folder.glob("*.md")):
        if path.name == "README.md":
            continue
        try:
            fields, _ = parse_frontmatter(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        record = {
            "path": str(path.relative_to(ROOT)),
            "slug": str(fields.get("slug") or path.stem),
            "title": str(fields.get("title", path.stem)),
            "question": str(fields.get("question", "")),
            "confidence": str(fields.get("confidence", "")),
        }
        haystack = f"{record['slug']} {record['title']} {path.stem}".lower()
        if not needle or needle in haystack or all(w in haystack for w in needle.split()):
            out.append(record)
    return out


# --- memory -----------------------------------------------------------------

def memory_sizes() -> list[tuple[str, int, int]]:
    """(file name, lines, characters) for each memory file."""
    out = []
    memory = WORKSPACE / "memory"
    if memory.is_dir():
        for path in sorted(memory.glob("*.md")):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            out.append((path.name, len(text.splitlines()), len(text)))
    return out


def memory_level(lines: int, chars: int) -> str:
    """"compact", "warn" or "" for a memory file of this size."""
    if lines >= COMPACT_AT or chars >= COMPACT_CHARS:
        return "compact"
    if lines >= WARN_AT or chars >= WARN_CHARS:
        return "warn"
    return ""


# --- sessions and the idle counter ------------------------------------------

def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie child of ours still answers kill(0); reap it if so.
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)
        return done == 0
    except ChildProcessError:
        return True


def running_sessions() -> list[dict]:
    """Headless specialist sessions started by dispatch.py that are still alive."""
    out = []
    folder = state_dir() / "running"
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if alive(int(info.get("pid", 0))):
            out.append({**info, "agent": path.stem})
    return out


def idle_limit(override: int | None = None) -> int:
    if override is not None:
        return max(0, override)
    try:
        return max(0, int(cfg_module.setting("idle_ticks", IDLE_TICKS, ROOT)))
    except (TypeError, ValueError):
        return IDLE_TICKS


def record_tick(quiet: bool, limit: int) -> dict:
    """Count consecutive idle ticks; say when the loop should end itself.

    A tick is idle only when it had nothing to do *and* nobody is working. With
    no task-file changes but a specialist mid-task — a live claim or a running
    headless session — the project is not idle, it is busy, and the count
    resets. Otherwise a long task would end the loop under it.

    `limit` 0 means never stop. On stop the count resets, so a restarted loop
    starts fresh.
    """
    busy = [t["id"] for t in load_tasks()
            if t["status"] == "in-progress" and not claim_liveness(t)["stale"]]
    busy += [f"{s['agent']} session" for s in running_sessions()]

    path = state_dir() / "idle.json"
    try:
        count = int(json.loads(path.read_text(encoding="utf-8")).get("count", 0))
    except (OSError, ValueError):
        count = 0

    if not quiet:
        count, why = 0, "active"
    elif busy:
        count, why = 0, "busy: " + ", ".join(busy)
    else:
        count, why = count + 1, "idle"

    stop = limit > 0 and count >= limit
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"count": 0 if stop else count}), encoding="utf-8")
    return {"count": count, "limit": limit, "stop": stop, "why": why}


# --- tool state ------------------------------------------------------------

# Folders that tools fill with their own state. An untracked file in one is
# never the agent's work, so it is skipped rather than committed.
TOOL_STATE = {".temp", ".tmp", ".cache", ".next", ".nuxt", ".svelte-kit", ".turbo", ".parcel-cache",
              ".expo", ".gradle", ".pytest_cache", ".mypy_cache", ".ruff_cache", "__pycache__",
              "node_modules", ".venv", "venv", ".nyc_output", ".vercel", ".netlify"}
TOOL_STATE_PATHS = ("supabase/.branches",)  # state folders whose name alone is too common


def tool_state_dir(path: str) -> str:
    """The tool-state folder holding `path`, relative to its repository, or ''."""
    parts = path.split("/")[:-1]
    for i, part in enumerate(parts):
        if part in TOOL_STATE:
            return "/".join(parts[:i + 1])
    for marker in TOOL_STATE_PATHS:
        at = f"/{path}".find(f"/{marker}/")
        if at >= 0:
            return path[:at + len(marker)]
    return ""


# --- pausing ----------------------------------------------------------------
#
# "Finish what is in flight, then stop." While paused, the tick dispatches no
# new task and calls no review round; a dead claim may still be resumed, since
# that is in-flight work. Once nothing is in flight, the supervisor writes the
# pause report once, and the loop ends.

def pause_file() -> Path:
    return state_dir() / "pause.json"


def paused() -> dict | None:
    """The pause in force, or None: {"since": …, "reported": bool}."""
    try:
        return json.loads(pause_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def set_pause(state: str) -> dict | None:
    """`on` starts a pause, `reported` records the pause report, `off` lifts it."""
    if state == "off":
        was = paused()
        pause_file().unlink(missing_ok=True)
        return was
    info = paused() or {"since": time.strftime("%Y-%m-%d %H:%M"), "reported": False}
    if state == "reported":
        info["reported"] = True
    pause_file().parent.mkdir(parents=True, exist_ok=True)
    pause_file().write_text(json.dumps(info), encoding="utf-8")
    return info


def in_flight() -> list[str]:
    """What is still being worked: live claims, dead claims to resume, running sessions."""
    out = [t["id"] for t in load_tasks() if t["status"] == "in-progress"]
    out += [f"{s['agent']} session" for s in running_sessions()]
    return out


# --- the plugin version in use ------------------------------------------------
#
# usage.py groups sessions by the plugin version installed when they ran. Each
# tick notes the version when it differs from the last one noted.

def versions_file() -> Path:
    return state_dir() / "versions.jsonl"


def plugin_version() -> str:
    try:
        plugin = Path(__file__).resolve().parent.parent / ".claude-plugin" / "plugin.json"
        return str(json.loads(plugin.read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError):
        return ""


def record_version(version: str | None = None, at: str | None = None, force: bool = False) -> None:
    version = version or plugin_version()
    if not version:
        return
    path = versions_file()
    if not force and path.is_file():
        lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
        try:
            if lines and json.loads(lines[-1]).get("version") == version:
                return
        except ValueError:
            pass
    from datetime import datetime, timezone
    stamp = at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": stamp, "version": version}) + "\n")


def model_for_task(task: dict, harness: str) -> str:
    """The model `task` runs on in `harness` ('' = the harness default)."""
    agent = AGENTS.get(task.get("owner", ""))
    return cfg_module.model_for_task(agent, harness, task) if agent else ""


# --- the owner's own tasks ----------------------------------------------------
#
# `owner: human` (IDs HU-###) holds what only the owner can answer or provide:
# questions, keys, a paid run to approve. Never dispatched. A task that needs
# the answer lists it in `depends_on` and stays blocked until it is done. The
# owner ticks its checkboxes; once every one is ticked, the tick marks it done.

HUMAN = cfg_module.HUMAN
CHECKBOX = re.compile(r"^\s*[-*] \[([ xX])\]\s*(.*)$")


def is_human(task: dict) -> bool:
    return task.get("owner") == HUMAN


def checklist(task: dict) -> list[tuple[bool, str]]:
    """(ticked, text) for each checkbox outside the thread."""
    out = []
    in_thread = False
    for line in task.get("body", "").splitlines():
        if line.startswith("## "):
            in_thread = line.startswith("## Thread")
            continue
        if not in_thread and (m := CHECKBOX.match(line)):
            out.append((m.group(1) != " ", m.group(2).strip()))
    return out


def human_waiting(tasks: list[dict]) -> list[dict]:
    """The owner's open tasks, highest priority first."""
    return by_priority([t for t in tasks if is_human(t) and t["status"] != "done"])


# --- away mode ----------------------------------------------------------------
#
# The owner is away and can't be asked. Decisions take the easy-to-undo option
# and are logged; paid calls stay within a budget; sign-ups, terms, directory
# submissions, deploys and changes to hosted services wait (AWAY_LIMITS), unless
# the config's "away.allow" lifts one.

def away_file() -> Path:
    return state_dir() / "away.json"


def away() -> dict | None:
    """The away period in force, or None: {"since", "until"} (until may be '').
    An `until` in the past has ended it."""
    try:
        info = json.loads(away_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    until = str(info.get("until") or "")
    if until and until < date.today().isoformat():
        return None
    return info


def set_away(on: bool, until: str = "") -> dict | None:
    if not on:
        was = away()
        away_file().unlink(missing_ok=True)
        return was
    info = {"since": time.strftime("%Y-%m-%d %H:%M"), "until": until}
    away_file().parent.mkdir(parents=True, exist_ok=True)
    away_file().write_text(json.dumps(info), encoding="utf-8")
    return info


def away_limits() -> list[str]:
    """The hard limits in force while away: AWAY_LIMITS less what config allows."""
    allow = set(CFG["away"]["allow"])
    return [l for l in cfg_module.AWAY_LIMITS if l not in allow]


def away_limit_text() -> str:
    """The limits in force, in words."""
    return ", ".join(cfg_module.LIMIT_LABELS[l] for l in away_limits())


def spend_file() -> Path:
    return state_dir() / "spend.jsonl"


def spends(since: str = "") -> list[dict]:
    """Logged paid calls, oldest first; `since` is a "YYYY-MM-DD HH:MM" stamp."""
    out = []
    try:
        lines = spend_file().read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not since or str(row.get("at", "")) >= since:
            out.append(row)
    return out


def log_spend(usd: float, what: str, agent: str = "", task: str = "") -> dict:
    row = {"at": time.strftime("%Y-%m-%d %H:%M"), "usd": round(float(usd), 4), "what": what,
           "agent": agent, "task": task}
    spend_file().parent.mkdir(parents=True, exist_ok=True)
    with open(spend_file(), "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    return row


def budget_left() -> tuple[float, float, float]:
    """(budget, spent since the away period began, left). Outside away mode the
    budget is not in force, and left is inf."""
    info = away()
    budget = CFG["away"]["paid_budget_usd"]
    if not info:
        return budget, 0.0, float("inf")
    spent = sum(float(r.get("usd") or 0) for r in spends(info.get("since", "")))
    return budget, spent, budget - spent


# --- usage limits ---------------------------------------------------------------
#
# A harness that hits its usage limit ("You've hit your 5-hour limit · resets
# 9:30pm") ends the session mid-task. The loop records when the limit resets,
# skips ticks until then, and resumes each interrupted task at once — without
# waiting the STALE_AFTER_MINUTES a silent claim needs.

LIMIT_TEXT = re.compile(
    r"(hit your [\w -]{0,30}limit|usage limit (reached|exceeded)|limit reached\s*[|∙·]"
    r"|rate_limit_error|\b429\b.{0,60}(rate|limit)|out of (extra )?usage)", re.I)
RESET_EPOCH = re.compile(r"limit reached\|(\d{10})")
RESET_AT = re.compile(
    r"resets?\s+(?:at\s+)?(?:(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2}),?\s+(?:at\s+)?)?"
    r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>[ap]\.?m\.?)?(?:\s*\((?P<tz>[A-Za-z_/+-]+)\))?", re.I)
RETRY_IN = re.compile(r"(?:try again|retry) (?:in|after) (\d+)\s*(s|sec|seconds?|m|min|minutes?|h|hours?)\b", re.I)
LIMIT_FALLBACK_MINUTES = 60  # when the message gives no reset time
MONTHS = {m: i for i, m in enumerate(("jan feb mar apr may jun jul aug sep oct nov dec").split(), 1)}


def limit_in_text(text: str, now: float | None = None) -> tuple[bool, float | None, str]:
    """(was a usage limit hit, when it resets as epoch seconds or None, the line)."""
    for line in reversed(text.splitlines()[-40:]):
        if LIMIT_TEXT.search(line):
            return True, parse_reset(line, now), line.strip()[:200]
    return False, None, ""


def parse_reset(text: str, now: float | None = None) -> float | None:
    from datetime import datetime, timedelta
    now = time.time() if now is None else now
    if (m := RESET_EPOCH.search(text)):
        return float(m.group(1))
    if (m := RETRY_IN.search(text)):
        unit = m.group(2)[0].lower()
        return now + int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[unit]
    m = RESET_AT.search(text)
    if not m or (not m.group("ap") and not m.group("m")):
        return None  # "resets 9" alone is too thin to trust
    tz = None
    if m.group("tz"):
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(m.group("tz"))
        except Exception:  # unknown zone: read it as local time
            tz = None
    hour, minute = int(m.group("h")), int(m.group("m") or 0)
    ap = (m.group("ap") or "").lower().replace(".", "")
    if ap == "pm" and hour < 12:
        hour += 12
    elif ap == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    base = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now)
    try:
        when = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if m.group("mon") and m.group("mon").lower() in MONTHS:
            when = when.replace(month=MONTHS[m.group("mon").lower()], day=int(m.group("day")))
            if when.timestamp() < now - 86400:
                when = when.replace(year=when.year + 1)
        elif when.timestamp() <= now:
            when += timedelta(days=1)
    except ValueError:
        return None
    return when.timestamp()


def limit_file() -> Path:
    return state_dir() / "limit.json"


def _read_limit() -> dict:
    try:
        return json.loads(limit_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def usage_limit(now: float | None = None) -> dict | None:
    """The usage limit in force, or None: {"until", "until_text", "line", "at"}."""
    info = _read_limit()
    now = time.time() if now is None else now
    return info if info.get("until") and float(info["until"]) > now else None


def set_limit(until: float | None, line: str = "", tasks: list[str] | None = None) -> dict:
    """Record a usage limit; `tasks` are claims whose sessions it ended."""
    info = _read_limit()
    until = until or time.time() + LIMIT_FALLBACK_MINUTES * 60
    # Several sessions hit the same limit: keep the latest reset.
    info["until"] = max(float(info.get("until") or 0), until)
    info["until_text"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(info["until"]))
    info["line"] = line or info.get("line", "")
    info["at"] = time.strftime("%Y-%m-%d %H:%M")
    info["interrupted"] = sorted(set(info.get("interrupted", [])) | set(tasks or []))
    limit_file().parent.mkdir(parents=True, exist_ok=True)
    limit_file().write_text(json.dumps(info, indent=2), encoding="utf-8")
    return info


def clear_limit() -> None:
    """Lift the wait now. Interrupted claims stay owed their resume."""
    info = _read_limit()
    if info:
        info["until"] = 0
        limit_file().write_text(json.dumps(info, indent=2), encoding="utf-8")


def interrupted() -> list[str]:
    """Tasks whose sessions a usage limit ended, still to resume."""
    return list(_read_limit().get("interrupted", []))


def resumed(task_id: str) -> None:
    """A resume of `task_id` went out: it is no longer waiting on one."""
    info = _read_limit()
    if task_id in info.get("interrupted", []):
        info["interrupted"].remove(task_id)
        limit_file().write_text(json.dumps(info, indent=2), encoding="utf-8")


def reap_sessions() -> list[str]:
    """Clear the locks of detached sessions that have ended, noting any that a
    usage limit ended. Returns the tasks those were on."""
    cut = []
    folder = state_dir() / "running"
    for lock in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            info = json.loads(lock.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if alive(int(info.get("pid", 0))):
            continue
        try:
            text = Path(info.get("log", "")).read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        hit, until, line = limit_in_text(text)
        if hit:
            task = str(info.get("task", ""))
            owned = lock.stem in OWNERS and task
            set_limit(until, line, [task] if owned else [])
            if owned:
                cut.append(task)
        lock.unlink(missing_ok=True)
    return cut
