"""No live clients. The kernel test uses only fresh Python children when enabled."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from tests import test_installed as installed
from assurance.storage import read

LINUX = sys.platform.startswith("linux")


@unittest.skipUnless(LINUX and Path("/usr/bin/strace").is_file(), "Linux with strace")
class ProcessTurns(unittest.TestCase):
    def setUp(self):
        h = self.h = installed.Installed()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.setup_hooks()
        self.project = h.temp / "work"
        self.other = h.temp / "outside"
        for root in (self.project, self.other):
            subprocess.run(["git", "init", "-q", str(root)], env=h.env, check=True)
        self.file = self.project / "app"
        self.file.write_bytes(b"old")
        h.cli("observe", str(self.project), "--trace", installed=True)

    def start(self, session, provider="codex", **more):
        output = json.dumps(self.h.start(provider, session=session, **more))
        token = re.search(r"assurance trace ([a-f0-9]{24}) -- ", output)
        self.assertIsNotNone(token, output)
        return token[1]

    def test_same_session_contention_preserves_one_execution_and_receipt(self):
        import fcntl
        from assurance import process

        h = self.h
        flock = fcntl.flock
        for phase in ("launch", "receipt"):
            with self.subTest(phase=phase):
                tag = self.start(phase)
                command = f"assurance trace {tag} -- python3 worker.py"
                h.before("codex", cmd=command, session=phase)
                book = read(process.file(h.data, tag))
                lock = h.data / "sessions" / (book["session"] + ".lock")
                before = self.file.read_bytes()
                with lock.open("a+b") as sibling:
                    def contend(fd, op):
                        try:
                            return flock(fd, op)
                        except BlockingIOError:
                            # The parallel hook releases the real lock after one collision.
                            flock(sibling, fcntl.LOCK_UN)
                            raise

                    def worker(argv, roots):
                        with self.file.open("ab") as out:
                            out.write(b"!")
                        if phase == "receipt":
                            flock(sibling, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        return 0, {self.file: time.time_ns()}

                    if phase == "launch":
                        flock(sibling, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    with (chdir(h.temp), patch.dict(os.environ, h.env),
                          patch.object(fcntl, "flock", contend), patch.object(process, "collect", worker),
                          patch("builtins.print") as output):
                        self.assertEqual(process.run(h.data, tag, ["python3", "worker.py"]), 0)
                    self.assertEqual(self.file.read_bytes(), before + b"!")
                    h.command("codex", command, output.call_args.args[0], phase)
                    self.assertIn("process write", h.stop("codex", session=phase)["reason"])

    def test_denied_or_stale_pretool_does_not_run(self):
        h = self.h
        token = self.start("A")
        args = ["trace", token, "--", "python3", "never.py"]
        (h.temp / "never.py").write_text("open('ran','w').close()")
        h.cli(*args, installed=True, ok=False)
        h.before("codex", cmd=shlex.join(["assurance", *args]), session="B")
        h.cli(*args, installed=True, ok=False)
        h.before("codex", cmd=shlex.join(["assurance", *args]), session="A")
        h.cli(*args[:-1], "wrong.py", installed=True, ok=False)
        h.hook("codex","Interrupt",session="A")
        h.cli(*args, installed=True, ok=False)
        self.assertFalse((h.temp / "ran").exists())

    def test_cross_session_wrong_command_replay_and_new_turn(self):
        from assurance import process
        h = self.h
        token = self.start("A")
        other = self.start("B")
        self.assertNotEqual(token, other)
        cmd = f"assurance trace {token} -- python3 worker.py"
        h.before("codex", cmd=cmd, session="A")
        h.before("codex", cmd=cmd.replace(token, other), session="B")
        self.file.write_bytes(b"changed")
        with chdir(h.temp), patch.dict(os.environ, h.env), patch.object(process, "collect", return_value=(0,{self.file: time.time_ns()})):
            with patch("builtins.print") as output:
                self.assertEqual(process.run(h.data, token, ["python3", "worker.py"]), 0)
                receipt = output.call_args.args[0]
            with self.assertRaises(ValueError):
                process.run(h.data, token, ["python3", "worker.py"])
        h.command("codex", cmd.replace(token, other), receipt, "B")
        h.command("codex", cmd+" changed", receipt, "A")
        h.command("codex", cmd, receipt+"\n"+receipt, "A")
        journal = h.data / "edit-requests.json"
        self.assertFalse(journal.exists())
        h.command("codex", cmd, receipt, "A")
        once = read(journal)
        h.command("codex", cmd, receipt, "A")
        self.assertEqual(once, read(journal))
        self.assertEqual(len(once["rows"]), 1)
        self.assertIn("process write", h.stop("codex",session="A")["reason"])
        self.assertIn("another turn", h.stop("codex",session="B")["reason"])
        self.start("A", turn="renewed")
        h.hook("codex", "PostToolUse", tool_name="Bash", tool_input={"command":cmd},
               tool_response=receipt, session="A", turn="renewed")
        self.file.write_bytes(b"unexplained")
        self.assertIn("unattributed", h.stop("codex",session="A",turn="renewed")["reason"])

    def test_project_turn_identity_and_missing_receipt(self):
        from assurance import process
        h = self.h
        h.cwd = self.project
        who = "private-session"
        token = self.start(who,"antigravity")
        cmd = f"assurance trace {token} -- python3 worker.py"
        h.before("antigravity", cmd=cmd, session=who)
        with patch.dict(os.environ,h.env), patch.object(process, "collect") as collect:
            with chdir(self.other), self.assertRaises(ValueError):
                process.run(h.data, token, ["python3","worker.py"])
            collect.assert_not_called()
            collect.return_value = (0, {self.file: time.time_ns()})
            with chdir(self.project), patch("builtins.print") as output:
                process.run(h.data, token, ["python3","worker.py"])
                receipt = output.call_args.args[0]
        self.file.write_bytes(b"written")
        h.command("antigravity", cmd, "truncated", who)
        reason = h.stop("antigravity",session=who)["reason"]
        self.assertIn("unattributed",reason)
        self.assertFalse(list((h.data/"sessions").glob("*.trace")))
        second = self.start(who,"antigravity",lastUserInput="new task")
        self.assertNotEqual(token,second)
        cmd = cmd.replace(token, second)
        h.before("antigravity", cmd=cmd, session=who)
        h.command("antigravity", cmd, receipt, who)
        self.assertFalse((h.data/"edit-requests.json").exists())
        with chdir(self.project), patch.dict(os.environ,h.env), patch("builtins.print") as output, patch.object(
                process, "collect", return_value=(0,{self.file:time.time_ns()})):
            process.run(h.data, second, ["python3","worker.py"])
            receipt = output.call_args.args[0]
        h.command("antigravity", cmd, receipt, who)
        self.file.write_bytes(b"second")
        reason = h.stop("antigravity",session=who)["reason"]
        session = re.search(r"process write, session ([0-9a-f]{12})",reason)[1]
        status = h.cli("status",installed=True)
        self.assertIn("session " + session, status)
        self.assertNotIn(who, status + reason)
        self.assertNotIn(second, status + reason)

    def test_revocation_disarms_pending_launch(self):
        h = self.h
        handle = self.start("A")
        h.before("codex", cmd=f"assurance trace {handle} -- python3 never.py",session="A")
        self.assertTrue(list((h.data/"sessions").glob("*.trace")))
        h.cli("observe", str(self.project),installed=True)
        self.assertFalse(list((h.data/"sessions").glob("*.trace")))
        h.cli("trace",handle,"--","python3","never.py",installed=True,ok=False)
        self.assertNotIn("assurance trace ",json.dumps(h.start("codex",session="B")))

    @unittest.skipUnless(os.environ.get("ASSURANCE_TRACE_TEST") == "1", "opt-in Linux child tracing")
    def test_simultaneous_trees_and_outside_writer(self):
        h = self.h
        # Hidden paths, a shared append and a grandchild. Both clients use the same host cwd.
        (h.temp / "worker.py").write_text("""
from pathlib import Path
import sys, time
name = sys.argv[1]
Path(name+'.waiting').touch()
start = time.monotonic()
while not all(Path(x+'.waiting').exists() for x in ('A','B','observer')):
    if time.monotonic() - start > 10: raise TimeoutError
    time.sleep(.02)
for root, leaf in [('work',name), ('work','shared'), ('outside',name)]:
    with (Path(root)/leaf).open('ab') as out: out.write(b'private-data')
""")
        (h.temp / "parent.py").write_text("""
import os,subprocess,sys
subprocess.run([sys.executable,'-I','-B','worker.py',os.environ['FIXTURE_ROLE']],check=True)
""")
        tokens = {x:self.start(x, "claude") for x in "AB"}
        def run(x):
            args = ["trace", tokens[x], "--", "python3", "parent.py"]
            command = shlex.join(["assurance", *args])
            h.before("claude", cmd=command, session=x)
            # Same executable, argv and cwd. Only the fixture uses FIXTURE_ROLE.
            output = subprocess.run([h.launcher, *args], env=h.env | {"FIXTURE_ROLE":x},
                                    cwd=h.cwd, capture_output=True, text=True, timeout=16, check=True)
            return command, output.stdout
        with ThreadPoolExecutor(2) as pool:
            jobs = {x:pool.submit(run,x) for x in "AB"}
            deadline = time.monotonic() + 8
            while not all((h.temp / (x + ".waiting")).exists() for x in "AB"):
                if time.monotonic() >= deadline:
                    self.fail("workers did not reach the barrier")
                time.sleep(.02)
            self.start("observer", "antigravity")
            (h.temp / "observer.waiting").touch()
            subprocess.run([sys.executable, "-I", "-c", "open('work/external','w').write('outside')"],
                           cwd=h.temp,env=h.env,check=True)
            for x in "BA":
                cmd,result = jobs[x].result()
                h.command("claude", cmd, result, x)
        self.assertEqual((self.project/"shared").read_bytes(), b"private-data"*2)
        aliases = {}
        for x in ("observer","A","B"):
            reason = h.stop("antigravity" if x=="observer" else "claude",session=x)["reason"]
            names = json.loads(next(l.split("concurrent) ",1)[1] for l in reason.splitlines()
                                    if l.startswith("Delta from ")))
            lines = {names[int(i)-1]:row for i,row in re.findall(r"(?m)^(\d+)\. (.+)$",reason)}
            self.assertEqual(lines["work/external"], "unattributed")
            self.assertNotIn("outside/", reason)
            self.assertIn("Read-only review", reason)
            self.assertEqual(lines["work/shared"].count("process write"),2)
            for worker in "AB":
                label = lines["work/"+worker]
                self.assertIn("this turn" if worker==x else "another turn",label)
                who = re.search(r"session ([0-9a-f]{12})",label)[1]
                self.assertEqual(aliases.setdefault(worker,who),who)
                self.assertIn(who,lines["work/shared"])
        self.assertNotEqual(aliases["A"],aliases["B"])
        records = (h.data/"edit-requests.json").read_bytes()
        self.assertEqual(len(json.loads(records)["rows"]),4)
        for word in (b"private-data",b"parent.py",b"shared"):
            self.assertNotIn(word,records)

    @unittest.skipUnless(os.environ.get("ASSURANCE_TRACE_TEST") == "1", "opt-in Linux child tracing")
    def test_receipts_focus_disjoint_reviews_and_preserve_peer_work(self):
        h = self.h
        h.cli("observe", str(self.other), "--trace", installed=True)
        (h.temp/"write.py").write_text("""
import subprocess,sys,os
subprocess.run([sys.executable,'-I','-c',
    'import os,pathlib; (pathlib.Path(os.environ["TARGET"])/"file").write_text("value")'],check=True)
""")
        agents = {"codex":"work","claude":"outside"}
        commands = {}
        for provider in agents:
            token = self.start("test", provider)
            commands[provider] = f"assurance trace {token} -- python3 write.py"
            h.before(provider,cmd=commands[provider])
        def run(provider):
            return subprocess.check_output([h.launcher,*commands[provider].split()[1:]],
                    env=dict(h.env,TARGET=agents[provider]),cwd=h.cwd,text=True,timeout=20)
        with ThreadPoolExecutor(2) as pool:
            jobs = {p:pool.submit(run,p) for p in agents}
            for p in agents:
                h.command(p,commands[p],jobs[p].result())
        messages = {}
        for p,root in agents.items():
            messages[p] = reason = h.stop(p)["reason"]
            self.assertIn(root+"/file",reason)
            self.assertIn("process write",reason)
            self.assertNotIn(("work" if p=="claude" else "outside")+"/file",reason)
            self.assertIn("Read-only",reason)
        (self.other/"file").write_text("later")
        for p in agents:
            reason = messages[p]
            h.reviewer(p,h.tag(reason))
            h.attest(p,reason)
            self.assertFalse(h.stop(p,True))
        status = h.cli("status",installed=True)
        self.assertRegex(status,r"codex [a-f0-9]+ review_reported")
        self.assertRegex(status,r"claude [a-f0-9]+ ownership_uncertain")
        self.assertRegex(status,r'Pending review codex .*workspace "outside"')
