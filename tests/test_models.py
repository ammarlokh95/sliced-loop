"""Which model a task runs on.  Run: python3 -m unittest discover -s tests

Precedence: the task's `model:` → the agent's `model_by_size[size]` → the
agent's `model` → '' (the harness default).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import config  # noqa: E402

AGENT = {"model": "sonnet", "model_by_size": {"small": "haiku", "large": {"claude": "opus", "opencode": "anthropic/x"}}}


class Precedence(unittest.TestCase):
    def pick(self, task, harness="claude", agent=AGENT):
        return config.model_for_task(agent, harness, task)

    def test_task_model_wins(self):
        self.assertEqual(self.pick({"size": "small", "model": "opus"}), "opus")

    def test_size_map_next(self):
        self.assertEqual(self.pick({"size": "small"}), "haiku")
        self.assertEqual(self.pick({"size": "large"}), "opus")
        self.assertEqual(self.pick({"size": "large"}, "opencode"), "anthropic/x")

    def test_agent_model_last(self):
        self.assertEqual(self.pick({"size": "medium"}), "sonnet")
        self.assertEqual(self.pick({}), "sonnet")
        self.assertEqual(self.pick(None), "sonnet")

    def test_size_missing_from_harness_map_falls_back(self):
        self.assertEqual(self.pick({"size": "large"}, "gemini"), "sonnet")

    def test_unknown_or_old_size_is_medium(self):
        self.assertEqual(config.task_size({"size": "normal"}), "medium")
        self.assertEqual(config.task_size({"size": "LARGE"}), "large")
        self.assertEqual(config.task_size({}), "medium")

    def test_nothing_configured(self):
        self.assertEqual(self.pick({"size": "small"}, agent={"model": ""}), "")


class Validation(unittest.TestCase):
    def agents(self, **spec):
        return config.parse_agents({"agents": {"backend": {"path": "api", "role": "service", **spec}}})

    def test_accepts_both_forms(self):
        a = self.agents(model="sonnet", model_by_size={"small": "haiku", "large": {"claude": "opus"}})
        self.assertEqual(a["backend"]["model_by_size"]["small"], "haiku")

    def test_rejects_unknown_size(self):
        with self.assertRaises(SystemExit) as e:
            self.agents(model_by_size={"tiny": "haiku"})
        self.assertIn("sizes are small, medium, large", str(e.exception))

    def test_rejects_bad_values(self):
        for bad in ({"small": 3}, {"small": ""}, {"small": {"claude": 1}}, ["haiku"]):
            with self.assertRaises(SystemExit):
                self.agents(model_by_size=bad)


class EndToEnd(unittest.TestCase):
    """`tasks.py model` and the headless command, in a throwaway project."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / ".sliced-loop.json").write_text(json.dumps({"agents": {
            "backend": {"path": "api", "role": "service", "model": "sonnet",
                        "model_by_size": {"small": "haiku"}}}}))
        tasks = root / ".claude/sliced-loop/tasks"
        tasks.mkdir(parents=True)
        (root / "api").mkdir()
        for tid, extra in (("BE-001", "size: small"), ("BE-002", "size: small\nmodel: opus"), ("BE-003", "")):
            (tasks / f"{tid}-t.md").write_text(textwrap.dedent(f"""\
                ---
                id: {tid}
                title: t
                owner: backend
                status: ready
                """) + (extra + "\n" if extra else "") + "---\n\n## Thread\n")
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(root), "PYTHONDONTWRITEBYTECODE": "1"}
        self.root = root

    def tearDown(self):
        self.tmp.cleanup()

    def run_py(self, code: str) -> str:
        return subprocess.run([sys.executable, "-c", code], env=self.env, cwd=self.root, text=True,
                              capture_output=True, check=True).stdout.strip()

    def test_tasks_model(self):
        for tid, want in (("BE-001", "haiku"), ("BE-002", "opus"), ("BE-003", "sonnet")):
            out = subprocess.run([sys.executable, str(SCRIPTS / "tasks.py"), "model", tid, "--harness", "claude"],
                                 env=self.env, cwd=self.root, text=True, capture_output=True, check=True).stdout
            self.assertTrue(out.startswith(want), out)

    def test_headless_command_carries_it(self):
        code = (f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import dispatch, tasklib;"
                "print(dispatch.command_for('claude', tasklib.ROOT, 'backend', 'P', task='BE-002'))")
        self.assertIn("'--model', 'opus'", self.run_py(code))


if __name__ == "__main__":
    unittest.main()
