"""The OS-bound integration tests require real namespaces. Never fake confinement."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from assurance import box


class Limits(unittest.TestCase):
    def test_namespace_refusal_propagates(self):
        if sys.platform != "linux":
            self.skipTest("Linux sandbox lifecycle")
        # A terminated sandbox command cannot be treated as a successful observation.
        with patch.object(box, "_command", return_value=["/usr/bin/false"]):
            with self.assertRaisesRegex(ValueError, "no host fallback"):
                box.run({}, "print([1])", [0])

    def test_unavailable_never_uses_an_alternate_runner(self):
        with patch.object(box.sys, "platform", "unsupported"), patch.object(box.subprocess, "Popen") as start:
            with self.assertRaises(ValueError):
                box.run({}, "print([1])", [0])
            start.assert_not_called()

    def test_limits_before_launch(self):
        with patch.object(box.subprocess, "Popen") as start:
            for seconds in (0, 61, True, 1.5):
                with self.assertRaises(ValueError):
                    box.run({}, "print([1])", [0], seconds=seconds)
            for program, inputs in (("x" * 65537, [0]), ("x", ["a" * 2**20]),
                                    ("x", [float("nan")]), ("", [0]), ("x", [])):
                with self.assertRaises(ValueError):
                    box.run({}, program, inputs)
            start.assert_not_called()

    def test_bad_paths_do_not_escape(self):
        with tempfile.TemporaryDirectory() as work:
            for path in ["", "/tmp/file", "../other", "x/../y", "x//file", "./a",
                         ".git/config", "C:/file", "dir\\file", "bad\x00name"]:
                with self.assertRaises(ValueError):
                    box._export(Path(work), {path: b""})
            self.assertEqual(list(Path(work).iterdir()), [])


class RealBox(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("ASSURANCE_REQUIRE_BOX") == "1":
            return
        if sys.platform != "linux" or not box.BWRAP.is_file() or os.geteuid() == 0:
            raise unittest.SkipTest("requires Linux Bubblewrap under a non-root account")
        # Check host support separately so a broken measurement runtime fails loudly.
        probe = subprocess.run([str(box.BWRAP), "--unshare-all", "--unshare-user", "--disable-userns",
                                "--clearenv", "--die-with-parent", "--new-session",
                                "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
                                "--symlink", "usr/lib64", "/lib64", "--", "/usr/bin/true"],
                               timeout=5, capture_output=True)
        if probe.returncode:
            raise unittest.SkipTest("host denies nested Bubblewrap or lacks user namespaces")

    def test_omitted_dependency_changes_downstream_effect(self):
        from assurance import selection, workspace
        files = {"shop/orders.py": b"try:\n    from .rates import factor\nexcept ImportError:\n    factor=2\ndef price(n): return factor*n",
                 "shop/rates.py": b"api_key = 'fictional'\nfactor=3"}
        check = """import json,sys
from shop.orders import price
print(json.dumps([price(n) for n in json.load(sys.stdin)]))"""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / "shop").mkdir()
            for name, data in files.items():
                (root / name).write_bytes(data)
            scope = selection.Selection(root, workspace.snapshot(root, None), ["shop/orders.py"], "price")
            scope.initial()
            self.assertEqual(box.run(files, check, [0,1,2]), [0,3,6])
            self.assertEqual(box.run(scope.export(), check, [0,1,2]), [0,2,4])
            self.assertEqual(scope.missing(), 1)

    def test_measure_selected_program_with_no_environment_or_host_files(self):
        program = """
import json, os, sys, pathlib
from jobs.api import transform
inputs = json.load(sys.stdin)
assert sys.flags.isolated and sys.flags.no_site
assert set(os.environ) <= {"PWD"}
assert os.getcwd() == "/work" and os.listdir(".") == ["jobs"]
assert all(not pathlib.Path(p).exists() for p in ("/home","/etc","/proc","/usr/local","/run"))
print(json.dumps([transform(x) for x in inputs]))
"""
        with patch.dict(os.environ, {"ASSURANCE_SENTINEL": "host-only"}):
            self.assertEqual(box.run({"jobs/api.py": b"def transform(x): return x*2"},
                                     program, ["雪", 9]), ["雪雪", 18])

    def test_writes_are_ephemeral_and_source_is_read_only(self):
        program = """
import sqlite3
from pathlib import Path
try:
    Path("app").write_text("changed")
except OSError:
    pass
else:
    raise RuntimeError("write accepted")
db = sqlite3.connect("/tmp/cache.db")
db.execute("create table records(value)")
db.execute("insert into records values(42)")
db.commit()
db.close()
print([sqlite3.connect("/tmp/cache.db").execute("select value from records").fetchone()[0]])
"""
        self.assertEqual(box.run({"app": b"before"}, program, [0]), [42])
        result = box.run({}, 'import os,json; print(json.dumps([os.path.exists("/tmp/cache.db")]))', [0])
        self.assertEqual(result, [False])

    def test_loopback_is_private(self):
        with socket.socket() as host:
            host.bind(("127.0.0.1", 0))
            host.listen(1)
            program = """
import json, socket, sys
port = json.load(sys.stdin)[0]
# Bind the very same local address. A shared network would report address in use.
with socket.socket() as private:
    private.bind(("127.0.0.1", port))
    private.listen(1)
    with socket.socket() as client:
        client.connect(("127.0.0.1", port))
        with private.accept()[0] as peer:
            peer.sendall(b"ok")
            assert client.recv(2) == b"ok"
        print([private.getsockname()[1]])
"""
            self.assertEqual(box.run({}, program, [host.getsockname()[1]]), [host.getsockname()[1]])

    def test_limits_and_process_restrictions(self):
        program = """
import socket, resource, json, os
assert resource.getrlimit(resource.RLIMIT_AS) == (256 << 20,)*2
assert resource.getrlimit(resource.RLIMIT_FSIZE) == (8 << 20,)*2
assert resource.getrlimit(resource.RLIMIT_NOFILE) == (64,)*2
assert resource.getrlimit(resource.RLIMIT_NPROC) == (0,0)
for call in (lambda: socket.socket(socket.AF_UNIX), os.fork,
             lambda: os.execv("/usr/bin/python3", ["python3", "-V"])):
    try:
        call()
    except PermissionError:
        continue
    raise RuntimeError("expected permission denial")
print(json.dumps([True]))
"""
        self.assertEqual(box.run({}, program, [0]), [True])

    def test_invalid_result_never_counts(self):
        for result in ('[1,2]', '[]', '{}', '[1.5]', '[null]', '[NaN]', '[[1]]', '[1] [1]'):
            with self.subTest(result=result), self.assertRaises(ValueError):
                box.run({}, f"print({result!r})", [0])
        for program in ("print([1]); raise SystemExit(1)", "print('x'*65537)"):
            with self.assertRaises(ValueError):
                box.run({}, program, [0])

    def test_timeout_even_with_early_success(self):
        with self.assertRaisesRegex(ValueError, "timed out"):
            box.run({}, "import time; print([1],flush=True); time.sleep(20)", [0], seconds=1)
