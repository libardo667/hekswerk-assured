"""A disposable service and linked checkouts. Run the installed client, hooks and rollout."""
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

from tests import test_installed as installed


class Release(unittest.TestCase):
    def setUp(self):
        h = self.h = installed.Installed()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.setup_hooks()
        self.live, self.dev = h.temp/"live", h.temp/"candidate"
        self.live.mkdir()
        self.git("init", "-q")
        (self.live/"version").write_text("old")
        (self.live/"deploy").mkdir()
        (self.live/"deploy/install.py").write_text("raise SystemExit(99)")
        self.base = self.commit(self.live)
        self.git("worktree", "add", "-qb", "candidate", str(self.dev))
        (self.dev/"version").write_text("new")
        (self.dev/"deploy/rollout.py").write_bytes(
            (installed.SOURCE/"evaluation/rollout.py").read_bytes())
        self.tip = self.commit(self.dev)
        h.cwd = self.dev
        self.args = ("guard", str(self.live), "--candidate", str(self.dev), "--profile", "town",
                     "--rollout", "deploy/rollout.py", "--script", "deploy/install.py",
                     "--service", "example-city", "--service", "example-hearth")
        self.cli(*self.args)
        self.service = h.temp/"simulated-service"
        self.service.mkdir()
        (self.service/"online").write_text("45")
        h.env["SIMULATED_SERVICE"] = str(self.service)

    def cli(self, *args, **kw):
        return self.h.cli(*args, installed=True, **kw)

    def git(self, *args, root=None):
        return subprocess.check_output(["git", "-c", "user.name=Tester", "-c",
                                        "user.email=t@example.org", *args],
                                       cwd=root or self.live, env=self.h.env, text=True).strip()

    def commit(self, root):
        self.git("add", ".", root=root)
        self.git("commit", "-qm", "snapshot", root=root)
        return self.git("rev-parse", "HEAD", root=root)

    def start(self, p="claude", session="test", **kw):
        msg = self.h.start(p, session=session, **kw)
        return re.search(r"assurance preflight town ([0-9a-f]{64})", json.dumps(msg))[1]

    def prepare(self, handle):
        return json.loads(self.cli("preflight", "town", handle))

    def review(self, p="claude", session="test", paused=None):
        h = self.h
        reason = h.stop(p, session=session).get("reason","")
        self.assertIn(self.base, reason)
        self.assertIn(self.tip, reason)
        if paused:
            self.assertIn(paused, reason)
        h.reviewer(p, h.tag(reason), session=session)
        h.attest(p, reason, session=session)
        msg = h.stop(p, True, session=session).get("reason","")
        self.assertIn("authorization", msg)
        return re.search(r"assurance deployment run ([0-9a-f]{64})", msg)[1]

    def arm(self, rid, p="claude", **kw):
        return self.h.before(p, cmd="assurance deployment run " + rid, **kw)

    def online(self):
        self.assertEqual((self.service/"online").read_text(), "45")
        self.assertFalse((self.service/"stops").exists())
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)

    def test_denied_from_candidate_to_healthy_rollout(self):
        handle = self.start()
        self.assertIn("deny", json.dumps(self.h.before("claude", cmd=
            "git -C $M merge --ff-only candidate && systemctl --user restart example-city")))
        self.online()
        self.prepare(handle)
        rid = self.review()
        self.online()
        self.cli("deployment", "check", rid, ok=False)
        self.cli("deployment", "run", rid, ok=False)
        self.assertFalse(self.arm(rid))
        self.cli("deployment", "run", rid)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.tip)
        self.assertEqual((self.service/"online").read_text(), "45")
        self.assertEqual((self.service/"stops").read_text(), "1")
        self.assertEqual((self.service/"backup").read_text(), "old")
        self.assertIn("deployed", self.cli("deployment", "status"))
        self.assertFalse(self.h.stop("claude", True))
        self.cli("deployment", "run", rid, ok=False)

    def status(self, rid):
        return next(r for r in json.loads(self.cli("deployment","status")) if r["id"] == rid)

    def test_clients_pause_compaction_and_approval_boundary(self):
        h = self.h
        for p in installed.PROVIDERS:
            with self.subTest(p=p):
                h.cwd = self.dev
                old = self.start(p)
                row = self.prepare(old)
                self.assertEqual(row["status"], "review_required")
                self.assertEqual(row["inputs"]["target"], self.tip)
                h.cwd = h.temp
                tag = self.start(p, turn="peer", prompt="more context")
                self.cli("preflight", "town", old, ok=False)
                # Unrelated work leaves the release waiting. The agent then resumes at live.
                answer = h.stop(p, turn="peer")
                self.assertNotIn("reason", answer)
                if p != "antigravity":
                    self.assertIn("release town", h.notice)
                h.cwd = self.live
                tag = self.start(p, turn="t", prompt="same release after compaction")
                rid = self.review(p)
                self.assertEqual(rid, row["id"])
                self.online()
                self.assertIn("ready",self.status(rid)["status"])
                pause = "assured-pause-" + tag[32:48]
                h.command(p, "echo "+pause, pause)
                self.assertEqual(self.status(rid)["status"], "awaiting_user")
                h.cwd = self.dev
                handle = self.start(p, turn="answer", prompt="clarification")
                self.assertTrue(self.arm(rid,p,turn="answer"))
                self.assertEqual(self.prepare(handle)["status"], "ready")
                self.assertFalse(self.arm(rid,p,turn="answer"))
                self.assertFalse(h.stop(p,turn="answer"))
                self.cli("deployment","run",rid,ok=False)
                self.online()

    def test_preflight_invalidates_changed_artifact_and_checkout(self):
        h = self.h
        for case in ("stage","dirty","index","target","live","directory","expired","config"):
            with self.subTest(case=case):
                rid = self.prepare(self.start(session=case))["id"]
                self.review(session=case)
                self.assertFalse(self.arm(rid,session=case))
                path = self.dev/"version"
                if case == "stage":
                    (h.data/"releases/artifacts"/rid/"deploy/rollout.py").write_text("raise SystemExit(0)")
                if case == "dirty":
                    (self.dev/"untracked").touch()
                if case == "index":
                    path.write_text("changed")
                    self.git("add","version",root=self.dev)
                    path.write_text("new")
                if case in ("target","live"):
                    root = self.live if case=="live" else self.dev
                    self.git("commit","--allow-empty","-qm","moved",root=root)
                if case == "directory":
                    self.dev.rename(h.temp/"original")
                    self.dev.mkdir()
                if case == "expired":
                    from assurance import release
                    record = release.record(h.data,rid)
                    item = release.load(record)
                    item["expires"] = 0
                    release.save(record,item,"ready")
                if case == "config":
                    self.cli(*self.args)
                self.cli("deployment","run",rid,ok=False)
                self.assertEqual(self.status(rid)["status"], "invalidated")
                if case == "dirty":
                    (self.dev/"untracked").unlink()
                if case == "index":
                    self.git("restore","--staged","version",root=self.dev)
                if case in ("target","live"):
                    self.git("update-ref","HEAD",self.base if case=="live" else self.tip,root=root)
                if case == "directory":
                    self.dev.rmdir()
                    (h.temp/"original").rename(self.dev)
                self.online()
                self.assertTrue(self.arm(rid, session=case))

    def test_failed_activation_and_reconciliation(self):
        h = self.h
        self.prepare(self.start())
        rid = self.review()
        self.assertTrue(self.arm(rid,session="stranger"))
        self.assertFalse(self.arm(rid))
        (self.service/"fail").touch()
        self.cli("deployment","run",rid,ok=False)
        self.assertEqual(self.status(rid)["status"],"recovery_required")
        self.assertEqual((self.service/"online").read_text(),"45")
        self.assertEqual(self.git("rev-parse","HEAD"), self.base)
        self.cli("deployment","recover",rid,self.tip,"--healthy",ok=False)
        self.assertTrue(self.arm(rid))
        self.cli("deployment","recover",rid,self.base,"--healthy")
        self.assertEqual(self.status(rid)["status"],"reconciled")
        self.assertTrue(self.arm(rid))

    def test_denied_attempts_create_nothing(self):
        """Only assurance preflight starts a release. A refused command must not queue one."""
        h = self.h
        live = str(self.live)
        for p in installed.PROVIDERS:
            for i, (cwd, cmd) in enumerate((
                    (self.dev, "ssh host 'systemctl --user stop example-hearth.service'"),
                    (self.dev, "python3 deploy/install.py"), (h.temp, "python3 candidate/deploy/rollout.py"),
                    (self.live, "systemctl --user restart example-city"),
                    (h.temp, f'git -C "{live}" merge --ff-only candidate'))):
                key = str(i)
                h.cwd = cwd
                handle = self.start(p, session=key, work=False)
                resp = json.dumps(h.before(p, cmd=cmd, session=key))
                self.assertIn("deny", resp)
                self.assertIn("assurance preflight town " + handle, resp)
                self.assertEqual(json.loads(self.cli("deployment", "status")), [])
                self.assertFalse(h.stop(p, session=key).get("reason"))
                self.assertEqual(json.loads(self.cli("deployment", "status")), [])
        # In a live turn the step it names works, and only that starts a release.
        handle = self.start(p, session=key, turn="next")
        self.assertIn(handle, json.dumps(h.before(p, cmd=cmd, session=key, turn="next")))
        self.assertEqual(self.prepare(handle)["status"], "review_required")
        self.assertIn("review_required", json.dumps(h.before(p, cmd=cmd, session=key, turn="next")))
        self.online()

    def test_inspection_is_not_a_deployment(self):
        h = self.h
        for p in installed.PROVIDERS:
            self.start(p, work=False)
            for cmd in ("git diff -- deploy/install.py","sed -n '1,5p' deploy/rollout.py",
                        "systemctl --user status example-hearth","git merge --ff-only branch",
                        "git -C ../live stash list"):
                self.assertFalse(h.before(p,cmd=cmd),cmd)
            self.assertFalse(h.stop(p).get("reason"))
        self.online()

    def test_every_launch_attempt_spends_the_request(self):
        """A busy record, checkout or launcher must not leave a request for a later bare run."""
        from assurance.release import claim_path, record
        from assurance.storage import locked
        self.prepare(self.start())
        rid = self.review()
        path = record(self.h.data, rid)
        for lock in (path.with_suffix(".running"), path.with_suffix(".lock"),
                     claim_path(self.h.data, self.live).with_suffix(".lock")):
            with self.subTest(lock=lock.name):
                self.assertFalse(self.arm(rid))
                with locked(lock):
                    self.cli("deployment", "run", rid, ok=False)
                self.cli("deployment", "run", rid, ok=False)
                self.online()
                self.assertEqual(self.status(rid)["status"], "ready")
        self.assertFalse(self.arm(rid))
        self.cli("deployment", "run", rid)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.tip)

    def test_pause_and_new_prompt_spend_the_request(self):
        for end in ("prompt", "pause"):
            with self.subTest(end=end):
                handle = self.start(session=end)
                self.prepare(handle)
                rid = self.review(session=end)
                self.assertFalse(self.arm(rid, session=end))
                if end == "pause":
                    pause = "assured-pause-" + handle[32:48]
                    self.h.command("claude", "echo " + pause, pause, session=end)
                self.assertEqual(self.prepare(self.start(turn="later", session=end))["status"], "ready")
                self.cli("deployment", "run", rid, ok=False)
                self.online()

    def test_two_reviewed_sessions_one_claim(self):
        from concurrent.futures import ThreadPoolExecutor
        ids = []
        for session in ("alpha","beta"):
            self.prepare(self.start(session=session))
            rid = self.review(session=session)
            self.assertFalse(self.arm(rid,session=session))
            ids.append(rid)
        h = self.h
        def launch(rid):
            return subprocess.run([str(h.launcher),"deployment","run",rid], cwd=h.cwd,env=h.env,
                                  capture_output=True,text=True,timeout=30)
        with ThreadPoolExecutor(2) as pool:
            result = list(pool.map(launch,ids))
        self.assertEqual(sum(r.returncode==0 for r in result),1,result)
        self.assertEqual((self.service/"stops").read_text(),"1")
        self.assertEqual(self.git("rev-parse","HEAD"),self.tip)

    def test_guard_rejects_unrelated_or_nonfastforward(self):
        other = self.h.temp/"other"
        self.git("init","-q",str(other))
        (other/"deploy").mkdir()
        (other/"deploy/rollout.py").touch()
        self.cli(*[str(other) if a==str(self.dev) else a for a in self.args],ok=False)
        self.git("commit","--allow-empty","-qm","diverged")
        handle=self.start()
        self.cli("preflight","town",handle,ok=False)
        self.assertFalse(self.h.stop("claude"))

    def test_live_turn_no_repeat_or_hidden_edits(self):
        h = self.h
        h.cwd = self.live
        self.prepare(self.start())
        rid = self.review()
        self.assertFalse(self.arm(rid))
        self.cli("deployment","run",rid)
        self.assertFalse(h.stop("claude",True))

    def test_interrupted_turn_cannot_spend_ready_release(self):
        h = self.h
        self.prepare(self.start("codex"))
        rid = self.review("codex")
        self.assertFalse(self.arm(rid,"codex"))
        h.hook("codex","Interrupt")
        self.cli("deployment","run",rid,ok=False)
        self.assertEqual(self.status(rid)["status"],"invalidated")
        self.online()

    def test_converted_line_endings_are_refused_before_review(self):
        """Git reports a clean checkout, but its files are not the committed bytes."""
        self.git("config", "core.autocrlf", "true")
        (self.dev/"deploy/rollout.py").unlink()
        self.git("checkout", "-q", "--", "deploy/rollout.py", root=self.dev)
        self.assertIn(b"\r\n", (self.dev/"deploy/rollout.py").read_bytes())
        self.assertEqual(self.git("status", "--porcelain", root=self.dev), "")
        self.assertIn("differ from committed release",
                      self.cli("preflight", "town", self.start(), ok=False))
        self.online()

    def test_check_is_a_second_boundary(self):
        h = self.h
        # The script changes a committed input after launch, before check.
        path = self.dev/"deploy/rollout.py"
        path.write_bytes(b"from pathlib import Path\nimport os\n"
                         b"(Path(os.environ['ASSURANCE_LIVE'])/'version').write_text('drift')\n"
                         + path.read_bytes())
        self.tip = self.commit(self.dev)
        self.prepare(self.start())
        rid = self.review()
        self.assertFalse(self.arm(rid))
        self.cli("deployment","run",rid,ok=False)
        self.online()
        self.assertEqual(self.status(rid)["status"],"invalidated")
        self.assertFalse(list((h.data/"releases/claims").glob("*.json")))

    def test_preflight_resume_before_review_and_missing_evidence(self):
        h = self.h
        handle = self.start("codex")
        rid = self.prepare(handle)["id"]
        pause = "assured-pause-" + handle[32:48]
        h.command("codex","echo "+pause,pause)
        self.assertEqual(self.status(rid)["status"],"awaiting_user")
        self.start("codex",turn="reply")
        self.assertIn(self.tip,h.stop("codex",turn="reply")["reason"])
        self.assertFalse(h.stop("codex",True,turn="reply"))
        self.assertEqual(self.status(rid)["status"],"changes_required")
        self.online()

    def test_dead_launcher_requires_operator_reconciliation(self):
        from assurance import release
        from assurance.storage import atomic, encode, locked
        rid = self.prepare(self.start())["id"]
        self.review()
        record = release.record(self.h.data,rid)
        row = release.load(record)
        row["expires"] = 0  # An expired review cannot remove recovery evidence.
        export = release.stage(self.h.data,row)/"deploy/rollout.py"
        claim = release.claim_path(self.h.data,self.live)
        # Reproduce the durable state on either side of loss of the OS lock.
        with locked(record.with_suffix(".running")):
            release.save(record,row,"deploying")
            atomic(claim,encode(rid))
            self.assertEqual(self.status(rid)["status"],"deploying")
            self.assertTrue(export.is_file())
            self.cli("deployment","recover",rid,self.base,"--healthy",ok=False)
        self.assertEqual(self.status(rid)["status"],"recovery_required")
        self.assertTrue(export.is_file())
        self.assertTrue(self.arm(rid))
        self.cli("deployment","recover",rid,self.base,"--healthy")
        self.assertFalse(claim.exists())
        self.online()

    def test_live_turn_review_additional_edits(self):
        h = self.h
        h.cwd = self.live
        self.prepare(self.start())
        rid = self.review()
        self.assertFalse(self.arm(rid))
        self.cli("deployment","run",rid)
        (self.live/"extra").touch()
        self.assertIn("extra",h.stop("claude",True)["reason"])

    def test_an_edit_after_the_rollout_does_not_clear_earlier_nested_work(self):
        """The turn goes on after the rollout. Its review starts from files that already hold that work."""
        h = self.h
        h.cwd = h.temp
        outer, sub = h.temp / "outer", h.temp / "outer" / "sub"
        for root in (outer, sub):
            self.git("init", "-q", str(root))
            (root / "tracked").touch()

        def write(path):
            h.before("claude", file=path)
            path.write_text("work")
        self.prepare(self.start())
        reason = h.stop("claude")["reason"]
        self.assertIn(self.tip, reason)
        write(sub / "first")
        h.reviewer("claude", h.tag(reason))
        h.attest("claude", reason)
        rid = re.search(r"assurance deployment run ([0-9a-f]{64})", h.stop("claude", True)["reason"])[1]
        self.assertFalse(self.arm(rid))
        self.cli("deployment", "run", rid)
        write(outer / "edit")
        reason = h.stop("claude", True)["reason"]
        self.assertIn("outer/edit", reason)
        self.assertNotIn("outer/sub/first", reason)
        h.reviewer("claude", h.tag(reason))
        h.attest("claude", reason)
        h.stop("claude", True)
        pending = [row for row in self.cli("status").splitlines() if row.startswith("Pending review")]
        self.assertEqual(len(pending), 1, pending)
        self.assertIn("outer/sub", pending[0])

    def test_review_never_moves_to_a_later_commit(self):
        h = self.h
        h.cwd = h.temp  # Neither checkout needs to be in the ordinary delta.
        rid = self.prepare(self.start())["id"]
        reason = h.stop("claude")["reason"]
        h.reviewer("claude", h.tag(reason))
        h.attest("claude", reason)
        self.git("commit","--allow-empty","-qm","peer commit",root=self.dev)
        self.assertFalse(h.stop("claude",True))
        self.assertEqual(self.status(rid)["status"],"invalidated")
        self.online()

    def test_legacy_collision(self):
        h = self.h
        h.cwd = other = h.temp/"legacy"
        self.git("init","-q",str(other))
        (other/"deploy").mkdir()
        (other/"deploy/install.py").touch()
        self.cli("guard",str(other),"--script","deploy/install.py","--command","publish town",
                 "--command","python3 deploy/install.py --worker")
        self.cli(*self.args,"--command","publish town")
        self.start()
        cmd = "python3 deploy/install.py"
        self.assertTrue(h.before("claude",cmd=cmd))
        reason = h.stop("claude").get("reason","")
        self.assertIn("Deployment review", reason)
        self.assertNotIn(self.tip, reason)
        h.reviewer("claude", h.tag(reason))
        h.attest("claude", reason)
        self.assertFalse(h.stop("claude",True))
        self.start(turn="retry")
        for command in (cmd,"publish town",cmd+" --worker"):
            self.assertFalse(h.before("claude",cmd=command,turn="retry"))
        self.assertTrue(h.before("claude",cmd=cmd+" && git -C ~/live pull",turn="retry"))
        self.assertTrue(h.before("claude",cmd="python3 ../live/deploy/install.py",turn="retry"))
        self.assertTrue(h.before("claude",cmd="python3 ../live/deploy/install.py --worker",turn="retry"))
        self.online()

    def paused_change(self, session):
        h = self.h
        handle = self.start(session=session)
        (self.dev/"edited").touch()
        self.tip = self.commit(self.dev)
        if session == "test":
            self.prepare(handle)
        pause = "assured-pause-" + handle[32:48]
        h.command("claude","echo "+pause,pause,session=session)
        h.cwd = self.live

    def test_paused_commit(self):
        old = self.tip
        self.paused_change("test")
        self.start()
        rid = self.review(paused=old)
        self.assertFalse(self.arm(rid))
        self.cli("deployment","run",rid)
        self.assertEqual(self.git("rev-parse","HEAD"), self.tip)

    def test_a_peer_still_working_does_not_block_a_release(self):
        """Its own turn has not ended. The release review covers every commit it made."""
        h = self.h
        self.start(session="peer")
        (self.dev/"edited").touch()
        self.tip = self.commit(self.dev)
        self.assertIn("Pending review", self.cli("status"))
        h.cwd = self.live
        self.prepare(self.start())
        self.assertFalse(self.arm(self.review()))
        self.online()

    def test_only_a_damaged_record_of_its_own_checkouts_blocks_a_release(self):
        folder = self.h.data/"pending"/("0"*64)
        folder.mkdir(parents=True)
        unrelated = folder/("1"*64+".json")
        unrelated.write_text("{")
        self.prepare(self.start())
        rid = self.review()
        self.assertFalse(self.arm(rid))
        from assurance.storage import digest
        own = folder/(digest(str(self.live))+".json")
        own.write_text("{")
        self.assertIn("damaged pending review", self.cli("deployment","run",rid,ok=False))
        self.online()

    def test_peer_review_in_progress_blocks_release(self):
        h = self.h
        self.start(session="peer")
        (self.dev/"edited").touch()
        self.tip = self.commit(self.dev)
        self.assertIn("edited", h.stop("claude",session="peer")["reason"])
        h.cwd = self.live
        rid = self.prepare(self.start())["id"]
        reason = h.stop("claude")["reason"]
        h.reviewer("claude", h.tag(reason))
        h.attest("claude",reason)
        self.assertNotIn("deployment run",h.stop("claude",True).get("reason",""))
        self.assertNotEqual(self.status(rid)["status"],"ready")
        self.assertTrue(self.arm(rid))
        self.online()

    def test_home_release_review_blocks_other_provider_until_resolved(self):
        h = self.h
        h.cwd = h.temp
        peer = self.prepare(self.start("codex",session="peer"))["id"]
        first = h.stop("codex",session="peer")["reason"]
        self.assertIn(self.tip,first)
        h.cwd = self.live
        rid = self.prepare(self.start())["id"]
        reason = h.stop("claude")["reason"]
        h.reviewer("claude", h.tag(reason))
        h.attest("claude",reason)
        self.assertNotIn("deployment run",h.stop("claude",True).get("reason",""))
        self.assertEqual(self.status(rid)["status"],"changes_required")
        self.assertTrue(self.arm(rid))
        h.cwd = h.temp
        h.reviewer("codex",h.tag(first),session="peer")
        h.attest("codex",first,session="peer")
        self.assertIn(peer,h.stop("codex",True,session="peer")["reason"])
        self.assertFalse(self.arm(peer,"codex",session="peer"))
        self.online()

    def test_late_home_preflight_blocks_armed_release(self):
        h = self.h
        self.prepare(self.start())
        rid = self.review()
        self.assertFalse(self.arm(rid))
        h.cwd = h.temp
        peer = self.prepare(self.start("antigravity",session="peer"))["id"]
        h.cwd = self.dev
        self.cli("deployment","run",rid,ok=False)
        self.online()
        self.assertTrue(self.arm(rid))
        h.cwd = h.temp
        self.assertEqual(self.review("antigravity",session="peer"),peer)
        h.cwd = self.dev
        # A refused command cannot silently become runnable after peer review.
        self.cli("deployment","run",rid,ok=False)
        self.online()
        self.assertFalse(self.arm(rid))

    def test_failed_home_review_survives_unsuccessful_restaging(self):
        h = self.h
        self.prepare(self.start())
        rid = self.review()
        h.cwd = h.temp
        peer = self.prepare(self.start("codex",session="peer"))["id"]
        reason = h.stop("codex",session="peer")["reason"]
        tag = h.tag(reason)
        h.reviewer("codex",tag,session="peer")
        marker = tag.replace("assured-review-","assured-")+" unresolved failed"
        h.command("codex","echo "+marker,marker,session="peer")
        h.stop("codex",True,session="peer")
        self.assertEqual(self.status(peer)["status"],"changes_required")
        h.cwd = self.dev
        self.assertTrue(self.arm(rid))
        h.cwd = h.temp
        handle = self.start("codex",session="peer",turn="retry")
        (self.dev/"untracked").touch()
        self.cli("preflight","town",handle,ok=False)
        (self.dev/"untracked").unlink()
        h.cwd = self.dev
        self.assertTrue(self.arm(rid))
        h.cwd = h.temp
        retry = self.prepare(self.start("codex",session="peer"))["id"]
        self.assertEqual(self.review("codex",session="peer"),retry)
        h.cwd = self.dev
        self.assertFalse(self.arm(rid))
        self.online()

    def test_pending_status_does_not_read_exports_and_expiry_reclaims_only_idle_exports(self):
        from assurance import release, workspace
        import contextlib, io, os
        from types import SimpleNamespace
        from unittest.mock import patch
        h = self.h
        h.cwd = h.temp
        rows = [self.prepare(self.start(session=str(i))) for i in range(3)]
        exports = [release.stage(h.data,r) for r in rows]
        with patch.dict(os.environ,h.env), patch.object(workspace,"content",wraps=workspace.content) as reads:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                release.command(h.data,SimpleNamespace(action="deployment",operation="status"))
            self.assertEqual(len(json.loads(out.getvalue())),3)
            self.assertEqual(reads.call_count,0)
        for idx,status in enumerate(("review_required","awaiting_user")):
            path = release.record(h.data,rows[idx]["id"])
            row = release.load(path)
            row["created"] -= release.VALID+1
            release.save(path,row,status)
        states = {r["id"]:r["status"] for r in json.loads(self.cli("deployment","status"))}
        self.assertEqual([states[r["id"]] for r in rows],["invalidated","invalidated","review_required"])
        self.assertEqual([p.exists() for p in exports],[False,False,True])
        (exports[-1]/"version").write_text("stale")
        self.assertFalse(h.stop("claude",session="2"))
        self.assertEqual(self.status(rows[-1]["id"])["status"],"invalidated")
        self.online()

    def test_preflight_bounds_staging_and_reclaims_expired_capacity(self):
        from assurance import release
        import os
        from unittest.mock import patch
        h = self.h
        first = self.prepare(self.start(session="old"))
        export = release.stage(h.data,first)
        size = sum(p.stat().st_size for p in export.rglob("*") if p.is_file())
        handle = self.start(session="new")
        # A second identical export would exceed this budget by one byte.
        with patch.dict(os.environ,h.env), patch.object(release,"MAX_STAGED_BYTES",2*size-1):
            with self.assertRaisesRegex(ValueError,"staging limit"):
                release.prepare(h.data,handle,"town")
            self.assertEqual(list(export.parent.iterdir()),[export])
            self.assertEqual((export/"version").read_text(),"new")
            path = release.record(h.data,first["id"])
            prior = release.load(path)
            prior["created"] -= release.VALID+1
            release.save(path,prior,"review_required")
            fresh = release.prepare(h.data,handle,"town")
            self.assertEqual(list(export.parent.iterdir()),[release.stage(h.data,fresh)])
            self.assertEqual(release.load(path)["status"],"invalidated")
            fresh["created"] -= release.VALID+1
            release.save(release.record(h.data,handle),fresh,"review_required")
            renewed = release.prepare(h.data,handle,"town")
            self.assertNotEqual(renewed["id"],fresh["id"])
            self.assertEqual(list(export.parent.iterdir()),[release.stage(h.data,renewed)])
        self.online()

    def test_peer_pending(self):
        self.paused_change("peer")
        rid = self.prepare(self.start())["id"]
        h = self.h
        reason = h.stop("claude")["reason"]
        h.reviewer("claude", h.tag(reason))
        h.attest("claude",reason)
        self.assertNotIn("deployment run",h.stop("claude",True).get("reason",""))
        self.assertNotEqual(self.status(rid)["status"],"ready")
        self.assertTrue(self.arm(rid))
        self.assertEqual(len(list((h.data/"pending").glob("*/*.json"))),1)
        self.online()

    @unittest.skipIf(sys.platform=="win32","POSIX launcher exec")
    def test_orphan_check(self):
        import time
        h = self.h
        path = self.dev/"deploy/rollout.py"
        path.write_text("from pathlib import Path\nimport time,os\n"
                        "d = Path(os.environ['SIMULATED_SERVICE'])\n"
                        "(d/'waiting').touch()\n"
                        "limit=time.monotonic()+15\n"
                        "while not (d/'continue').exists():\n"
                        "    if time.monotonic()>limit: raise SystemExit(90)\n"
                        "    time.sleep(.02)\n" + path.read_text())
        self.tip = self.commit(self.dev)
        self.prepare(self.start())
        rid = self.review()
        self.assertFalse(self.arm(rid))
        with subprocess.Popen([str(h.launcher),"deployment","run",rid], cwd=h.cwd,env=h.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as parent:
            try:
                limit = time.monotonic()+15
                while not (self.service/"waiting").exists():
                    self.assertIsNone(parent.poll())
                    self.assertLess(time.monotonic(),limit)
                    time.sleep(.02)
            finally:
                if parent.poll() is None:
                    parent.kill()
                parent.wait(timeout=10)
                (self.service/"continue").touch()
                parent.communicate(timeout=25)  # Child inherits the pipes. Wait for EOF.
        self.online()
        self.assertEqual(self.status(rid)["status"],"recovery_required")

    def test_restore_service(self):
        h = self.h
        (self.service/"crash").touch()
        self.prepare(self.start())
        rid = self.review()
        self.assertFalse(self.arm(rid))
        self.cli("deployment","run",rid,ok=False)
        self.assertEqual(self.status(rid)["status"],"recovery_required")
        self.assertEqual((self.service/"online").read_text(),"0")
        start = "systemctl --user start example-city"
        self.start(session="other")
        self.assertTrue(h.before("claude",cmd=start,session="other"))
        for cmd in (start+" && echo ok", start.replace("start","restart"),
                    start.replace("city","hearth"), "ssh host '"+start+"'"):
            self.assertTrue(h.before("claude",cmd=cmd))
        def restore():
            if not h.before("claude",cmd=start):
                (self.service/"online").write_text(self.git("rev-parse","HEAD"))
            return (self.service/"online").read_text()
        (self.live/"version").write_text("dirty")
        self.assertEqual(restore(),"0")
        (self.live/"version").write_text("old")
        self.assertEqual(restore(),self.base)
        self.git("merge","--ff-only",self.tip)
        (self.service/"online").write_text("0")
        self.assertEqual(restore(),"0")
        self.assertEqual(self.status(rid)["status"],"recovery_required")
