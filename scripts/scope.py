#!/usr/bin/env python3
"""Confine each specialist agent to the directories it owns — for any harness.

    scope.py hook <harness>         read a hook payload on stdin, answer in that
                                    harness's own deny format (claude, gemini,
                                    cursor, codex)
    scope.py check --agent A --kind read|write|shell (--path P | --command C) [--cwd D]
                                    exit 0 if allowed; exit 2 with the reason on
                                    stderr if not (the OpenCode plugin calls this)

The rules live here once; each harness only differs in how it hands over the
tool call and how it expects to hear "no".

    every source-tree agent named in .sliced-loop.json:
              read+write  its own tree, <workspace>/
              read-only:  the other agents' memory files, and every contract in
                          <workspace>/capabilities/ except its own (a `service`
                          writes capabilities/<its name>/; a `ui` writes none)
              shell:      may not reference another agent's tree
              also:       read+write the project root's `.env.example` and
                          `.env.*.example` (placeholders only, says the brief)
    research  read        <workspace>/   write only <workspace>/research/

While the owner is away (<workspace>/.state/away.json), a tree agent's shell
commands that deploy or change hosted services are refused too, unless
"away.allow" in the config lifts that limit (AWAY_COMMANDS).

Which agent is acting comes from the harness when it can say (Claude Code's
`agent_type`), otherwise from `SLICED_LOOP_AGENT`, which the loop driver sets
when it launches a specialist as its own headless process. The main thread, the
supervisor and anything unrecognised pass through untouched, and so does a
project with no `.sliced-loop.json`.

File tools are enforced exactly. Shell commands are checked by pattern only: a
shell has routes a text check cannot see, so this is a guard rail, not a jail.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as cfg_module  # noqa: E402

RESEARCH = "research"
# The one file outside its tree a source-tree agent may write: the project
# root's list of settings, so a new one reaches it. Real `.env` files stay out.
ENV_EXAMPLE = re.compile(r"^\.env(\.[A-Za-z0-9_-]+)?\.example$")
AGENT_ENV = "SLICED_LOOP_AGENT"
# Commands that act on the world outside the repository, by the away limit
# that holds them back. Pattern-matched, like every shell check here.
AWAY_COMMANDS = {
    "deploys": r"\b(vercel|netlify|fly|flyctl|railway|heroku|wrangler|firebase|amplify|eas|render)\b[^\n;&|]*"
               r"\b(deploy|publish|up|release|submit|promote)\b|\bnpm\s+publish\b|\bgh\s+release\s+create\b"
               r"|\bterraform\s+apply\b|\bkubectl\s+(apply|rollout)\b|\bsupabase\s+functions\s+deploy\b",
    "hosted": r"\bsupabase\s+(db\s+push|link|secrets\s+set|projects\s+create)\b|\bstripe\s+(products|prices|webhooks?)\s+create\b"
              r"|\b(vercel|netlify)\s+env\s+(add|rm)\b|\bgh\s+(repo|secret)\s+(create|set|edit|delete)\b",
}
ROOT_ENVS = ("SLICED_LOOP_ROOT", "CLAUDE_PROJECT_DIR", "GEMINI_PROJECT_DIR")


# --- the rules --------------------------------------------------------------

def find_root(cwd: str | None) -> Path | None:
    for name in ROOT_ENVS:
        env = os.environ.get(name)
        if env and Path(env).is_dir():
            root = Path(env).resolve()
            return root if (root / cfg_module.CONFIG_NAME).is_file() else None
    if not cwd:
        return None
    here = Path(cwd).resolve()
    for candidate in (here, *here.parents):
        if (candidate / cfg_module.CONFIG_NAME).is_file():
            return candidate
    return None


def load_layout(root: Path) -> dict:
    try:
        cfg = cfg_module.load(root)
    except SystemExit:
        # An unreadable config still confines the two classic agents, rather
        # than failing open for them.
        agents = cfg_module.parse_agents({})
        return {"workspace": cfg_module.DEFAULTS["workspace"],
                "agents": {n: a["path"] for n, a in agents.items()},
                "roles": {n: a["role"] for n, a in agents.items()}}
    return {"workspace": cfg["workspace"],
            "agents": {n: a["path"] for n, a in cfg["agents"].items()},
            "roles": {n: a["role"] for n, a in cfg["agents"].items()}}


def rules(agent: str, layout: dict) -> dict:
    ws, trees = layout["workspace"], layout["agents"]
    if agent == RESEARCH:
        return {"read": [ws], "write": [f"{ws}/research"], "write_deny": [],
                "shell_deny": list(trees.values())}

    others = [n for n in trees if n != agent]
    deny = []
    if others:
        names = "|".join(re.escape(n) for n in others)
        deny.append((rf"^{re.escape(ws)}/memory/({names})\.md$", "another agent's memory file"))
    if layout["roles"][agent] == "service":
        # Its own contract only: capabilities/<agent>/.
        deny.append((rf"^{re.escape(ws)}/capabilities(/(?!{re.escape(agent)}(/|$))|$)",
                     f"published contracts other than your own ({ws}/capabilities/{agent}/)"))
    else:
        deny.append((rf"^{re.escape(ws)}/capabilities(/|$)",
                     f"the published contracts in {ws}/capabilities/ — a ui agent consumes them"))
    return {"read": [trees[agent], ws], "write": [trees[agent], ws], "write_deny": deny,
            "shell_deny": [trees[n] for n in others]}


def _under(abs_path: str, root: Path, rels: list[str]) -> bool:
    for rel in rels:
        base = os.path.normpath(os.path.join(os.path.realpath(root), rel))
        if abs_path == base or abs_path.startswith(base + os.sep):
            return True
    return False


def _listing(rels: list[str]) -> str:
    return ", ".join(f"{r}/" for r in rels)


def decide(agent: str, kind: str, root: Path, *, path: str = "",
           command: str = "", cwd: str = "") -> str | None:
    """None if the call is allowed, otherwise the reason it is not."""
    if not agent:
        return None
    layout = load_layout(root)
    if agent != RESEARCH and agent not in layout["agents"]:
        return None  # the main thread, the supervisor, anything unrecognised
    r = rules(agent, layout)
    ws = layout["workspace"]

    if kind in ("read", "write"):
        if not path:
            return None
        base = cwd or str(root)
        abs_path = os.path.realpath(path if os.path.isabs(path) else os.path.join(base, path))
        if agent != RESEARCH and os.path.dirname(abs_path) == os.path.realpath(root) \
                and ENV_EXAMPLE.match(os.path.basename(abs_path)):
            return None
        allowed = r[kind]
        if not _under(abs_path, root, allowed):
            return (f"Out of scope: the {agent} agent may {kind} only within {_listing(allowed)}. "
                    f"Blocked: {abs_path}. If this needs work outside your scope, open a task in "
                    f"{ws}/tasks/ for the agent that owns it and mark yourself blocked on it.")
        if kind == "write":
            rel = os.path.relpath(abs_path, os.path.realpath(root))
            for pattern, why in r["write_deny"]:
                if re.search(pattern, rel):
                    return (f"Read-only for the {agent} agent: {why}. Blocked write: {rel}. "
                            f"If it is wrong, raise it in a task rather than editing it.")
        return None

    if kind == "shell" and command and agent != RESEARCH and (why := away_denial(root, ws, command)):
        return why
    if kind == "shell" and command and r["shell_deny"]:
        dirs = "|".join(re.escape(d) for d in r["shell_deny"])
        if re.search(rf"(^|[^A-Za-z0-9_.-])\.{{0,2}}/?({dirs})(/|$)", command, re.M):
            names = " or ".join(f"{d}/" for d in r["shell_deny"])
            return f"Out of scope: the {agent} agent must not touch {names}. Command referenced it: {command}"
    return None


def away_denial(root: Path, ws: str, command: str) -> str | None:
    """While the owner is away, deploys and hosted-service changes wait."""
    try:
        info = json.loads((root / ws / ".state" / "away.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    import datetime
    if info.get("until") and str(info["until"]) < datetime.date.today().isoformat():
        return None
    try:
        allow = set(cfg_module.load(root)["away"]["allow"])
    except SystemExit:
        allow = set()
    for limit, pattern in AWAY_COMMANDS.items():
        if limit not in allow and re.search(pattern, command, re.I):
            return (f"Not while the owner is away: {limit} wait for them. Prepare it instead — the exact "
                    f"command and what it changes — as an owner task (`tasks.py ask`), and carry on with "
                    f"work that doesn't need it. Blocked: {command}")
    return None


# --- harness adapters -------------------------------------------------------
#
# Each adapter turns a payload into (agent, kind, path, command, cwd) and knows
# how to print a denial. Tool names differ per harness; unknown tools pass.

def _get(d: dict, *keys: str) -> str:
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v:
            return v
    return ""


PLUGIN_PREFIX = "sliced-loop:"


def agent_name(raw: str) -> str:
    """Claude Code reports a plugin's subagent by its scoped name, e.g.
    `sliced-loop:research`. Tree agents are project agents and arrive bare."""
    raw = (raw or "").strip()
    return raw[len(PLUGIN_PREFIX):] if raw.startswith(PLUGIN_PREFIX) else raw


def _env_agent() -> str:
    # The GEMINI_CLI_ copy survives Gemini's hook-environment redaction.
    return (os.environ.get(AGENT_ENV) or os.environ.get("GEMINI_CLI_" + AGENT_ENV) or "").strip()


CLAUDE_TOOLS = {"Read": "read", "Glob": "read", "Grep": "read",
                "Edit": "write", "Write": "write", "NotebookEdit": "write",
                "Bash": "shell"}

GEMINI_TOOLS = {"read_file": "read", "read_many_files": "read", "glob": "read",
                "search_file_content": "read", "grep": "read", "list_directory": "read",
                "write_file": "write", "replace": "write", "edit": "write",
                "run_shell_command": "shell"}


CURSOR_TOOLS = {"shell": "shell", "read": "read", "grep": "read", "glob": "read",
                "write": "write", "edit": "write", "delete": "write"}


def parse_claude(p: dict) -> tuple:
    agent = _get(p, "agent_type") or _env_agent()
    ti = p.get("tool_input") or {}
    kind = CLAUDE_TOOLS.get(p.get("tool_name", ""), "")
    return (agent, kind, _get(ti, "file_path", "notebook_path", "path"),
            _get(ti, "command"), _get(p, "cwd"))


def parse_gemini(p: dict) -> tuple:
    ti = p.get("tool_input") or {}
    kind = GEMINI_TOOLS.get(p.get("tool_name", ""), "")
    path = _get(ti, "file_path", "absolute_path", "path", "dir_path")
    if not path and isinstance(ti.get("paths"), list) and ti["paths"]:
        path = str(ti["paths"][0])
    return (_get(p, "agent_type", "agent_name") or _env_agent(), kind, path,
            _get(ti, "command"), _get(p, "cwd"))


def parse_cursor(p: dict) -> tuple:
    event = _get(p, "hook_event_name")
    roots = p.get("workspace_roots") or []
    cwd = _get(p, "cwd") or (roots[0] if roots else "")
    agent = _get(p, "agent_type", "subagent_type") or _env_agent()
    if event == "beforeShellExecution" or "command" in p:
        return (agent, "shell", "", _get(p, "command"), cwd)
    if event == "beforeReadFile":
        return (agent, "read", _get(p, "file_path"), "", cwd)
    if event == "preToolUse":
        ti = p.get("tool_input") or {}
        name = str(p.get("tool_name", "")).lower()
        kind = CURSOR_TOOLS.get(name, "")
        return (agent, kind, _get(ti, "file_path", "path", "target_file"),
                _get(ti, "command"), cwd)
    return (agent, "write" if _get(p, "file_path") else "", _get(p, "file_path"), "", cwd)


def parse_codex(p: dict) -> tuple:
    ti = p.get("tool_input") or {}
    name = _get(p, "tool_name")
    kind = "shell" if name in ("Bash", "shell", "exec_command", "local_shell") else ""
    command = _get(ti, "command")
    if not command and isinstance(ti.get("command"), list):
        command = " ".join(map(str, ti["command"]))
    if name == "apply_patch":
        kind = "write"
    return (_get(p, "agent_type", "agent_role") or _env_agent(), kind,
            _get(ti, "file_path", "path"), command, _get(p, "cwd"))


def deny_claude(reason: str) -> int:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))
    return 0


def deny_gemini(reason: str) -> int:
    print(json.dumps({"decision": "deny", "reason": reason}))
    return 0


def deny_cursor(reason: str) -> int:
    print(json.dumps({"permission": "deny", "user_message": reason, "agent_message": reason}))
    return 0


def allow_cursor() -> int:
    print(json.dumps({"permission": "allow"}))
    return 0


def deny_codex(reason: str) -> int:
    return deny_claude(reason)


ADAPTERS = {
    "claude": (parse_claude, deny_claude, lambda: 0),
    "gemini": (parse_gemini, deny_gemini, lambda: 0),
    "cursor": (parse_cursor, deny_cursor, allow_cursor),
    "codex": (parse_codex, deny_codex, lambda: 0),
}


def apply_patch_paths(patch: str) -> list[str]:
    return re.findall(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", patch, re.M)


def cmd_hook(harness: str) -> int:
    parse, deny, allow = ADAPTERS[harness]
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return allow()
    agent, kind, path, command, cwd = parse(payload)
    agent = agent_name(agent)
    if not agent or not kind:
        return allow()
    root = find_root(cwd or os.getcwd())
    if root is None:
        return allow()

    # Codex writes through apply_patch: every file the patch names is a write.
    if harness == "codex" and kind == "write" and not path:
        patch = _get(payload.get("tool_input") or {}, "input", "patch", "command")
        for target in apply_patch_paths(patch):
            reason = decide(agent, "write", root, path=target.strip(), cwd=cwd)
            if reason:
                return deny(reason)
        return allow()

    reason = decide(agent, kind, root, path=path, command=command, cwd=cwd)
    return deny(reason) if reason else allow()


def cmd_check(args: argparse.Namespace) -> int:
    agent = agent_name(args.agent or _env_agent())
    root = find_root(args.cwd or os.getcwd())
    if root is None:
        return 0
    reason = decide(agent, args.kind, root, path=args.path or "",
                    command=args.command or "", cwd=args.cwd or "")
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("hook")
    h.add_argument("harness", choices=sorted(ADAPTERS))
    c = sub.add_parser("check")
    c.add_argument("--agent", default="")
    c.add_argument("--kind", required=True, choices=["read", "write", "shell"])
    c.add_argument("--path")
    c.add_argument("--command")
    c.add_argument("--cwd")
    args = parser.parse_args()
    return cmd_hook(args.harness) if args.cmd == "hook" else cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
