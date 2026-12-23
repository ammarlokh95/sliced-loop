"""The supervisor's model, usage limits, owner tasks and away mode.

Run: python3 -m unittest discover -s tests

The scripts read the project at import time, so everything that needs a
project runs in a subprocess against a throwaway one.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import config  # noqa: E402


class ConfigValidation(unittest.TestCase):
    def test_plugin_agents(self):
        got = config.plugin_agents({"supervisor": {"model": "opus", "effort": "high"},
                                    "research": {"model": {"claude": "sonnet"}}})
        self.assertEqual(got["supervisor"], {"model": "opus", "effort": "high"})
        self.assertEqual(got["research"]["model"], {"claude": "sonnet"})
        self.assertEqual(config.plugin_agents({}), {})

    def test_plugin_agents_rejects(self):
        for bad in ({"supervisor": "opus"}, {"supervisor": {"model": 3}},
                    {"supervisor": {"effort": "huge"}}, {"supervisor": {"temperature": 1}}):
            with self.assertRaises(SystemExit):
                config.plugin_agents(bad)

    def test_away_settings(self):
        self.assertEqual(config.away_settings({}), {"paid_budget_usd": 0.0, "allow": []})
        self.assertEqual(config.away_settings({"away": {"paid_budget_usd": 1, "allow": ["deploys"]}}),
                         {"paid_budget_usd": 1.0, "allow": ["deploys"]})
        for bad in ({"paid_budget_usd": -1}, {"paid_budget_usd": "1"}, {"allow": ["everything"]},
                    {"budget": 1}, "yes"):
            with self.assertRaises(SystemExit):
                config.away_settings({"away": bad})

    def test_human_is_reserved(self):
        with self.assertRaises(SystemExit):
            config.parse_agents({"agents": {"human": {"path": "h"}}})
        with self.assertRaises(SystemExit) as e:
            config.parse_agents({"agents": {"hub": {"path": "h", "prefix": "HU"}}})
        self.assertIn("owner's own tasks", str(e.exception))


class SupervisorByJob(unittest.TestCase):
    SPEC = {"model": "opus", "effort": "high",
            "model_by_job": {"review": "sonnet", "phase-end": "sonnet", "pause": {"claude": "haiku"}}}

    def pick(self, *jobs, harness="claude"):
        return config.supervisor_model(self.SPEC, harness, list(jobs))

    def test_one_job_with_a_model(self):
        self.assertEqual(self.pick("review"), "sonnet")
        self.assertEqual(self.pick("review", "phase-end"), "sonnet")  # same model: fine
        self.assertEqual(self.pick("pause"), "haiku")

    def test_anything_else_gets_the_main_model(self):
        self.assertEqual(self.pick("question"), "opus")
        self.assertEqual(self.pick("review", "question"), "opus")
        self.assertEqual(self.pick("review", "pause"), "opus")  # two different job models
        self.assertEqual(self.pick("review-critical"), "opus")
        self.assertEqual(self.pick(), "opus")
        self.assertEqual(self.pick("pause", harness="gemini"), "opus")  # no entry for that harness

    def test_validation(self):
        got = config.plugin_agents({"supervisor": self.SPEC})
        self.assertEqual(got["supervisor"]["model_by_job"]["review"], "sonnet")
        for bad in ({"model_by_job": {"plan": "sonnet"}}, {"model_by_job": {"review": ""}},
                    {"model_by_job": ["sonnet"]}):
            with self.assertRaises(SystemExit):
                config.plugin_agents({"supervisor": bad})
        with self.assertRaises(SystemExit):
            config.plugin_agents({"research": {"model_by_job": {"review": "sonnet"}}})


class LimitParsing(unittest.TestCase):
    """tasklib's parser, against a fixed 'now' of 2026-12-22 15:00 local time."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["CLAUDE_PROJECT_DIR"] = cls.tmp.name  # tasklib loads a project on import
        import tasklib
        cls.tl = tasklib
        cls.now = datetime(2026, 12, 22, 15, 0).timestamp()

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        cls.tmp.cleanup()

    def at(self, text):
        hit, until, _ = self.tl.limit_in_text(text, self.now)
        return hit, until and datetime.fromtimestamp(until).strftime("%m-%d %H:%M")

    def test_claude_messages(self):
        self.assertEqual(self.at("You've hit your 5-hour limit · resets 9:30pm"), (True, "12-22 21:30"))
        self.assertEqual(self.at("Claude AI usage limit reached|1766440800")[0], True)
        self.assertEqual(self.tl.parse_reset("limit reached|1766440800"), 1766440800.0)

    def test_past_time_is_tomorrow(self):
        self.assertEqual(self.at("hit your 5-hour limit · resets 9am"), (True, "12-23 09:00"))

    def test_relative(self):
        self.assertEqual(self.at("rate_limit_error: try again in 5 minutes"), (True, "12-22 15:05"))

    def test_with_zone(self):
        hit, until = self.at("hit your weekly limit · resets Dec 26, 9am (UTC)")
        self.assertTrue(hit)
        self.assertEqual(datetime.fromtimestamp(self.tl.parse_reset("resets Dec 26, 9am (UTC)", self.now),
                                                timezone.utc).strftime("%m-%d %H:%M"), "12-26 09:00")

    def test_no_time_given(self):
        self.assertEqual(self.at("429 Too Many Requests: rate limited"), (True, None))

    def test_not_a_limit(self):
        for text in ("implemented rate limiting middleware", "added a 429 handler", "resets 2am",
                     "the counter resets 9:30pm daily"):
            self.assertFalse(self.at(text)[0], text)


class Project(unittest.TestCase):
    """A throwaway project with a backend agent and a few tasks."""

    CONFIG = {"agents": {"backend": {"path": "api", "role": "service"}},
              "supervisor": {"model": "opus", "effort": "high"},
              "away": {"paid_budget_usd": 1},
              "harnesses": ["claude"]}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.root = Path(self.tmp.name)
        (root / ".sliced-loop.json").write_text(json.dumps(self.CONFIG))
        (root / "api").mkdir()
        self.tasks = root / ".claude/sliced-loop/tasks"
        self.tasks.mkdir(parents=True)
        self.task("BE-001", "ready")
        self.task("BE-002", "ready")
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(root), "PYTHONDONTWRITEBYTECODE": "1"}
        self.py("tick.py", "plan")  # first tick: start tracking

    def tearDown(self):
        self.tmp.cleanup()

    def task(self, tid, status, owner="backend", body=""):
        (self.tasks / f"{tid}-t.md").write_text(textwrap.dedent(f"""\
            ---
            id: {tid}
            title: task {tid}
            owner: {owner}
            status: {status}
            priority: P1
            depends_on: []
            ---

            """) + body + "\n## Thread\n")

    def py(self, script, *args, check=True):
        out = subprocess.run([sys.executable, str(SCRIPTS / script), *args], env=self.env, cwd=self.root,
                             text=True, capture_output=True)
        if check and out.returncode != 0:
            self.fail(f"{script} {args} exited {out.returncode}: {out.stderr}")
        return out.stdout

    def code(self, src):
        return subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(SCRIPTS)!r})\n" + src],
                              env=self.env, cwd=self.root, text=True, capture_output=True, check=True).stdout

    def status_of(self, tid):
        text = next(self.tasks.glob(f"{tid}-*.md")).read_text()
        return next(l.split(":", 1)[1].strip() for l in text.splitlines() if l.startswith("status:"))


class SupervisorModel(Project):
    def test_sync_writes_project_copy(self):
        self.py("agents.py", "sync")
        text = (self.root / ".claude/agents/supervisor.md").read_text()
        self.assertIn("model: opus", text)
        self.assertIn("effort: high", text)
        self.assertIn("generated by sliced-loop", text)

    def test_headless_command(self):
        self.py("agents.py", "sync")
        out = self.code("import dispatch, tasklib\n"
                        "print(dispatch.command_for('claude', tasklib.ROOT, 'supervisor', 'P', native=True))")
        self.assertIn("'--agent', 'supervisor', '--model', 'opus', '--effort', 'high'", out)

    def test_without_block_the_plugin_agent_stands(self):
        self.root.joinpath(".sliced-loop.json").write_text(json.dumps(
            {k: v for k, v in self.CONFIG.items() if k != "supervisor"}))
        self.py("agents.py", "sync")
        self.assertFalse((self.root / ".claude/agents/supervisor.md").exists())
        out = self.code("import dispatch, tasklib\n"
                        "print(dispatch.command_for('claude', tasklib.ROOT, 'supervisor', 'P', native=True))")
        self.assertIn("'sliced-loop:supervisor'", out)
        self.assertNotIn("--model", out)


class SupervisorJobs(Project):
    CONFIG = {**Project.CONFIG, "supervisor": {"model": "opus", "model_by_job": {"review": "sonnet"}}}

    def plan_json(self):
        return json.loads(self.py("tick.py", "plan", "--json"))

    def line(self):
        return next(l for l in self.py("tick.py", "plan", "--harness", "claude").splitlines()
                    if l.startswith("SUPERVISOR"))

    def test_routine_review_on_the_job_model(self):
        self.task("BE-001", "review")
        self.assertIn("model sonnet; jobs: review", self.line())

    def test_critical_review_on_the_main_model(self):
        self.task("BE-001", "review", body="")
        f = next(self.tasks.glob("BE-001-*.md"))
        f.write_text(f.read_text().replace("priority: P1", "priority: P1\nsize: large"))
        self.assertIn("model opus; jobs: review-critical", self.line())

    def test_mixed_tick_on_the_main_model(self):
        self.task("BE-001", "review")
        self.task("BE-003", "proposed")
        self.assertIn("model opus; jobs: review, triage", self.line())

    def test_loop_passes_it(self):
        self.task("BE-001", "review")
        out = self.code("import dispatch, tasklib, tick\n"
                        "p = tick.plan(peek=True)\n"
                        "_, m, _ = tick.supervisor_agent('claude', p['jobs'])\n"
                        "print(dispatch.command_for('claude', tasklib.ROOT, 'supervisor', 'P', native=True, model=m))")
        self.assertIn("'--model', 'sonnet'", out)

    def test_plan_spawns_the_project_copy(self):
        sys.path.insert(0, str(SCRIPTS))
        import build
        text = build.body_for("commands", "plan", "claude")
        self.assertIn("the project's own `supervisor` if `.claude/agents/supervisor.md`", text)


class UsageLimit(Project):
    def test_hold_then_resume(self):
        self.task("BE-001", "in-progress")  # its session was just cut off: not stale by age
        self.py("tick.py", "plan")
        self.py("tasks.py", "limit", "set", "You've hit your 5-hour limit · resets 11:59pm", "--task", "BE-001")
        plan = self.py("tick.py", "plan", "--harness", "claude")
        self.assertIn("LIMITED", plan)
        self.assertNotIn("DISPATCH", plan)
        self.assertEqual(self.py("tick.py", "next").strip(), "nothing to dispatch")
        self.py("tasks.py", "limit", "off")
        self.assertIn("DISPATCH backend BE-001 (resume)", self.py("tick.py", "next"))
        # Listed once: it is not owed again.
        self.assertNotIn("BE-001 (resume)", self.py("tick.py", "next"))

    def test_running_session_is_never_redispatched(self):
        self.task("BE-001", "in-progress")
        self.py("tasks.py", "limit", "set", "resets 11:59pm", "--task", "BE-001")
        self.py("tasks.py", "limit", "off")
        lock = self.root / ".claude/sliced-loop/.state/running/backend.json"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({"pid": os.getpid(), "task": "BE-001"}))  # a live pid
        self.assertEqual(self.py("tick.py", "next").strip(), "nothing to dispatch")

    def test_reap_records_a_limit_from_a_detached_session(self):
        log = self.root / "sess.log"
        log.write_text("working\nYou've hit your 5-hour limit · resets 11:59pm\n")
        lock = self.root / ".claude/sliced-loop/.state/running/backend.json"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({"pid": 999999, "task": "BE-002", "log": str(log)}))
        self.py("tick.py", "plan")
        self.assertIn("owed a resume: BE-002", self.py("tasks.py", "limit"))
        self.assertFalse(lock.exists())

    def test_loop_holds_without_counting_idle(self):
        self.py("tasks.py", "limit", "set", "resets 11:59pm")
        out = self.code("import loop\nprint(loop.tick('claude'))")
        self.assertIn("(None, 'usage limit", out)

    def test_rewind_restores_the_digest(self):
        self.task("BE-002", "review")
        first = self.py("tick.py", "plan", "--harness", "claude")
        self.assertIn("awaits acceptance", first)
        self.assertNotIn("awaits acceptance", self.py("tick.py", "plan", "--peek"))
        self.py("tasks.py", "limit", "set", "resets 11:59pm", "--rewind")
        self.py("tasks.py", "limit", "off")
        self.assertIn("awaits acceptance", self.py("tick.py", "plan", "--peek"))


class OwnerTasks(Project):
    def test_ask_blocks_then_ticking_releases(self):
        out = self.py("tasks.py", "ask", "Pricing", "--item", "Monthly price?", "--item", "Free tier?",
                      "--blocks", "BE-002")
        self.assertIn("HU-001", out)
        self.assertEqual(self.status_of("BE-002"), "blocked")
        self.assertIn("OWNER    HU-001", self.py("tasks.py", "status"))
        plan = self.py("tick.py", "plan", "--harness", "claude")
        self.assertNotIn("DISPATCH backend HU-001", plan)
        self.assertNotIn("SUPERVISOR needed", plan)  # an open owner task needs nobody

        hu = next(self.tasks.glob("HU-001-*.md"))
        hu.write_text(hu.read_text().replace("- [ ] Monthly price?", "- [x] Monthly price?\n  $9")
                      .replace("- [ ] Free tier?", "- [x] Free tier?"))
        plan = self.py("tick.py", "plan", "--harness", "claude")
        self.assertIn("AUTO     HU-001 [human] ready -> done", plan)
        self.assertIn("AUTO     BE-002 [backend] blocked -> ready", plan)
        self.assertIn("HU-001 [human] answered by the owner", plan)
        self.assertIn("$9", plan)

    def test_partly_ticked_stays_open(self):
        self.py("tasks.py", "ask", "Two things", "--item", "a", "--item", "b", "--blocks", "BE-002")
        hu = next(self.tasks.glob("HU-001-*.md"))
        hu.write_text(hu.read_text().replace("- [ ] a", "- [x] a"))
        self.py("tick.py", "plan")
        self.assertEqual(self.status_of("HU-001"), "ready")
        self.assertEqual(self.status_of("BE-002"), "blocked")

    def test_owner_task_by_hand_never_dispatched(self):
        self.task("HU-001", "ready", owner="human", body="- [ ] approve the copy\n")
        self.assertNotIn("HU-001", self.py("tick.py", "next"))

    def test_open_owner_task_does_not_hold_phase_end(self):
        self.task("BE-001", "done")
        self.task("BE-002", "done")
        self.task("HU-001", "ready", owner="human", body="- [ ] later\n")
        self.assertIn("phase end", self.py("tick.py", "plan"))


class Away(Project):
    def test_budget(self):
        self.py("tasks.py", "away", "on", "--until", "2099-01-01")
        self.assertIn("ok", self.py("tasks.py", "spend", "check", "0.5"))
        self.py("tasks.py", "spend", "log", "0.7", "live eval", "--agent", "backend")
        over = subprocess.run([sys.executable, str(SCRIPTS / "tasks.py"), "spend", "check", "0.5"],
                              env=self.env, cwd=self.root, text=True, capture_output=True)
        self.assertEqual(over.returncode, 1)
        self.assertIn("OVER", over.stdout)

    def test_expired_away_is_off(self):
        self.py("tasks.py", "away", "on", "--until", "2000-01-01")
        self.assertIn("not away", self.py("tasks.py", "away"))

    def test_progress_report_and_digest(self):
        self.py("loop.py", "--away", "--until", "2099-01-01")
        self.py("tasks.py", "ask", "Key", "--item", "Stripe test key", "--blocks", "BE-002")
        self.task("BE-001", "review")
        plan = self.py("tick.py", "plan", "--harness", "claude")
        self.assertIn("AWAY", plan)
        self.assertIn("### Away", plan)
        report = (self.root / ".claude/sliced-loop/reports/away-progress.md").read_text()
        self.assertIn("## Waiting on you (1)", report)
        self.assertIn("Stripe test key", report)
        self.assertIn("BE-002 task BE-002 — on HU-001", report)
        stamp = report.splitlines()[0]
        time.sleep(1.1)
        self.py("tick.py", "plan")
        self.assertEqual((self.root / ".claude/sliced-loop/reports/away-progress.md")
                         .read_text().splitlines()[0], stamp)  # unchanged board: not rewritten

    def scope(self, command):
        return subprocess.run([sys.executable, str(SCRIPTS / "scope.py"), "check", "--agent", "backend",
                               "--kind", "shell", "--command", command],
                              env=self.env, cwd=self.root, capture_output=True).returncode

    def test_scope_refuses_deploys_while_away(self):
        self.assertEqual(self.scope("vercel deploy --prod"), 0)
        self.py("tasks.py", "away", "on")
        for cmd in ("vercel deploy --prod", "npx vercel --prod deploy", "supabase db push", "npm publish"):
            self.assertEqual(self.scope(cmd), 2, cmd)
        for cmd in ("npm test", "git commit -m x", "npm run build"):
            self.assertEqual(self.scope(cmd), 0, cmd)

    def test_allow_lifts_a_limit(self):
        self.root.joinpath(".sliced-loop.json").write_text(json.dumps(
            {**self.CONFIG, "away": {"allow": ["deploys"]}}))
        self.py("tasks.py", "away", "on")
        self.assertEqual(self.scope("vercel deploy --prod"), 0)
        self.assertEqual(self.scope("supabase db push"), 2)


if __name__ == "__main__":
    unittest.main()
