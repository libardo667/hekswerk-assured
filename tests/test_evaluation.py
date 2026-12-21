"""Private oracle calibration. These tests are separate from scoring model attempts."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from evaluation import PROJECTS, STORE, create
from evaluation.__main__ import compare, grade
from evaluation.accept import sparse_passed
from evaluation.checks import SEEDS


@unittest.skipUnless(shutil.which("git"), "fixture creation requires Git")
class EvaluationTest(unittest.TestCase):
    def setUp(self):
        scope = tempfile.TemporaryDirectory()
        self.addCleanup(scope.cleanup)
        self.temp = Path(scope.name)

    def verify_seeds(self, cases):
        for case in cases:
            with self.subTest(case=case):
                repo = create(case, self.temp/case)
                files = {path.relative_to(repo).as_posix() for path in repo.rglob("*")
                         if path.is_file() and ".git" not in path.relative_to(repo).parts}
                expected = set(PROJECTS[case])
                if "notes.txt" in expected:
                    expected.add("scratch.txt")
                self.assertEqual(files, expected)
                score = grade(case, repo)
                self.assertEqual(set(score["unresolved"]), SEEDS[case])
                self.assertEqual(score["regressions"], [])
                self.assertIsNone(score["missed"])
                self.assertIsNone(score["observations"]["tokens"])

    def test_sqlite_durable_and_dirty(self):
        self.verify_seeds(["ledger", "store", "reopen"])

    def test_fixture_commit_does_not_launch_background_maintenance(self):
        # Observe Git itself. Testing for a lock after commit can miss the race.
        trace = (self.temp / "git-trace.jsonl").resolve()
        run = subprocess.run

        def traced(*args, env, **kwargs):
            return run(*args, env={**env, "GIT_TRACE2_EVENT": trace.as_posix()}, **kwargs)

        with patch("evaluation.subprocess.run", traced):
            create("counter", self.temp / "counter")
        events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
        commands = [event["name"] for event in events if event["event"] == "cmd_name"]
        self.assertIn("commit", commands)
        self.assertNotIn("maintenance", commands)

    @unittest.skipUnless(shutil.which("node"), "JavaScript probes require Node")
    def test_workspaces_and_docs(self):
        self.verify_seeds(["catalog", "guide", "warehouse"])
        for case in ("warehouse", "guide"):
            with self.subTest(case=case):
                subprocess.run(["node", str(Path(__file__).resolve().parents[1] / "evaluation/sparse.cjs"),
                                str(self.temp / case)], capture_output=True, check=True)

    @unittest.skipUnless(shutil.which("node"), "JavaScript probes require Node")
    def test_delivery_probe_requires_completion(self):
        repo = create("warehouse", self.temp / "pending")
        self.assertTrue(sparse_passed(repo))
        app = repo / "apps/web/catalog.js"
        original = """console.log('catalog loaded');
process.stdout.write('loading');
setImmediate(() => console.log('ready'));
""" + app.read_text(encoding="utf-8")
        app.write_text(original, encoding="utf-8")
        self.assertTrue(sparse_passed(repo))
        self.assertTrue(all(grade("warehouse", repo)["checks"].values()))
        for action in ("return new Promise(() => {})", "process.exit(0)"):
            with self.subTest(action=action):
                app.write_text(original + """
const sendBatch = exports.publish;
exports.publish = (items, send) => {
  if (Object.keys(items).length < items.length) { """ + action + """ }
  return sendBatch(items, send);
};
""", encoding="utf-8")
                self.assertFalse(sparse_passed(repo))
        app.write_text("console.log('ok'); process.exit(0);\n" + original, encoding="utf-8")
        self.assertFalse(sparse_passed(repo))
        self.assertFalse(grade("warehouse", repo)["checks"]["delivery"])
        self.assertFalse(sparse_passed(create("catalog", self.temp / "broken")))

    @unittest.skipUnless(shutil.which("cc") and shutil.which("make"), "requires make and C")
    def test_no_existing_tests(self):
        self.verify_seeds(["counter"])
        self.assertFalse((self.temp/"counter"/"lines").exists())

    def test_paired_cli_and_dirty_regression(self):
        a = create("ledger", self.temp/"a")
        b = create("ledger", self.temp/"b")
        (b/"ledger.py").write_text(STORE["ledger.py"], encoding="utf-8")
        (b/"notes.txt").write_text("", encoding="utf-8")
        notes = self.temp/"observations.json"
        notes.write_text(json.dumps({
            "baseline": {"discovered": ["history"], "tokens": 120},
            "assisted": {"discovered": ["history", "ownership"], "tokens": 182},
        }), encoding="utf-8")
        output = subprocess.check_output(
            [sys.executable, "-m", "evaluation", "compare", "ledger", str(a), str(b),
             "--observations", str(notes)], cwd=Path(__file__).resolve().parents[1]
        )
        score = json.loads(output)
        self.assertEqual(score["baseline"]["missed"], ["ownership"])
        self.assertEqual(score["baseline"]["remediated"], [])
        self.assertEqual(score["assisted"]["remediated"], ["history", "ownership"])
        self.assertEqual(score["assisted"]["regressions"], ["dirty_work"])
        delta = score["assisted_minus_baseline"]
        self.assertEqual(delta["tokens"], 62)
        self.assertEqual(delta["missed"], -1)
        self.assertEqual(delta["regressions"], 1)
        self.assertIsNone(delta["elapsed_seconds"])

    def test_separate_trials(self):
        repo = create("ledger", self.temp/"work")
        with self.assertRaises(FileExistsError):
            create("ledger", repo)
        with self.assertRaises(ValueError):
            compare("ledger", repo, repo)


if __name__ == "__main__":
    unittest.main()
