"""Portable command generation checks, not a substitute for an OS matrix."""
import shlex
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from assurance import installation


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
