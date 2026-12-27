"""Portable command generation checks, not a substitute for an OS matrix."""
from pathlib import Path
import shlex
import subprocess
import sys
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


class Records(unittest.TestCase):
    def test_a_reader_never_makes_a_writer_fail(self):
        """Hooks of one session overlap. On Windows an open file cannot be replaced or deleted."""
        from assurance.storage import atomic, encode, read, remove
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "record"
            program = ("import sys, time\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[2])\n"
                       "from assurance.storage import read\nend = time.monotonic() + 2\n"
                       "print('ready', flush=True)\n"
                       "while time.monotonic() < end: assert read(Path(sys.argv[1]), 0) in range(10**6)\n")
            root = str(Path(__file__).resolve().parents[1])
            readers = [subprocess.Popen([sys.executable, "-B", "-c", program, str(path), root],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
            for reader in readers:
                reader.stdout.readline()
            count = 0
            while any(reader.poll() is None for reader in readers):
                count += 1
                atomic(path, encode(count))
                self.assertEqual(read(path), count)
                if count % 5 == 0:
                    remove(path)
            for reader in readers:
                self.assertEqual((reader.communicate()[1], reader.returncode), ("", 0))
            self.assertGreater(count, 5)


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
