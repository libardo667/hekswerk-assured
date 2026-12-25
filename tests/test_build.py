"""Reproduce the installed artifact from the exact files submitted for review."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from assurance import antigravity, codex, policy
from assurance.installation import package
from build import source_bundle


class ReviewBundle(unittest.TestCase):
    def test_source_metadata_ignores_host_defaults(self):
        root = Path(__file__).resolve().parents[1]
        original = zipfile.ZipInfo.__init__

        def windows_creator(entry, *args, **kwargs):
            original(entry, *args, **kwargs)
            entry.create_system = 0

        with patch.object(zipfile.ZipInfo, "__init__", windows_creator):
            data = source_bundle(root)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(archive.namelist(), sorted(archive.namelist()))
            self.assertEqual({entry.create_system for entry in archive.infolist()}, {3})

    def test_round_trip(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(io.BytesIO(source_bundle(root))) as archive:
                files = archive.namelist()
                self.assertIn("hekswerk-assured/evaluation/sparse.cjs", files)
                self.assertIn("hekswerk-assured/docs/self-review.md", files)
                self.assertIn("hekswerk-assured/START-HERE.html", files)
                self.assertIn("hekswerk-assured/showcase/trials/replay.py", files)
                for name in ("LICENSE", ".github/dependabot.yml", "CHANGELOG.md",
                             "docs/claude.md", "docs/isolated-review.md", ".gitattributes", ".github/workflows/verify.yml",
                             "showcase/profiles/hekswerk_reviewer.toml",
                             "showcase/profiles/hekswerk_reviewer.md"):
                    self.assertEqual(archive.read("hekswerk-assured/" + name),
                                     (root / name).read_bytes())
                self.assertFalse(any("/dist/" in p or "/.git/" in p for p in files))
                archive.extractall(tmp)
            copy = Path(tmp).resolve() / "hekswerk-assured"
            subprocess.run([sys.executable, "-B", "build.py"], cwd=copy, check=True,
                           stdout=subprocess.PIPE)
            self.assertEqual((copy / "dist/assurance.pyz").read_bytes(), package())
            self.assertEqual(source_bundle(copy), source_bundle(root))
            for name in ("profiles/hooks.json", "profiles/SKILL.md", "trials/private.log"):
                (copy / "showcase" / name).write_text("private")
            self.assertEqual(source_bundle(copy), source_bundle(root))

    def test_runtime_payload(self):
        source = Path(__file__).resolve().parents[1] / "assurance"
        with zipfile.ZipFile(io.BytesIO(package())) as archive:
            expected = {"assurance/" + p.name: p.read_bytes() for p in source.glob("*.py")}
            expected["__main__.py"] = b"from assurance.cli import main\nmain()\n"
            self.assertCountEqual(archive.namelist(), list(expected))
            for name, data in expected.items():
                self.assertEqual(archive.read(name), data)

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
            # The frozen 0.1.5 field profiles predate deferred checkout discovery.
            current = adapter.registration(command)
            events = current["hooks" if name == "codex" else "hekswerk-assured"]
            self.assertEqual(events.pop("PreToolUse")[0]["hooks"][0]["command"], command)
            self.assertEqual(config, current)
            reviewer = examples / Path(adapter.AGENT).name
            self.assertEqual(reviewer.read_text(encoding="utf-8"), adapter.agent(policy.BRIEF))
