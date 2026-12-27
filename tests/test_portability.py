"""Portable command generation checks, not a substitute for an OS matrix."""
from pathlib import Path
import shlex
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from assurance import installation


class Locks(unittest.TestCase):
    def test_a_taken_lock_reads_the_same_on_every_system(self):
        """Windows reports contention as a permission error. Callers wait or step aside only for BlockingIOError."""
        from assurance.storage import locked
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "a.lock"
            with locked(path), self.assertRaises(BlockingIOError), locked(path):
                self.fail("both held the lock")
            with locked(path):
                pass


class Parts(unittest.TestCase):
    def test_every_test_runs_in_exactly_one_part(self):
        from tests.part import pick
        for size in (0, 1, 2, 7, 344):
            for parts in (1, 2, 3, 5):
                dealt = [x for i in range(parts) for x in pick(list(range(size)), i + 1, parts)]
                self.assertEqual(sorted(dealt), list(range(size)))
        for part in (0, 4):
            with self.assertRaises(ValueError):
                pick([1], part, 3)


class Commands(unittest.TestCase):
    def test_posix_word_boundaries(self):
        parts = ["/opt/python 3/bin/python", "-I", "-S", "/Users/Jo's files/assurance.pyz",
                 "--data", "/Users/Jo's files/$HOME", "hook", "codex", "digest"]
        with patch.object(installation, "os", SimpleNamespace(name="posix")):
            self.assertEqual(shlex.split(installation.shell(parts)), parts)

    def test_windows_cmd_paths(self):
        parts = [r"C:\Program Files\Python312\python.exe", "-I", "-S",
                 r"C:\Users\Jo Doe\Local AppData\assurance.pyz", "hook", "antigravity", "digest"]
        with patch.object(installation, "os", SimpleNamespace(name="nt")):
            line = installation.shell(parts)
            self.assertEqual(line, subprocess.list2cmdline(parts))
            self.assertIn('"C:\\Program Files\\Python312\\python.exe"', line)
            for unsafe in ["%USERPROFILE%", "bad!name", "a & b", "a\nb"]:
                with self.assertRaises(ValueError):
                    installation.shell([*parts, unsafe])
