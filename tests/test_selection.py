import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from assurance import selection, workspace
from assurance.storage import digest
from tests.test_workspace import git


class SelectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "workspace"
        self.root.mkdir()
        self.git = shutil.which("git")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        return path

    def choose(self, changed, request=""):
        state = workspace.snapshot(self.root, self.git)
        return selection.Selection(self.root, state, changed, request, executable=self.git)

    def test_select_then_request(self):
        self.write("pkg/pay.py", 'def rebate(n):\n    return n  # author says success\n')
        self.write("call.py", "print(rebate(2))\n")
        self.write("app.ts", 'import {x} from "./pay";\n')
        self.write("notes.md", "Cashback schedule")
        self.write("other.py", "raise RuntimeError('never execute this')")
        scope = self.choose(["pkg/pay.py"], "change cashback schedule")
        files = scope.initial()
        self.assertEqual(list(files), ["pkg/pay.py", "app.ts", "call.py", "notes.md"])
        self.assertNotIn("author", files["pkg/pay.py"])
        entries = scope.log[0]["entries"]
        self.assertEqual([r["category"] for r in entries], ["changed", "caller", "caller", "keyword"])
        self.assertEqual(entries[0]["view"], "masked")
        self.assertEqual(entries[0]["shown"], digest(files["pkg/pay.py"]))
        self.assertNotIn("other.py", scope.export())
        extra = scope.more(["other.py", "pkg/pay.py"], "confirm public contract")
        self.assertIn("author says success", extra["pkg/pay.py"])
        self.assertIn("never execute this", extra["other.py"])
        self.assertEqual(scope.log[1]["entries"][1]["view"], "raw")
        for path, data in scope.export().items():
            self.assertEqual(data, (self.root / path).read_bytes())
        log = json.dumps(scope.log)
        for word in ("author", "never execute", "pay.py", "confirm public", "schedule"):
            self.assertNotIn(word, log)
        self.assertEqual(scope.log[1]["reason"], digest("confirm public contract"))

    def test_git_staged_unstaged_untracked_and_deleted(self):
        git(self.root, "init")
        self.write("src/mod.py", "a = 1")
        self.write("old.py", "b = 1")
        git(self.root, "add", ".")
        (self.root / "old.py").unlink()
        self.write("src/mod.py", "a = 3")
        self.write("client.py", "import old")
        scope = self.choose(["old.py", "src/mod.py"])
        self.assertEqual(scope.initial(), {"src/mod.py": "a = 3", "client.py": "import old"})
        self.assertIn("denied", scope.log[0]["entries"][0])
        self.assertNotIn("old.py", scope.export())
        scope = self.choose(["src/mod.py"])
        git(self.root, "add", "src/mod.py")
        # Worktree bytes still match. A fresh index compared with the
        # earlier snapshot cannot authorize a different staged entry.
        changed = selection.Selection(self.root, {"files": scope.files}, ["src/mod.py"], "")
        self.assertNotIn("src/mod.py", changed.initial())

    def test_stale_selection_never_rereads_on_export(self):
        path = self.write("motion.py", "mode=3")
        scope = self.choose(["motion.py"])
        self.assertEqual(scope.initial()["motion.py"], "mode=3")
        path.write_bytes(b"mode=4")
        self.assertEqual(scope.more(["motion.py"], "recheck"), {})
        self.assertEqual(scope.export(), {"motion.py": b"mode=3"})
        other = self.choose(["motion.py"])
        path.write_bytes(b"mode=5")
        self.assertEqual(other.initial(), {})

    def test_denials_are_logged_even_for_malformed_requests(self):
        risky = {".env": "setting", "credentials.json": "{}",
                 "auth.pem": "secret", "unsafe.py": "api_key = 'fictional'",
                 "assets/blob": b"\x00png", "data": b"\xff", "leaf": "-----BEGIN PRIVATE KEY-----",
                 "big": b"x" * (selection.FILE_BYTES + 1)}
        for name, body in risky.items():
            self.write(name, body)
        scope = self.choose(list(risky))
        self.assertEqual(scope.initial(), {})
        self.assertEqual(scope.more(list(risky), "review"), {})
        self.assertEqual(scope.more(["/tmp/x", "../file", "missing", "a\\b", "C:/x", [], None], "why"), {})
        self.assertEqual(scope.more(["file"], ""), {})
        self.assertEqual(scope.more(["file"] * 9, "check"), {})
        self.assertEqual(len(scope.log), 5)
        for event in scope.log:
            self.assertTrue("denied" in event or all("denied" in e for e in event["entries"]))
        self.assertEqual(scope.export(), {})

    def test_symlink_swap_and_unlisted_files(self):
        path = self.write("src/a", "hello")
        scope = self.choose(["src/a"])
        outside = self.root.parent / "outside"
        path.parent.rename(outside)
        try:
            path.parent.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        self.assertEqual(scope.initial(), {})
        self.write("unlisted", "hello")
        self.assertEqual(scope.more(["src/a", "unlisted"], "verify"), {})
        self.assertEqual(scope.export(), {})

    def test_mask_and_raw_export(self):
        js = 'let url="https://example"; /* avoid */ // intent\n'
        py = 'a = "# text" # intent\n'
        self.write("index.js", js)
        self.write("version.py", py)
        scope = self.choose(["index.js", "version.py"])
        view = scope.initial()
        self.assertIn("https://example", view["index.js"])
        self.assertIn("# text", view["version.py"])
        for text in view.values():
            self.assertNotIn("intent", text)
        self.assertEqual(scope.export()["index.js"], js.encode())
        uncertain = 'const v = /x/.test(s); // ambiguous'
        self.assertEqual(selection.mask("index.ts", uncertain), uncertain)

    def test_budget_and_priority(self):
        self.write("compute.py", "def score(): pass")
        self.write("consumer.py", "score()")
        self.write("topic", "algorithm")
        scope = self.choose(["compute.py"], "algorithm")
        with patch.object(selection, "INITIAL_BYTES", 48):
            self.assertEqual(list(scope.initial()), ["compute.py", "consumer.py"])
        with patch.object(selection, "TOTAL_BYTES", 55):
            self.assertEqual(scope.more(["topic"], "documentation"), {})
        self.assertEqual(scope.log[-1]["entries"][0]["denied"], "budget")
        self.assertNotIn("topic", scope.export())

    def test_usage_example_does_not_outrank_real_callers(self):
        self.write("pkg/catalog.js", "exports.ship = items => items.length")
        self.write("pkg/caller.js", "const {ship} = require('./catalog'); ship(items)")
        self.write("other.cjs", "module.exports = xs => ship(xs)")
        self.write("README.md", "Use catalog by calling ship(items).")
        scope = self.choose(["pkg/catalog.js"], "catalog")
        self.assertEqual(list(scope.initial()), ["pkg/catalog.js", "pkg/caller.js", "other.cjs", "README.md"])
        self.assertEqual(scope.log[0]["entries"][-1]["category"], "keyword")
