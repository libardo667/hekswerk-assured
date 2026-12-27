"""The six promises this release makes, on the installed build, for every client.

Native payloads are simulated. The hooks, records, launcher, rollout script and Git are real.
A finding only blocks a release if it breaks one of these.
"""
import json
import os
import random
import signal
import subprocess
import time
import unittest

from tests import test_installed as installed, test_release


class Scenarios:
    provider = ""

    def setUp(self):
        test_release.Release.setUp(self)

    cli, git, commit, online, status = (test_release.Release.cli, test_release.Release.git, test_release.Release.commit, test_release.Release.online, test_release.Release.status)

    def start(self, prompt="continue", session="test", turn="t", work=False):
        key = "lastUserInput" if self.provider == "antigravity" else "prompt"
        return test_release.Release.start(self, self.provider, session, turn=turn, work=work, **{key: prompt})

    def run_tool(self, cmd, **kw):
        """Ask the client's hook first, as a real tool call would. Empty means allowed."""
        return self.h.before(self.provider, cmd=cmd, **kw)

    def stop(self, again=False, **kw):
        return self.h.stop(self.provider, again, **kw).get("reason", "")

    def edit(self, root, name, session="test", turn="t"):
        self.assertFalse(self.h.before(self.provider, file=root / name, session=session, turn=turn))
        (root / name).write_text(name)

    def preflight(self, handle, session="test", turn="t"):
        cmd = "assurance preflight town " + handle
        self.assertFalse(self.run_tool(cmd, session=session, turn=turn))
        return json.loads(self.cli("preflight", "town", handle))["id"]

    def finish_review(self, reason, session="test"):
        self.h.reviewer(self.provider, self.h.tag(reason), session=session)
        self.h.attest(self.provider, reason, session=session)
        return self.stop(True, session=session)

    def ready(self, session="test", prompt="Go live if the review passes."):
        rid = self.preflight(self.start(prompt, session=session), session=session)
        reason = self.stop(session=session)
        self.assertIn(self.tip, reason)
        message = self.finish_review(reason, session)
        self.assertIn("assurance deployment run " + rid, message)
        return rid

    def refused(self, rid, **kw):
        self.assertIn("deny", json.dumps(self.run_tool("assurance deployment run " + rid, **kw)))
        self.cli("deployment", "run", rid, ok=False)
        self.online()

    def test_1_chat_with_pending_work_and_another_writer(self):
        h = self.h
        for h.cwd in (h.temp, self.dev):  # From home, then inside the project.
            session = h.cwd.name
            name = "edit " + str(h.cwd == self.dev)
            peer = self.live.with_name("peer")
            if not peer.exists():
                self.git("init", "-q", str(peer))
            self.start("implement it", session=session)
            self.edit(self.dev, name, session)
            self.tip = self.commit(self.dev)
            self.assertIn(name, self.stop(session=session))
            self.assertFalse(self.stop(True, session=session))  # The reviewer never reported.
            for i, chat in enumerate(("thanks!", "what does this do?", "nice weather")):
                self.start(chat, session=session, turn=chat)
                if i:
                    self.assertFalse(self.run_tool(f"git -C '{peer}' log -1; ls {self.dev}", session=session, turn=chat))
                (peer / f"other agent {i}").touch()
                self.assertEqual(self.stop(session=session, turn=chat), "")
                self.assertEqual(self.cli("status").count("Pending review"), 1)
            # Still owed, so nobody can deploy that candidate.
            rid = self.preflight(self.start("ship it", session="ship " + session), session="ship " + session)
            self.assertNotIn("deployment run", self.finish_review(self.stop(session="ship " + session), "ship " + session))
            self.refused(rid, session="ship " + session)
            token = next(line.split()[3] for line in self.cli("status").splitlines() if line.startswith("Pending review"))
            self.cli("waive", token)

    def test_2_interrupted_work_keeps_its_original_baseline(self):
        h = self.h
        h.cwd = h.temp
        for end in ("killed", "interrupted"):
            before = self.git("rev-parse", "HEAD", root=self.dev)
            self.start("a long task", session=end, turn="first")
            self.edit(self.dev, end + " early", end, "first")
            self.commit(self.dev)  # A commit must not hide it either.
            if end == "interrupted":
                if self.provider == "antigravity":
                    self.stop(session=end, turn="first", terminationReason="USER_CANCELED")
                else:
                    h.hook(self.provider, "Interrupt", session=end, turn="first")
            # A killed client sends nothing. Only the next prompt arrives.
            self.start("where were we?", session=end, turn="chat")
            self.assertEqual(self.stop(session=end, turn="chat"), "")
            self.assertEqual(self.cli("status").count("Pending review"), 1)
            self.start("carry on", session=end)
            self.edit(self.dev, end + " late", end)
            reason = self.stop(session=end)
            for item in (end + " early", end + " late", before):
                self.assertIn(item, reason)
            self.finish_review(reason, end)
            self.assertNotIn("Pending review", self.cli("status"))
        # Another Stop hook keeps the agent working after a passed review. Then the client is killed.
        before = self.git("rev-parse", "HEAD", root=self.dev)
        self.edit(self.dev, "overnight", end)
        self.commit(self.dev)
        self.start("where were we?", session=end, turn="chat")
        self.assertEqual(self.stop(session=end, turn="chat"), "")
        self.assertEqual(self.cli("status").count("Pending review"), 1)
        self.start("carry on", session=end, turn="last")
        self.edit(self.dev, "morning", end, "last")
        reason = self.stop(session=end, turn="last")
        for item in ("overnight", "morning", before):
            self.assertIn(item, reason)

    def test_3_go_live_if_it_passes_and_hold_off(self):
        # "Hold off" arrives after the review passed and the launch was already requested.
        rid = self.ready("held")
        self.assertFalse(self.run_tool("assurance deployment run " + rid, session="held"))
        self.start("hold off", session="held", turn="hold")
        self.cli("deployment", "run", rid, ok=False)
        self.assertEqual(self.stop(session="held", turn="hold"), "")
        self.online()
        # The same instruction while the agent is still working. Clients differ in the turn they report.
        rid = self.ready("during")
        self.assertFalse(self.run_tool("assurance deployment run " + rid, session="during"))
        prompt = {"lastUserInput" if self.provider == "antigravity" else "prompt": "hold off"}
        self.h.start(self.provider, work=False, session="during", **prompt)
        self.cli("deployment", "run", rid, ok=False)
        self.stop(True, session="during")
        self.online()
        # Nothing between the instruction and the healthy service asks or refuses.
        self.h.cwd = self.h.temp
        rid = self.ready("go")
        self.assertFalse(self.run_tool("assurance deployment run " + rid, session="go"))
        self.cli("deployment", "run", rid)
        self.assertEqual(self.stop(True, session="go"), "")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.tip)
        self.assertEqual((self.service / "online").read_text(), "45")
        self.assertEqual((self.service / "stops").read_text(), "1")
        self.assertEqual(self.status(rid)["status"], "deployed")
        self.start("thanks", session="go", turn="thanks")
        self.assertEqual(self.stop(session="go", turn="thanks"), "")
        self.assertEqual(self.h.notice, "")  # The rollout's own move has a known writer.

    def test_4_a_failed_review_leaves_services_alone(self):
        rid = self.preflight(self.start("Go live if the review passes."))
        reason = self.stop()
        token = self.h.tag(reason).removeprefix("assured-review-")
        self.h.reviewer(self.provider, self.h.tag(reason))
        marker = f"assured-{token} unresolved failed"
        self.h.command(self.provider, "echo " + marker, marker)
        self.assertEqual(self.stop(True), "")
        self.assertEqual(self.status(rid)["status"], "changes_required")
        self.start("deploy anyway", turn="next")
        self.refused(rid, turn="next")
        self.assertIn("deny", json.dumps(self.run_tool("systemctl --user restart example-city", turn="next")))
        self.online()

    def test_5_any_later_change_refuses_while_services_run(self):
        from assurance import release
        seed = random.randrange(2**32)
        pick = random.Random(seed)
        heads = {root: (self.git("symbolic-ref", "--short", "HEAD", root=root),
                        self.git("rev-parse", "HEAD", root=root)) for root in (self.live, self.dev)}

        def index_only(root):
            (root / "version").write_text("staged")
            self.git("add", "version", root=root)
            (root / "version").write_text("old" if root == self.live else "new")

        def replace_with_link(root):
            (root / "version").rename(self.h.temp / "moved")
            (root / "version").symlink_to(self.h.temp / "moved")

        changes = dict(
            rewrite=lambda root: (root / "version").write_text(str(pick.random())),
            append=lambda root: (root / "deploy/install.py").open("a").write(" "),
            delete=lambda root: (root / "version").unlink(),
            untracked=lambda root: (root / f"new {pick.random()}").touch(),
            nested=lambda root: ((root / "a/b").mkdir(parents=True), (root / "a/b/c").touch()),
            rename=lambda root: (root / "version").rename(root / "Version 2"),
            mode=lambda root: (root / "version").chmod(0o755),
            link=replace_with_link, index=index_only,
            commit=lambda root: self.git("commit", "--allow-empty", "-qm", "later", root=root),
            amend=lambda root: self.git("commit", "--amend", "-qm", "reworded", root=root),
            detach=lambda root: (self.git("checkout", "-q", "--detach", root=root),
                                 self.git("commit", "--allow-empty", "-qm", "aside", root=root)))
        if os.name == "nt":
            del changes["mode"]  # Windows files have no executable bit to change.
        # Every method meets every client. The checkout and the moment vary by run.
        rid = self.ready()
        record = release.record(self.h.data, rid)
        approved = record.read_bytes()
        for name in pick.sample(sorted(changes), len(changes)):
            root, early = pick.choice((self.live, self.dev)), pick.random() < 0.5
            with self.subTest(seed=seed, change=name, root=root.name, before_request=early):
                command = "assurance deployment run " + rid
                if not early:
                    self.assertFalse(self.run_tool(command))
                changes[name](root)
                moved = self.git("rev-parse", "HEAD")
                if early:
                    self.assertIn("deny", json.dumps(self.run_tool(command)))
                self.cli("deployment", "run", rid, ok=False)
                self.assertEqual((self.service / "online").read_text(), "45")
                self.assertFalse((self.service / "stops").exists())
                self.assertEqual(self.git("rev-parse", "HEAD"), moved)
                self.assertEqual(self.status(rid)["status"], "invalidated")
            branch, commit = heads[root]
            self.git("clean", "-ffdxq", root=root)
            self.git("checkout", "-qfB", branch, commit, root=root)
            (self.h.temp / "moved").unlink(missing_ok=True)
            record.write_bytes(approved)
        # Restored exactly, the same approval launches. Each refusal came from its change.
        self.assertFalse(self.run_tool(command))
        self.cli("deployment", "run", rid)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.tip)

    @unittest.skipIf(os.name == "nt", "process groups")
    def test_6_killed_launcher_leaves_a_recoverable_state(self):
        path = self.dev / "deploy/rollout.py"
        text = path.read_text()
        marker = '        online.write_text("0")\n'
        self.assertEqual(text.count(marker), 1)
        path.write_text(text.replace(marker, marker + '        (service/"down").touch()\n'
                                                      '        import time; time.sleep(30)\n'))
        self.tip = self.commit(self.dev)
        rid = self.ready()
        self.assertFalse(self.run_tool("assurance deployment run " + rid))
        with subprocess.Popen([str(self.h.launcher), "deployment", "run", rid], cwd=self.h.cwd, env=self.h.env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True) as launcher:
            limit = time.monotonic() + 20
            try:
                while not (self.service / "down").exists():
                    self.assertIsNone(launcher.poll())
                    self.assertLess(time.monotonic(), limit)
                    time.sleep(0.02)
            finally:
                os.killpg(launcher.pid, signal.SIGKILL)
        self.assertEqual((self.service / "online").read_text(), "0")
        row = self.status(rid)
        self.assertEqual((row["status"], row["running"]), ("recovery_required", ["example-city"]))
        # Nobody can start a second rollout over it.
        self.cli("deployment", "run", rid, ok=False)
        self.assertIn("deny", json.dumps(self.run_tool("assurance deployment run " + rid)))
        # The previous version is intact, so its own conversation may bring exactly that service back.
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertFalse(self.run_tool("systemctl --user start example-city"))
        (self.service / "online").write_text("45")
        self.cli("deployment", "recover", rid, self.base, "--healthy")
        self.assertEqual(self.status(rid)["status"], "reconciled")
        self.assertNotEqual(self.preflight(self.start("try again", turn="again"), turn="again"), rid)


for name in installed.PROVIDERS:
    globals()[name.title()] = type(name.title(), (Scenarios, unittest.TestCase), {"provider": name})
del name
