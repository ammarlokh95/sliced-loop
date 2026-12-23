"""Where this project keeps its source trees, who owns each, and its workspace.

A plugin cannot assume a layout. `.sliced-loop.json` at the project root names
every source tree and the agent that owns it; everything else — the scope hook,
the task CLI, the board, the agents' briefs — reads them from here rather than
hardcoding directories.

    {
      "workspace": ".claude/sliced-loop",
      "agents": {
        "frontend": {"path": "apps/web",     "role": "ui",      "prefix": "FE"},
        "backend":  {"path": "services/api", "role": "service", "prefix": "BE"},
        "mobile":   {"path": "apps/mobile",  "role": "ui",      "prefix": "MO",
                     "focus": "React Native app for iOS and Android",
                     "model": "sonnet",
                     "model_by_size": {"small": "haiku", "large": "opus"}}
      }
    }

Each entry is one agent, confined to its `path`. `role` is what it owes the
others: a `service` publishes a contract in `capabilities/<name>/`; a `ui`
consumes contracts and publishes none. `prefix` starts its task IDs. `focus`
says what kind of code the tree holds. `model` picks the LLM that runs it — a
string, or one per harness: {"claude": "sonnet", "opencode": "anthropic/…"}.
`model_by_size` picks a model by the task's `size:` (small, medium, large),
each value in the same two forms. A task's own `model:` line outranks both:
task `model:` → `model_by_size[size]` → `model` (see `model_for_task`).

The plugin's own agents take a model and effort the same way, at the top level:

    "supervisor": {"model": "opus", "effort": "high",
                   "model_by_job": {"review": "sonnet", "phase-end": "sonnet"}},
    "research":   {"model": "sonnet"}

`agents.py sync` writes them into project-level agent files (see
`plugin_agents`). Without a block, the plugin's defaults stand.
`model_by_job` (supervisor only) runs some of its jobs on another model; see
`supervisor_model`.

`"away": {"paid_budget_usd": 1, "allow": ["deploys"]}` tunes away mode: the
budget for paid live calls while the owner is away, and which of the hard
limits (AWAY_LIMITS) the owner lifts.

Tasks owned by `human` (IDs `HU-###`) are the owner's: questions and inputs,
never dispatched. No tree agent can take that name or prefix.

The original two-key form is still read, as a frontend `ui` and a backend
`service`:

    {"frontend": "web", "backend": "api", "workspace": ".claude/sliced-loop"}

The workspace defaults inside `.claude/` so it stays out of the project's root
listing, while remaining in the repository: the backlog, the memory files and
the published contracts describe the code, so they belong in version control.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

CONFIG_NAME = ".sliced-loop.json"

DEFAULTS = {
    "frontend": "frontend",
    "backend": "backend",
    "workspace": ".claude/sliced-loop",
}

ROLES = ("ui", "service")
SIZES = ("small", "medium", "large")
# Agents the plugin itself defines; a source tree cannot take these names.
RESERVED = ("supervisor", "research", "human")
PLUGIN_AGENTS = ("supervisor", "research")
# The owner's own tasks: questions and inputs, never dispatched.
HUMAN = "human"
HUMAN_PREFIX = "HU"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Why a tick calls the supervisor. `model_by_job` can run each on its own model;
# planning, and anything not named, runs on the supervisor's `model`.
JOBS = ("review", "triage", "question", "answered", "phase-end", "pause")
# What no agent does while the owner is away, unless "away.allow" lifts it.
AWAY_LIMITS = ("signups", "terms", "submissions", "deploys", "hosted")
LIMIT_LABELS = {"signups": "sign-ups", "terms": "accepting terms", "submissions": "directory submissions",
                "deploys": "deploys", "hosted": "changes to hosted services"}
# What the two original agents default to when a config does not say.
DEFAULT_AGENTS = {
    "frontend": {"role": "ui", "prefix": "FE"},
    "backend": {"role": "service", "prefix": "BE"},
}
NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
PREFIX = re.compile(r"^[A-Z]{2,4}$")


def project_root(start: Path | None = None) -> Path:
    """The project being worked on — not the plugin, which lives elsewhere."""
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and Path(env).is_dir():
        return Path(env).resolve()

    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / CONFIG_NAME).is_file():
            return candidate
    return here


def _clean(path: str) -> str:
    return path.strip().strip("/")


def default_prefix(name: str, taken: set[str]) -> str:
    """FE/BE for the originals; otherwise the name's first letters, made unique."""
    if name in DEFAULT_AGENTS and DEFAULT_AGENTS[name]["prefix"] not in taken:
        return DEFAULT_AGENTS[name]["prefix"]
    letters = re.sub(r"[^a-z]", "", name).upper() or "X"
    for n in (2, 3, 4):
        if len(letters) >= n and letters[:n] not in taken:
            return letters[:n]
    for extra in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        if (cand := (letters[:1] + extra)) not in taken:
            return cand
    raise SystemExit(f"cannot find a free task prefix for {name!r} — set one with \"prefix\"")


def parse_agents(declared: dict) -> dict[str, dict]:
    """The agents map from a raw config, in either form, validated."""
    raw = declared.get("agents")
    if raw is None:
        # The original two-key form.
        raw = {name: {"path": declared.get(name) or name, **DEFAULT_AGENTS[name]}
               for name in ("frontend", "backend")}
    if not isinstance(raw, dict) or not raw:
        raise SystemExit(f'{CONFIG_NAME}: "agents" must name at least one source tree')

    agents: dict[str, dict] = {}
    taken: set[str] = {str(v.get("prefix")) for v in raw.values() if isinstance(v, dict) and v.get("prefix")}
    for name, spec in raw.items():
        if isinstance(spec, str):
            spec = {"path": spec}
        if not NAME.match(name):
            raise SystemExit(f"{CONFIG_NAME}: agent name {name!r} must be lowercase letters, digits and dashes")
        if name in RESERVED:
            raise SystemExit(f"{CONFIG_NAME}: {name!r} is reserved" + (
                " for the owner's own tasks" if name == HUMAN else " for the plugin's own agent"))
        role = spec.get("role") or DEFAULT_AGENTS.get(name, {}).get("role") or "ui"
        if role not in ROLES:
            raise SystemExit(f"{CONFIG_NAME}: {name}.role must be one of {', '.join(ROLES)}, not {role!r}")
        prefix = spec.get("prefix")
        if not prefix:
            prefix = default_prefix(name, taken)
            taken.add(prefix)
        if not PREFIX.match(prefix):
            raise SystemExit(f"{CONFIG_NAME}: {name}.prefix must be 2-4 capital letters, not {prefix!r}")
        if prefix == HUMAN_PREFIX:
            raise SystemExit(f"{CONFIG_NAME}: {name}.prefix {HUMAN_PREFIX!r} is reserved for the owner's own tasks")
        model = spec.get("model") or ""
        if not _model_ok(model):
            raise SystemExit(f"{CONFIG_NAME}: {name}.model must be a model name, or an object "
                             f"mapping harnesses to model names")
        by_size = spec.get("model_by_size") or {}
        if not isinstance(by_size, dict):
            raise SystemExit(f"{CONFIG_NAME}: {name}.model_by_size must be an object mapping sizes "
                             f"({', '.join(SIZES)}) to models")
        for size, m in by_size.items():
            if size not in SIZES:
                raise SystemExit(f"{CONFIG_NAME}: {name}.model_by_size has {size!r} — sizes are "
                                 f"{', '.join(SIZES)}")
            if not m or not _model_ok(m):
                raise SystemExit(f"{CONFIG_NAME}: {name}.model_by_size.{size} must be a model name, "
                                 f"or an object mapping harnesses to model names")
        path = _clean(str(spec.get("path") or name))
        if not path or path == "." or ".." in Path(path).parts:
            raise SystemExit(f"{CONFIG_NAME}: {name}.path must be a directory inside the project")
        agents[name] = {
            "path": path,
            "role": role,
            "prefix": prefix,
            "focus": str(spec.get("focus") or "").strip(),
            "model": model,
            "model_by_size": dict(by_size),
        }

    prefixes = [a["prefix"] for a in agents.values()]
    if len(set(prefixes)) != len(prefixes):
        raise SystemExit(f"{CONFIG_NAME}: two agents share a task prefix — give each its own")
    paths = sorted((a["path"], n) for n, a in agents.items())
    for (p1, n1), (p2, n2) in zip(paths, paths[1:]):
        if p2 == p1 or p2.startswith(p1 + "/"):
            raise SystemExit(f"{CONFIG_NAME}: {n2}'s tree ({p2}) is inside {n1}'s ({p1}) — trees must not nest")
    return agents


def plugin_agents(declared: dict) -> dict[str, dict]:
    """The `supervisor` and `research` blocks, validated: {name: {"model", "effort"}}.
    Only the agents the config names; an absent one keeps the plugin's defaults."""
    out = {}
    for name in PLUGIN_AGENTS:
        spec = declared.get(name)
        if spec is None:
            continue
        if not isinstance(spec, dict):
            raise SystemExit(f'{CONFIG_NAME}: "{name}" must be an object, e.g. {{"model": "opus", "effort": "high"}}')
        keys = ("model", "effort", "model_by_job") if name == "supervisor" else ("model", "effort")
        unknown = [k for k in spec if k not in keys]
        if unknown:
            raise SystemExit(f"{CONFIG_NAME}: {name} takes only {', '.join(keys)}, not {', '.join(unknown)}")
        by_job = spec.get("model_by_job") or {}
        if not isinstance(by_job, dict):
            raise SystemExit(f"{CONFIG_NAME}: {name}.model_by_job must map jobs ({', '.join(JOBS)}) to models")
        for job, m in by_job.items():
            if job not in JOBS:
                raise SystemExit(f"{CONFIG_NAME}: {name}.model_by_job has {job!r} — jobs are {', '.join(JOBS)}")
            if not m or not _model_ok(m):
                raise SystemExit(f"{CONFIG_NAME}: {name}.model_by_job.{job} must be a model name, or an object "
                                 f"mapping harnesses to model names")
        model = spec.get("model") or ""
        if not _model_ok(model):
            raise SystemExit(f"{CONFIG_NAME}: {name}.model must be a model name, or an object "
                             f"mapping harnesses to model names")
        effort = str(spec.get("effort") or "")
        if effort and effort not in EFFORTS:
            raise SystemExit(f"{CONFIG_NAME}: {name}.effort must be one of {', '.join(EFFORTS)}, not {effort!r}")
        if model or effort or by_job:
            out[name] = {"model": model, "effort": effort, **({"model_by_job": dict(by_job)} if by_job else {})}
    return out


def supervisor_model(spec: dict, harness: str, jobs: list[str]) -> str:
    """The model for one supervisor session doing `jobs`. A job's own model is
    used only when every job in the session maps to that same model; a session
    mixing jobs, or holding any job without one (a "review-critical", say),
    runs on the supervisor's `model`. So a cheap model never takes a job it
    wasn't given. '' means the agent's default."""
    by_job = spec.get("model_by_job") or {}
    picked = {_pick(by_job.get(j), harness) for j in jobs} if jobs else {""}
    if len(picked) == 1 and (only := picked.pop()):
        return only
    return _pick(spec.get("model"), harness)


def away_settings(declared: dict) -> dict:
    """{"paid_budget_usd": float, "allow": [limits lifted]}, validated."""
    raw = declared.get("away") or {}
    if not isinstance(raw, dict):
        raise SystemExit(f'{CONFIG_NAME}: "away" must be an object, e.g. {{"paid_budget_usd": 1}}')
    unknown = [k for k in raw if k not in ("paid_budget_usd", "allow")]
    if unknown:
        raise SystemExit(f"{CONFIG_NAME}: away takes only paid_budget_usd and allow, not {', '.join(unknown)}")
    budget = raw.get("paid_budget_usd", 0)
    if isinstance(budget, bool) or not isinstance(budget, (int, float)) or budget < 0:
        raise SystemExit(f"{CONFIG_NAME}: away.paid_budget_usd must be a number of dollars, 0 or more")
    allow = raw.get("allow") or []
    if not isinstance(allow, list) or any(a not in AWAY_LIMITS for a in allow):
        raise SystemExit(f"{CONFIG_NAME}: away.allow lists limits to lift, from: {', '.join(AWAY_LIMITS)}")
    return {"paid_budget_usd": float(budget), "allow": list(allow)}


def _model_ok(model) -> bool:
    return isinstance(model, str) or (isinstance(model, dict) and all(
        isinstance(v, str) for v in model.values()))


def _pick(model, harness: str) -> str:
    if isinstance(model, dict):
        return str(model.get(harness) or "")
    return str(model or "")


def model_for(agent: dict, harness: str) -> str:
    """The agent's own model: what its harness file names, and the default."""
    return _pick(agent.get("model"), harness)


def task_size(task: dict) -> str:
    """small, medium or large; anything else (no size, the old `normal`) is medium."""
    size = str(task.get("size") or "").strip().lower()
    return size if size in SIZES else "medium"


def model_for_task(agent: dict, harness: str, task: dict | None) -> str:
    """The model for one task: the task's `model:`, else the agent's model for
    the task's size, else the agent's model. '' means the harness default."""
    if task:
        if (own := str(task.get("model") or "").strip()):
            return own
        if (sized := _pick((agent.get("model_by_size") or {}).get(task_size(task)), harness)):
            return sized
    return model_for(agent, harness)


def load(root: Path | None = None) -> dict:
    """Config with defaults filled in, plus the resolved absolute paths."""
    root = root or project_root()
    path = root / CONFIG_NAME
    declared: dict = {}
    if path.is_file():
        try:
            declared = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise SystemExit(f"{path} is not valid JSON: {exc}")

    workspace = declared.get("workspace")
    workspace = _clean(workspace) if isinstance(workspace, str) and workspace.strip() else DEFAULTS["workspace"]
    agents = parse_agents(declared)
    for name, agent in agents.items():
        agent["path_abs"] = (root / agent["path"]).resolve()
        if agent["path_abs"] == (root / workspace).resolve() or \
                (root / workspace).resolve().is_relative_to(agent["path_abs"]):
            raise SystemExit(f"{CONFIG_NAME}: the workspace must not sit inside {name}'s tree")

    data = {
        "root": root,
        "configured": path.is_file(),
        "legacy": path.is_file() and "agents" not in declared,
        "workspace": workspace,
        "workspace_path": (root / workspace).resolve(),
        "agents": agents,
        "plugin_agents": plugin_agents(declared),
        "away": away_settings(declared),
    }
    # The original keys, for anything still asking for the two classic trees.
    for key in ("frontend", "backend"):
        if key in agents:
            data[key] = agents[key]["path"]
            data[f"{key}_path"] = agents[key]["path_abs"]
    return data


def setting(key: str, default, root: Path | None = None):
    """A key beyond the layout, e.g. `idle_ticks` or `headless`."""
    path = (root or project_root()) / CONFIG_NAME
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get(key)
    except (OSError, ValueError):
        return default
    return default if value is None else value


def gitignore_add(root: Path, header: str, entries: list[str]) -> list[str]:
    """Add entries to the root .gitignore under one comment header, keeping the
    block together across calls. Returns the entries actually added."""
    path = root / ".gitignore"
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    have = {l.strip() for l in lines}
    new = [e for e in entries if e not in have]
    if not new:
        return []
    if header in have:
        at = lines.index(header) + 1
        while at < len(lines) and lines[at].strip() and not lines[at].startswith("#"):
            at += 1
        lines[at:at] = new
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [header, *new]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return new


def require(root: Path | None = None) -> dict:
    cfg = load(root)
    if not cfg["configured"]:
        raise SystemExit(
            f"no {CONFIG_NAME} in {cfg['root']} — run the sliced-loop init command to set this project up"
        )
    return cfg


if __name__ == "__main__":
    import sys

    cfg = load()
    if len(sys.argv) > 1:
        value = cfg.get(sys.argv[1], "")
        print(json.dumps(value, default=str) if isinstance(value, dict) else value)
    else:
        print(json.dumps(cfg, indent=2, default=str))
