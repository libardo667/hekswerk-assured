"""Drive registered hooks, including pauses across home/project boundaries."""
import json
from pathlib import Path
import re
import subprocess
import unittest

from tests import test_installed as installed


class Continuity(unittest.TestCase):
    def setUp(self):
        h = self.h = installed.Installed()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.setup_hooks()
        h.cli("policy", "autonomous", installed=True)
        self.repo = h.temp / "work"
        self.other = h.temp / "other"
        for root in (self.repo, self.other):
            subprocess.run(["git", "init", "-q", str(root)], env=h.env, check=True)
        h.cwd = self.repo

    def begin(self, p, turn, **kw):
        h = self.h
        if p == "antigravity":
            kw["lastUserInput"] = turn
        out = h.start(p, turn=turn, **kw)
        return re.search("assured-pause-[0-9a-f]{16}", json.dumps(out))[0]

    def work(self, p, turn, root):
        self.assertFalse(self.h.before(p, cmd=f'make -C "{root.as_posix()}"', turn=turn))

    def pause(self, p, tag):
        self.h.command(p, "echo " + tag, tag)
        self.assertFalse(self.h.stop(p))

    def status(self):
        return self.h.cli("status", installed=True)

    def fail_review(self, provider):
        h = self.h
        reason = h.stop(provider)["reason"]
        h.reviewer(provider, h.tag(reason))
        token = reason.split("]")[0].split()[-1]
        marker = f"assured-{token} unresolved failed"
        h.command(provider, "echo " + marker, marker)
        self.assertFalse(h.stop(provider, True))
        return reason

    def test_failed_snapshot_waits_for_change_or_explicit_retry(self):
        h = self.h
        for provider in installed.PROVIDERS:
            with self.subTest(provider=provider):
                h.cwd = self.repo
                self.begin(provider, "t")
                (self.repo/provider).touch()
                first = self.fail_review(provider)
                pending = [s for s in self.status().splitlines() if s.startswith("Pending review "+provider)]
                self.assertEqual(len(pending), 1)
                self.assertIn("[assurance retry]",pending[0])
                for turn in ("thanks", "draft a message"):
                    self.begin(provider, turn)
                    self.assertFalse(h.stop(provider, turn=turn))
                    self.assertIn(pending[0], self.status())
                retry = "[assurance retry] Recheck the same work."
                key = "lastUserInput" if provider=="antigravity" else "prompt"
                h.start(provider, turn="retry", **{key:retry})
                reason = h.stop(provider, turn="retry")["reason"]
                self.assertNotEqual(h.tag(first), h.tag(reason))
                self.assertIn("Read-only", reason)
                self.assertIn('"'+provider+'"', reason)

    def test_two_failed_projects_skip_only_matching_snapshots(self):
        h = self.h
        h.cwd = h.temp
        self.begin("codex","t")
        for root in (self.repo,self.other):
            h.before("codex",file=root/"before")
            (root/"before").touch()
        self.fail_review("codex")
        self.begin("codex","thanks")
        self.assertFalse(h.stop("codex",turn="thanks"))
        self.assertIn("review_pending",self.status())
        self.assertEqual(self.status().count("Pending review"),2)
        self.begin("codex","next")
        h.before("codex",cmd="git -C other status",turn="next")
        h.before("codex",file=self.repo/"later",turn="next")
        (self.repo/"later").touch()
        reason = h.stop("codex",turn="next")["reason"]
        for path in ("work/before","work/later"):
            self.assertIn(path, reason)
        self.assertNotIn("other/before",reason)
        h.start("codex",prompt=reason)
        h.reviewer("codex",h.tag(reason))
        h.attest("codex",reason)
        self.assertFalse(h.stop("codex",True))
        self.assertEqual(self.status().count("Pending review"),1)
        h.cwd = self.other
        self.begin("codex","project")
        self.assertFalse(h.stop("codex",turn="project"))
        self.assertIn("Pending review",self.status())
        (self.other/"before").unlink()
        self.begin("codex","reverted")
        self.assertFalse(h.stop("codex",turn="reverted"))
        self.assertNotIn("Pending review",self.status())

    def test_committed_home_to_project_and_back(self):
        h = self.h
        for p in installed.PROVIDERS:
            with self.subTest(p=p):
                h.cwd = h.temp
                tag = self.begin(p, "t")
                self.work(p, "t", self.repo)
                (self.repo / p).write_text("already committed")
                for args in (["add", p], ["-c", "user.name=Tester", "-c", "user.email=t@example.org",
                                          "commit", "-qm", "completed batch"]):
                    subprocess.run(["git", "-C", str(self.repo), *args], env=h.env, check=True)
                self.pause(p, tag)
                self.assertIn("Pending review " + p, self.status())
                h.cwd = self.repo
                self.begin(p, "yes")
                result = h.stop(p, turn="yes")
                self.assertIn('"'+p+'"', result["reason"])
                self.assertIn("Read-only", result["reason"])
                self.assertIn("autonomous review 1/4", result["reason"])
                # No evidence delivered. A fresh task must still see the debt.
                self.assertFalse(h.stop(p, True, turn="yes"))
                h.cwd = h.temp
                self.begin(p, "again")
                self.work(p, "again", self.repo)
                self.assertIn("work/" + p, h.stop(p, turn="again")["reason"])

    def test_resume_then_review_both_batches_once(self):
        h = self.h
        tag = self.begin("claude", "t")
        (self.repo/"early").touch()
        self.pause("claude", tag)
        self.begin("claude", "t", session="other")
        self.assertFalse(h.stop("claude", session="other"))
        h.cwd = self.other
        self.begin("claude", "unrelated")
        self.assertFalse(h.stop("claude", turn="unrelated"))
        h.cwd = self.repo
        self.begin("claude", "answer")
        (self.repo/"late").touch()
        reason = h.stop("claude", turn="answer")["reason"]
        self.assertIn('"early"', reason)
        self.assertIn('"late"', reason)
        # Re-enter with a fresh prompt ID before submitting the report.
        h.start("claude", turn="t", prompt=reason)
        h.reviewer("claude", h.tag(reason))
        h.attest("claude", reason)
        self.assertFalse(h.stop("claude", True))
        self.assertIn("review_reported", self.status())
        self.assertNotIn("Pending review", self.status())
        self.begin("claude", "later")
        self.assertFalse(h.stop("claude", turn="later"))

    def test_reverted_and_clean_pause(self):
        for name in ("clean", "reverted"):
            h = self.h
            h.cwd = self.repo if name == "clean" else self.other
            tag = self.begin("codex", "t")
            if name == "reverted":
                (h.cwd/"work").touch()
            self.pause("codex", tag)
            if name == "reverted":
                self.assertIn("Pending review", self.status())
                (h.cwd/"work").unlink()
            else:
                self.assertNotIn("Pending review", self.status())
            self.begin("codex", "reply")
            self.assertFalse(h.stop("codex", turn="reply"))
            self.assertNotIn("Pending review", self.status())

    def test_pause_inside_review_and_waiver(self):
        h = self.h
        self.begin("codex", "t")
        (self.repo/"before").touch()
        first = h.stop("codex")["reason"]
        marker = "assured-" + first.split("]")[0].split()[-1] + " unresolved incomplete"
        h.command("codex", "echo " + marker, marker)
        self.assertFalse(h.stop("codex", True))
        token = re.search("Pending review codex ([0-9a-f]+)", self.status())[1]
        h.cli("waive", token, "--dry-run", installed=True)
        self.begin("codex", "reply")
        self.assertFalse(h.stop("codex", turn="reply"))  # Postponed. Nothing changed, so nothing new to ask.
        self.assertIn("Pending review codex " + token, self.status())
        self.begin("codex", "ask", prompt="[assurance retry]")
        self.assertIn('"before"', h.stop("codex", turn="ask")["reason"])
        h.cli("waive", token, installed=True)
        self.assertNotIn("Pending review", self.status())
        h.cli("waive", token, installed=True, ok=False)
        self.begin("codex", "next")
        self.assertFalse(h.stop("codex", turn="next"))

    def test_another_folder_at_the_same_path_cannot_clear_the_original(self):
        h = self.h
        tag = self.begin("codex", "t")
        (self.repo/"private").touch()
        self.pause("codex", tag)
        self.begin("codex", "resume")
        parked = h.temp/"parked"
        self.repo.rename(parked)
        (self.other/"foreign").touch()
        self.other.rename(self.repo)
        self.assertIn('"foreign"', h.stop("codex", turn="resume")["reason"])
        self.assertIn("Pending review", self.status())
        self.repo.rename(self.other)
        parked.rename(self.repo)
        self.begin("codex", "back")
        self.assertIn('"private"', h.stop("codex", turn="back")["reason"])

    def test_multiple_roots_pause_twice_then_exclude_one(self):
        h = self.h
        h.cwd = h.temp
        tag = self.begin("codex", "t")
        for root in (self.repo, self.other):
            h.before("codex", file=root/"before")
            (root/"before").touch()
        self.pause("codex", tag)
        self.assertEqual(self.status().count("Pending review"), 2)
        h.cli("exclude", str(self.other), installed=True)
        tag = self.begin("codex", "second")
        (self.repo/"after").touch()
        h.hook("codex", "PostToolUse", tool_name="Bash", tool_input={"command":"echo " + tag},
               tool_response=tag, turn="second")
        self.assertFalse(h.stop("codex", turn="second"))
        self.begin("codex", "cancelled")
        h.hook("codex", "Interrupt", turn="cancelled")
        self.assertFalse(h.stop("codex", turn="cancelled"))
        self.begin("codex", "third")
        self.work("codex", "third", self.repo)
        reason = h.stop("codex", turn="third")["reason"]
        self.assertIn("work/before", reason)
        self.assertIn("work/after", reason)
        self.assertNotIn("other/before", reason)
        self.assertEqual(self.status().count("Pending review"), 2)
        h.cli("include", str(self.other), installed=True)
        self.begin("codex", "fourth")
        self.work("codex", "fourth", self.other)
        self.assertIn("other/before", h.stop("codex", turn="fourth")["reason"])

    def test_unresolved_preserves_original_even_after_concurrent_edit(self):
        h = self.h
        self.begin("claude", "t")
        (self.repo/"early").write_text("first")
        for args in (["add", "early"], ["-c", "user.name=Tester", "-c", "user.email=t@example.org",
                                       "commit", "-qm", "completed batch"]):
            subprocess.run(["git", *args], cwd=self.repo, env=h.env, check=True)
        first = h.stop("claude")["reason"]
        (self.repo/"late").write_text("concurrent")
        h.reviewer("claude", h.tag(first))
        marker = "assured-" + first.split("]")[0].split()[-1] + " unresolved incomplete"
        h.command("claude", "echo " + marker, marker)
        self.assertFalse(h.stop("claude", True))
        self.assertIn("ownership_uncertain", self.status())
        self.begin("claude", "reply")
        reason = h.stop("claude", turn="reply").get("reason", "")
        for word in ('"early"', '"late"', 'Read-only'):
            self.assertIn(word, reason)

    def test_nested_checkouts_keep_distinct_starting_points(self):
        from assurance.storage import digest
        h = self.h
        sub = self.repo / "nested"
        subprocess.run(["git", "init", "-q", str(sub)], env=h.env, check=True)
        edit = sub / "entry"
        edit.write_text("original")
        # Save the older change first in directory listing order too. A single
        # path map would then replace its start with the newer fingerprint.
        first, second = sorted((self.repo, sub), key=lambda path: digest(str(path)))
        h.cwd = first
        tag = self.begin("codex", "t")
        edit.write_text("first change")
        self.pause("codex", tag)
        h.cwd = second
        tag = self.begin("codex", "t")
        later = sub / "later"
        later.touch()
        self.pause("codex", tag)
        self.assertEqual(self.status().count("Pending review"), 2)
        later.unlink()
        h.cwd = h.temp
        self.begin("codex", "home")
        self.work("codex", "home", sub)
        reason = h.stop("codex", turn="home").get("reason", "")
        if reason:
            self.assertIn("work/nested/entry", reason)
        h.cwd = first
        self.begin("codex", "again")
        self.assertIn("entry", h.stop("codex", turn="again").get("reason", ""))

    def test_home_reference_drift_is_noticed_until_an_explicit_retry(self):
        h = self.h
        h.cwd = h.temp
        for p in installed.PROVIDERS:
            with self.subTest(p=p):
                self.begin(p,"t")
                h.before(p,cmd='git -C "other" status --short')
                h.before(p,file=self.repo/"active")
                (self.repo/"active").write_text(p)
                (self.other/"letter").write_text(p)
                reason = h.stop(p)["reason"]
                (self.other/"in flight").write_text(p)
                h.reviewer(p,h.tag(reason))
                h.attest(p,reason)
                (self.other/"after evidence").write_text(p)
                self.assertFalse(h.stop(p,True))
                status = self.status()
                self.assertRegex(status,rf"{p} [0-9a-f]+ review_reported")
                self.assertIn("work/active",reason)
                self.assertNotIn("other/letter",reason)
                self.assertNotIn("Outside this review",reason)
                self.assertNotIn("Pending review",status)
                self.assertRegex(status,r'writer unknown \["other"\]')
                self.begin(p,"next",work=False)
                self.assertFalse(h.stop(p,turn="next"))
                if p != "antigravity":
                    self.assertIn('writer unknown: ["other"]',h.notice)
                self.begin(p,"[assurance retry]",prompt="[assurance retry]")
                reason = h.stop(p,turn="[assurance retry]")["reason"]
                for path in ("letter","in flight","after evidence"):
                    self.assertIn("other/"+path,reason)
                self.assertNotIn("work/active",reason)
                if p != "antigravity":
                    h.start(p,turn="t",prompt=reason)
                h.reviewer(p,h.tag(reason))
                h.attest(p,reason)
                self.assertFalse(h.stop(p,True))
                self.assertNotIn("Pending review",self.status())
                self.assertNotIn("writer unknown",self.status())

    def test_resume_only_active_checkout_keeps_peer_baseline(self):
        h = self.h
        h.cwd = h.temp
        token = self.begin("codex","t")
        for root in (self.repo,self.other):
            h.before("codex", file=root/"early")
            (root/"early").touch()
        self.pause("codex",token)
        pending = {line for line in self.status().splitlines() if line.startswith("Pending review") and '"other"' in line}
        self.assertEqual(len(pending),1)
        self.begin("codex","next")
        self.work("codex","next",self.repo)
        reason = h.stop("codex",turn="next")["reason"]
        self.assertIn("work/early",reason)
        self.assertNotIn("other/early",reason)
        self.assertIn("Read-only",reason)
        (self.other/"late").touch()
        h.start("codex",turn="t",prompt=reason)
        h.reviewer("codex",h.tag(reason))
        h.attest("codex",reason)
        self.assertFalse(h.stop("codex",True))
        self.assertEqual({line for line in self.status().splitlines() if line.startswith("Pending review")},pending)
        self.assertIn("review_reported",self.status())

    def test_reference_first_changes_during_review(self):
        h = self.h
        h.cwd = h.temp
        self.begin("codex","t")
        h.before("codex",cmd="git -C other log -1")
        h.before("codex",file=self.repo/"active")
        (self.repo/"active").touch()
        reason = h.stop("codex")["reason"]
        (self.other/"during").touch()
        h.reviewer("codex",h.tag(reason))
        h.attest("codex",reason)
        self.assertFalse(h.stop("codex",True))
        self.assertIn("review_reported",self.status())
        self.assertNotIn("Pending review",self.status())
        self.begin("codex","next",prompt="[assurance retry]")
        self.assertIn("other/during",h.stop("codex",turn="next")["reason"])

    def test_home_drift_in_active_checkout_still_blocks(self):
        h = self.h
        h.cwd = h.temp
        self.begin("codex","t")
        h.before("codex",cmd="git -C other status")
        h.before("codex",file=self.repo/"active")
        (self.repo/"active").touch()
        reason = h.stop("codex")["reason"]
        (self.repo/"unexpected").touch()
        h.reviewer("codex",h.tag(reason))
        h.attest("codex",reason)
        self.assertFalse(h.stop("codex",True))
        self.assertIn("ownership_uncertain",self.status())
        self.assertEqual(self.status().count("Pending review"),1)
        self.begin("codex","retry")
        self.work("codex","retry",self.repo)
        follow = h.stop("codex",turn="retry")["reason"]
        for item in ("work/active","work/unexpected","Read-only"):
            self.assertIn(item,follow)
        self.assertNotIn("other/",follow)

    def test_renamed_observation_outside_frozen_review(self):
        h = self.h
        h.cwd = h.temp
        h.cli("observe",str(self.other),installed=True)
        self.begin("codex","t")
        h.before("codex",file=self.repo/"active")
        (self.repo/"active").touch()
        (self.other/"earlier").touch()
        reason = h.stop("codex")["reason"]
        self.assertNotIn("other/earlier",reason)
        parked = h.temp/"parked"
        self.other.rename(parked)
        h.reviewer("codex",h.tag(reason))
        h.attest("codex",reason)
        self.assertFalse(h.stop("codex",True))
        self.assertIn("review_reported",self.status())
        self.assertIn("writer unknown",self.status())
        parked.rename(self.other)
        self.begin("codex","again",prompt="[assurance retry]")
        follow = h.stop("codex",turn="again")["reason"]
        self.assertIn("other/earlier",follow)
        self.assertNotIn("work/active",follow)
