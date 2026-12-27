"""Exercise the failure boundaries at the same state machine used by both providers."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from assurance import codex, lifecycle, policy, workspace
from assurance.storage import atomic, encode


class Lifecycle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "private"
        self.repo = self.root / "app"
        self.repo.mkdir()
        self.file = self.repo / "file"
        self.file.write_text("before")

    def send(self, name, session="s", turn="t", **extra):
        raw = dict(hook_event_name=name, session_id=session, turn_id=turn,
                   cwd=str(self.repo), stop_hook_active=False, prompt="handle concurrent restart")
        return lifecycle.handle(self.home, "codex", codex, raw | extra, None)

    def start(self, work=True, **kw):
        """A turn that runs some command. Pass work=False for conversation only."""
        out = self.send("UserPromptSubmit", **kw)
        if work:
            kw.pop("prompt", None)
            self.send("PreToolUse", tool_name="Bash", tool_input={"command": "make"}, **kw)
        return out

    def stop(self, **kw):
        return self.send("Stop", **kw)

    def review(self):
        self.start()
        self.file.write_text("change")
        reason = self.stop()
        self.assertIn("review", reason)
        return self.status()["token"]

    def child(self, token):
        self.send("SubagentStop", agent_type="default", turn="child",
                  last_assistant_message=f"assured-review-{token} found boundary\n"
                                         f'assured-pair-{token} [["open",1,1],["closed",0,1]]')

    def cmd(self, command, output):
        self.send("PostToolUse", tool_name="Bash", tool_input={"command":command}, tool_response=output)

    def report(self, token, outcome="checked", output=None):
        tag = "assured-check-" + token
        self.cmd("run check " + tag, output or tag + ' [["open",1,1,1],["closed",0,0,1]]')
        self.cmd(f"echo assured-{token} {outcome} passed", f"assured-{token}\n{outcome}\npassed")

    def status(self):
        return lifecycle.load(next((self.home / "sessions").glob("*.json")))

    def prefs(self, **data):
        atomic(self.home / "preferences.json", encode(data))

    def test_suspend_supersedes_slow_stop(self):
        self.start()
        self.file.write_text("changed")
        entered, release = threading.Event(), threading.Event()
        real = workspace.snapshot

        def slow(*args):
            entered.set()
            release.wait(5)
            return real(*args)

        with patch.object(workspace, "snapshot", slow), ThreadPoolExecutor() as pool:
            result = pool.submit(self.stop)
            self.assertTrue(entered.wait(5))
            try:
                self.start(turn="new", prompt="pause")
            except OSError:
                pass  # the losing handler is fail-open at the CLI boundary
            finally:
                release.set()
            self.assertIsNone(result.result())

    def test_late_interrupt_and_actual_interrupt(self):
        self.start()
        self.file.write_text("changed")
        self.send("Interrupt", turn="earlier")
        self.assertTrue(self.stop())
        self.send("Interrupt")
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "cancelled")

    def test_interrupt_during_baseline(self):
        entered, release = threading.Event(), threading.Event()
        real = workspace.snapshot

        def slow(*args):
            entered.set()
            release.wait(5)
            return real(*args)

        with patch.object(workspace, "snapshot", slow), ThreadPoolExecutor() as pool:
            result = pool.submit(self.start)
            self.assertTrue(entered.wait(5))
            try:
                self.send("Interrupt")
            finally:
                release.set()
            result.result()
        self.file.write_text("changed")
        self.assertIsNone(self.stop())
        self.assertEqual(self.status()["status"], "cancelled")
        self.start(turn="fresh")
        self.file.write_text("next")
        self.assertTrue(self.stop(turn="fresh"))

    def test_baseline_failure_invalidates_prior_state(self):
        self.start()
        self.file.write_text("different")
        with patch.object(workspace, "snapshot", side_effect=ValueError), self.assertRaises(ValueError):
            self.start(turn="second")
        self.assertNotIsInstance(self.stop(), str)
        # The new turn has no baseline. The edit before it still waits for review.
        self.start(turn="third")
        self.assertIn('"file"', self.stop(turn="third"))

    def test_continuation_different_id_and_child(self):
        token = self.review()
        self.start(prompt=f"[hekswerk-assured {token}] test", turn="resumed")
        self.child("0123456789abcdef")
        self.assertFalse(self.status()["history"][0]["reviewers"])
        self.child(token)
        self.assertEqual(self.status()["history"][0]["reviewers"], 1)
        self.assertIsNone(self.stop(turn="resumed", stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")

    def test_interrupt_during_continuation_handoff(self):
        token = self.review()
        save = lifecycle.save

        def interrupted(*args):
            self.send("Interrupt", turn="resumed")
            save(*args)

        with patch.object(lifecycle, "save", interrupted):
            self.start(prompt=f"[hekswerk-assured {token}] test", turn="resumed")
        self.child(token)
        self.file.write_text("repair")
        marker = f"assured-{token} repaired passed"
        for command, output in [("check", "ok"), ("echo " + marker, marker)]:
            self.send("PostToolUse", turn="resumed", tool_name="Bash",
                      tool_input={"command": command}, tool_response=output)
        self.assertIsNone(self.stop(turn="resumed", stop_hook_active=True))
        self.assertEqual(self.status()["status"], "cancelled")

    def test_reviewer_drift_does_not_restore_files(self):
        token = self.review()
        self.file.write_text("unexpected edit")
        self.child(token)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.file.read_text(), "unexpected edit")
        self.assertEqual(self.status()["status"], "ownership_uncertain")

    def test_stale_after_report(self):
        token = self.review()
        self.child(token)
        self.report(token)
        self.file.write_text("after report")
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "stale_after_report")
        self.start(turn="later")
        self.assertIn('"file"', self.stop(turn="later"))

    def test_transient_revert_at_delivery_does_not_clear_a_later_edit(self):
        token = self.review()
        self.file.write_text("before")
        self.child(token)
        self.file.write_text("later edit")
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"],"ownership_uncertain")
        self.start(turn="later")
        self.assertIn('"file"', self.stop(turn="later") or "")

    def test_drift_preserves_original_before_next_prompt_even_without_stop(self):
        token = self.review()
        (self.repo/"other").write_text("concurrent")
        self.child(token)
        self.start(turn="later")
        reason = self.stop(turn="later") or ""
        self.assertIn('"file"',reason)
        self.assertIn('"other"',reason)

    def test_prompt_before_first_reviewer_result_preserves_both_edits(self):
        self.review()
        (self.repo/"other").write_text("concurrent")
        self.start(turn="later")
        reason = self.stop(turn="later") or ""
        for expected in ('"file"', '"other"', 'Read-only'):
            self.assertIn(expected, reason)

    def test_unfinished_first_review_keeps_edits_without_reviving_authority(self):
        for end in ("Interrupt", "Stop"):
            with self.subTest(end=end):
                self.start(session=end)
                self.file.write_text(end)
                first = self.stop(session=end)
                self.assertIsNone(self.send(end, session=end, stop_hook_active=True))
                self.assertIsNone(self.stop(session=end, stop_hook_active=True))
                self.start(session=end, turn="next")
                (self.repo/end).touch()
                fresh = self.stop(session=end, turn="next") or ""
                self.assertIn('"file"', fresh)
                self.assertIn('"'+end+'"', fresh)
                self.assertIn("Read-only", fresh)
                self.assertNotEqual(first.split("]")[0], fresh.split("]")[0])

    def test_pause_keeps_failure_quiet_until_an_edit(self):
        token = self.review()
        self.child(token)
        marker = f"assured-{token} unresolved failed"
        self.cmd("echo "+marker, marker)
        self.stop(stop_hook_active=True)
        for turn in ("question", "again"):
            self.start(turn=turn)
            pause = "assured-pause-"+self.status()["generation"]["id"][:16]
            self.send("PostToolUse",turn=turn,tool_name="Bash",
                      tool_input={"command":"echo "+pause},tool_response=pause)
            self.assertEqual(self.status()["status"],"user_input_required")
        self.start(turn="answer")
        self.assertNotIsInstance(self.stop(turn="answer"), str)
        self.assertEqual(self.status()["status"], "review_deferred")
        self.file.write_text("changed again")
        self.start(turn="change")
        self.assertIn('"file"', self.stop(turn="change") or "")

    def test_unreviewed_edits_in_a_failed_round_are_not_deferred(self):
        token = self.review()
        self.child(token)
        (self.repo/"after").touch()
        marker = f"assured-{token} unresolved failed"
        self.cmd("echo "+marker, marker)
        self.stop(stop_hook_active=True)
        self.start(turn="new")
        reason = self.stop(turn="new") or ""
        for expected in ('"file"', '"after"'):
            self.assertIn(expected, reason)

    def test_an_unsupported_answer_ends_the_requests_but_never_the_debt(self):
        token = self.review()
        marker = f"assured-{token} unresolved failed"
        self.cmd("echo "+marker, marker)
        self.stop(stop_hook_active=True)
        self.start(turn="next")
        self.assertNotIsInstance(self.stop(turn="next"), str)
        self.assertEqual(self.status()["status"], "review_deferred")
        self.start(turn="ask", prompt="[assurance retry]")
        self.assertIn('"file"', self.stop(turn="ask") or "")

    def test_failed_snapshot_rechecks_on_content_change_at_the_same_path(self):
        token = self.review()
        self.child(token)
        marker = f"assured-{token} unresolved failed"
        self.cmd("echo "+marker, marker)
        self.stop(stop_hook_active=True)
        self.start(turn="quiet")
        self.assertNotIsInstance(self.stop(turn="quiet"), str)
        self.assertEqual(self.status()["status"], "review_deferred")
        self.file.write_text("repair")
        self.start(turn="changed")
        self.assertIn('"file"', self.stop(turn="changed") or "")

    def test_new_reviewer_invalidates_report(self):
        token = self.review()
        self.child(token)
        self.report(token)
        self.child(token)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")

    def test_failed_later_snapshot_cannot_resurrect_pass(self):
        token = self.review()
        self.child(token)
        self.report(token)
        with patch.object(workspace, "snapshot", side_effect=ValueError), self.assertRaises(ValueError):
            self.child(token)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")
        self.start(turn="again")
        self.assertIn('"file"', self.stop(turn="again") or "")

    def test_racing_snapshot_preserves_pending_work(self):
        token = self.review()
        (self.repo/"concurrent").touch()
        with patch.object(workspace,"snapshot",side_effect=ValueError("file changed while reading")):
            with self.assertRaisesRegex(ValueError,"file changed"):
                self.child(token)
        self.start(turn="again")
        reason = self.stop(turn="again") or ""
        for name in ('"file"','"concurrent"',"Read-only"):
            self.assertIn(name,reason)

    def test_wrong_round_same_turn_after_repair(self):
        first = self.review()
        self.child(first)
        self.file.write_text("repair")
        self.report(first, "repaired")
        self.assertTrue(self.stop(stop_hook_active=True))
        token = self.status()["token"]
        self.send("SubagentStop", agent_type=codex.ROLE, last_assistant_message="late untagged result")
        for role, tag in (("default", first), (codex.ROLE, first), ("default", token + "a")):
            self.send("SubagentStop", agent_type=role, last_assistant_message=f"assured-review-{tag}")
        self.report(token)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")

    def test_contention_disarms_pass_and_repair(self):
        from assurance.storage import locked
        token = self.review()
        self.child(token)
        self.file.write_text("repair")
        self.report(token, "repaired")
        with locked(next((self.home / "sessions").glob("*.lock"))), self.assertRaises(OSError):
            self.cmd("recheck", "Process exited with code 1")
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")
        self.start(turn="next")
        self.file.write_text("next change")
        self.assertTrue(self.stop(turn="next"))

    def test_failed_replacement_report_invalidates_pass(self):
        token = self.review()
        self.child(token)
        self.report(token)
        self.cmd(f"echo assured-{token} unresolved failed", "Process exited with code 1")
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")

    def test_marker_output_requires_whole_result(self):
        token = self.review()
        self.child(token)
        self.cmd("run check", "ok")
        marker = f"assured-{token} clean passed"
        self.cmd("echo " + marker, marker + "XYZ")
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")

    def test_repair_needs_a_delta(self):
        token = self.review()
        self.child(token)
        self.report(token, "repaired")
        self.assertIn("Pass rejected", self.stop(stop_hook_active=True))
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")

    def test_bad_pass_corrected_only_once_even_with_a_new_turn_id(self):
        token = self.review()
        self.child(token)
        line = f"assured-{token} checked passed"
        self.cmd("pwd", str(self.repo))
        self.cmd("echo " + line, line)
        correction = self.stop(stop_hook_active=True)
        self.assertIn("Pass rejected", correction)
        self.start(prompt=correction, turn="again")
        self.send("PostToolUse", turn="again", tool_name="Bash",
                  tool_input={"command": "echo " + line}, tool_response=line)
        self.assertIsNone(self.stop(turn="again", stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")
        self.assertEqual(self.status()["round"], 1)

    def test_contradiction_after_valid_comparison(self):
        token = self.review()
        self.child(token)
        self.report(token)
        tag = "assured-check-" + token
        self.cmd("new probe " + tag, tag + ' [["open",1,1,1],["closed",0,1,1]]')
        self.cmd("new probe " + tag, "no data")
        self.report(token)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertIn("contradictory", self.status()["history"][0]["issue"])
        self.assertEqual(self.status()["status"], "incomplete")

    def test_interrupted_correction_cannot_resume(self):
        token = self.review()
        self.child(token)
        marker = f"assured-{token} checked passed"
        self.cmd("echo " + marker, marker)
        self.assertIn("Pass rejected", self.stop(stop_hook_active=True))
        self.send("Interrupt")
        self.report(token)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "cancelled")

    def test_edited_during_correction_cannot_authorize_repair(self):
        token = self.review()
        self.child(token)
        self.report(token, output="ok")
        self.assertIn("Pass rejected", self.stop(stop_hook_active=True))
        self.file.write_text("external edit")
        self.report(token)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "ownership_uncertain")

    def test_correction_on_final_round_requires_post_delivery_data(self):
        token = self.review()
        self.child(token)
        self.file.write_text("changed")
        self.report(token)
        self.assertIn("2/2", self.stop(stop_hook_active=True))
        token = self.status()["token"]
        self.report(token)
        self.child(token)
        marker = f"assured-{token} checked passed"
        self.cmd("echo " + marker, marker)
        self.assertIn("Pass rejected", self.stop(stop_hook_active=True))
        self.report(token)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "review_reported")
        self.assertEqual(self.status()["round"], 2)

    def test_incidental_command_does_not_clear_failed_probe(self):
        token = self.review()
        self.child(token)
        self.cmd("run check", "Process exited with code 1")
        self.cmd("git status", "clean")
        text = f"assured-{token} clean passed"
        self.cmd("echo " + text, text)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")

    def test_same_probe_can_recover(self):
        token = self.review()
        self.child(token)
        self.cmd("run check assured-check-" + token, "Process exited with code 1")
        self.report(token)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "review_reported")

    def test_failed_probe_cannot_support_pass(self):
        token = self.review()
        self.child(token)
        self.report(token, output="Process exited with code 1")
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "incomplete")

    def test_budget_and_revert(self):
        for mode, budget in policy.ROUNDS.items():
            if not budget:
                continue
            with self.subTest(mode=mode):
                self.prefs(policy=mode)
                self.file.write_text("before")
                self.start(turn=mode)
                self.file.write_text("change")
                reason = self.stop(turn=mode)
                for i in range(budget):
                    self.assertIn('"file"', reason)
                    token = self.status()["token"]
                    self.child(token)
                    self.file.write_text("before" if not i else str(i))
                    tag = "assured-check-" + token
                    self.send("PostToolUse", turn=mode, tool_name="Bash",
                              tool_input={"command":"check " + tag},
                              tool_response=tag + ' [["open",1,1,1],["closed",0,0,1]]')
                    text = f"assured-{token} repaired passed"
                    self.send("PostToolUse", turn=mode, tool_name="Bash",
                              tool_input={"command":"echo " + text}, tool_response=text)
                    reason = self.stop(turn=mode, stop_hook_active=True)
                self.assertIsNone(reason)
                self.assertEqual(self.status()["status"], "stale_budget_exhausted")
                # The exhausted review remains outstanding across policy changes.
                # Prove a true revert clears it before exercising a new budget.
                self.file.write_text("before")
                self.start(turn="revert-"+mode)
                self.assertIsNone(self.stop(turn="revert-"+mode))
                self.assertEqual(self.status()["status"], "unchanged")
                self.assertFalse(list((self.home/"pending").glob("*/*.json")))

    def test_two_sessions_cannot_share_reports(self):
        self.start(session="first")
        self.file.write_text("unrelated")
        self.start(session="second")
        self.assertIsNone(self.stop(session="second"))
        self.assertTrue(self.stop(session="first"))
        self.assertIsNone(self.stop(session="second", stop_hook_active=True))
        self.assertEqual(len(list((self.home / "sessions").glob("*.json"))), 2)

    def test_disabled_excluded_and_policy(self):
        for prefs in [{"enabled":False}, {"policy":"off"}, {"exclude":[str(self.repo)]}]:
            self.prefs(**prefs)
            self.start()
            self.assertFalse((self.home / "sessions").exists())
        self.prefs(policy="lightweight")
        token = self.review()
        self.assertFalse(self.status()["specialists"])
        text = f"assured-{token} unavailable incomplete"
        self.cmd("echo " + text, text)
        self.assertIsNone(self.stop(stop_hook_active=True))
        self.assertEqual(self.status()["status"], "review_unresolved")

    def test_damage_and_privacy(self):
        self.start(prompt="sensitive text")
        path = next((self.home / "sessions").glob("*.json"))
        self.assertNotIn("sensitive text", path.read_text())
        self.assertNotIn("before", path.read_text())
        path.write_text("{}")
        with self.assertRaises(KeyError):
            self.stop()
        self.start(turn="new")
        self.assertTrue(path.with_suffix(".damaged").exists())
        self.assertIsNone(self.stop(turn="new"))

    def test_parent_does_not_repeat_reviewer_brief(self):
        self.start()
        self.file.write_text("changed")
        reason = self.stop()
        self.assertNotIn(policy.BRIEF, reason)
        self.assertIn("hekswerk_reviewer", reason)
        self.assertIn("assured-review-", reason)
        self.assertIn("checked passed", reason)
        self.assertIn("After ALL final findings", reason)
        self.assertLess(len(reason), 2400)
