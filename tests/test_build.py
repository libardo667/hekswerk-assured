"""Reproduce the installed artifact from the exact files submitted for review."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from assurance import antigravity, codex, policy
from assurance.installation import package
from build import source_bundle


class ReviewBundle(unittest.TestCase):
    def test_round_trip(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(io.BytesIO(source_bundle(root))) as archive:
                files = archive.namelist()
                self.assertIn("hekswerk-assured/evaluation/sparse.cjs", files)
                self.assertIn("hekswerk-assured/docs/self-review.md", files)
                self.assertIn("hekswerk-assured/START-HERE.html", files)
                self.assertIn("hekswerk-assured/showcase/trials/replay.py", files)
                self.assertFalse(any("/dist/" in p or "/.git/" in p for p in files))
                archive.extractall(tmp)
            copy = Path(tmp) / "hekswerk-assured"
            subprocess.run([sys.executable, "-B", "build.py"], cwd=copy, check=True,
                           stdout=subprocess.PIPE)
            self.assertEqual((copy / "dist/assurance.pyz").read_bytes(), package())
            self.assertEqual(source_bundle(copy), source_bundle(root))
            for name in ("profiles/hooks.json", "profiles/SKILL.md", "trials/private.log"):
                (copy / "showcase" / name).write_text("private")
            self.assertEqual(source_bundle(copy), source_bundle(root))

    def test_example_profiles(self):
        examples = Path(__file__).resolve().parents[1] / "showcase/profiles"
        for name, adapter in (("codex", codex), ("antigravity", antigravity)):
            config = json.loads((examples / f"{name}.hooks.json").read_text(encoding="utf-8"))
            if name == "antigravity":
                guard = config.pop("post-compaction-scope-guard")
                self.assertTrue(guard["enabled"])
                self.assertIn("post_compaction_guard.py", guard["PreInvocation"][0]["command"])
            command = ("/example/bin/python3 -I -S /example/data/assurance.pyz "
                       f"--data /example/data hook {name} 997b4590780f0368")
            self.assertEqual(config, adapter.registration(command))
            reviewer = examples / Path(adapter.AGENT).name
            self.assertEqual(reviewer.read_text(encoding="utf-8"), adapter.agent(policy.BRIEF))
