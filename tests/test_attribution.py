"""Observations are about a named tool request, never proof of a writer."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from assurance import antigravity, claude, codex, continuity, lifecycle, workspace
from assurance.storage import atomic, encode, digest


class Attribution(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.data = self.base / ".private"
        self.repo = self.base / "one project"
        self.git = shutil.which("git")
        subprocess.run([self.git, "init", "-q", str(self.repo)], check=True)
        self.file = self.repo / "changed"
        self.file.write_bytes(b"old")
        env = patch.dict(os.environ, HOME=str(self.base), USERPROFILE=str(self.base))
        env.start()
        self.addCleanup(env.stop)
        self.preferences()

    def preferences(self, **extra):
        st = self.repo.stat()
        atomic(self.data / "preferences.json", encode({
            "observe": {str(self.repo): [st.st_dev, st.st_ino]}, **extra}))

    def event(self, name, provider="codex", session="one", turn="t", cwd=None, work=True, **extra):
        """A started turn also runs a command that names no checkout. Pass work=False for conversation."""
        if name == "UserPromptSubmit" and work:
            out = self.event(name, provider, session, turn, cwd, False, **extra)
            self.event("PreToolUse", provider, session, turn, cwd, tool_name="Bash", tool_input={"command":"make"},
                       toolCall={"name":"run_command", "args":{"CommandLine":"make"}})
            return out
        raw = dict(hook_event_name=name, session_id=session, turn_id=turn, prompt_id=turn,
                   cwd=str(cwd or self.base), prompt="lab", stop_hook_active=False,
                   conversationId=session, rootConversationId=session, hookEventName=name,
                   invocationNum=0, executionNum=0, fullyIdle=True, terminationReason="NO_TOOL_CALL")
        adapter = {"codex": codex, "claude": claude, "antigravity": antigravity}[provider]
        return lifecycle.handle(self.data, provider, adapter, raw | extra, self.git)

    def write(self, text, **kw):
        self.event("PreToolUse", tool_name="Write",
                   tool_input={"file_path":str(self.file), "content":text}, **kw)

    def test_exact_bytes_and_drift(self):
        for final, expected in [(b"requested", "bytes match"), (b"different", "bytes differ")]:
            with self.subTest(final=final):
                self.event("UserPromptSubmit", turn=expected)
                self.write("requested", turn=expected)
                self.file.write_bytes(final)
                reason = self.event("Stop", turn=expected)
                self.assertIn("codex (this turn)", reason)
                self.assertIn(expected, reason)
                self.assertNotIn("One in-scope repair pass", reason)

    def test_direct_and_home_sessions_share_the_same_path(self):
        self.event("UserPromptSubmit")
        self.event("UserPromptSubmit", "claude", cwd=self.repo)
        self.write("from editor", provider="claude", cwd=self.repo)
        self.file.write_bytes(b"from editor")
        self.assertIn("claude (this turn)", self.event("Stop", "claude", cwd=self.repo))
        reason = self.event("Stop")
        self.assertIn("claude (another turn)", reason)
        self.assertNotIn("codex (this turn)", reason)

    def test_same_client_and_stale_turn(self):
        self.event("UserPromptSubmit", session="old")
        self.write("a", session="old")
        self.event("UserPromptSubmit")
        self.write("b", session="old", turn="stale")
        self.file.write_bytes(b"b")
        self.assertIn("unattributed", self.event("Stop"))
        self.event("UserPromptSubmit", turn="new")
        self.write("c", session="old")
        self.file.write_bytes(b"c")
        self.assertIn("codex (another turn)", self.event("Stop", turn="new"))

    def test_exclusion_and_isolation_override_enrollment(self):
        for turn, changes in (("x", {"exclude":[str(self.repo / "private")]}),
                              ("y", {"isolated":{digest(str(self.repo)): {}}})):
            self.preferences(**changes)
            with patch.object(workspace, "snapshot", side_effect=AssertionError):
                self.event("UserPromptSubmit", turn=turn)
                self.assertIsNone(self.event("Stop", turn=turn))

    def test_replaced_checkout_cannot_inherit_observation(self):
        self.repo.rename(self.base / "moved")
        subprocess.run([self.git, "init", "-q", str(self.repo)], check=True)
        with patch.object(workspace, "snapshot", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                self.event("UserPromptSubmit")

    def test_repair_drift_after_read_only_handoff(self):
        self.event("UserPromptSubmit")
        self.file.write_bytes(b"external")
        reason = self.event("Stop")
        self.assertIn("unattributed", reason)
        self.file.write_bytes(b"changed after review")
        self.assertIsNone(self.event("Stop", stop_hook_active=True))
        state = lifecycle.load(next((self.data / "sessions").glob("*.json")))
        self.assertEqual(state["status"], "ownership_uncertain")

    def test_idle_observed_root_does_not_change_manual_review(self):
        manual = self.base / "manual"
        subprocess.run([self.git, "init", "-q", str(manual)], check=True)
        self.event("UserPromptSubmit")
        self.event("PreToolUse", tool_name="Bash", tool_input={"command":"make -C manual"})
        (manual/"code").write_bytes(b"edited")
        reason = self.event("Stop")
        self.assertIn("One in-scope repair pass", reason)
        self.assertNotIn("Native edit requests", reason)

    def test_interruption_after_parent_observes_drift(self):
        self.event("UserPromptSubmit")
        self.file.write_bytes(b"edited")
        reason = self.event("Stop")
        token = reason.split("]")[0].split()[-1]
        self.event("SubagentStop", agent_type="hekswerk_reviewer",
                   last_assistant_message=f"assured-review-{token} final\n"
                   f'assured-pair-{token} [["open",1,1],["closed",0,1]]')
        (self.repo/"late").touch()
        tag = "assured-check-" + token
        self.event("PostToolUse", tool_name="Bash", tool_input={"command":"probe "+tag},
                   tool_response=tag+' [["open",1,1,1],["closed",0,0,1]]')
        marker = "assured-"+token+" checked passed"
        self.event("PostToolUse", tool_name="Bash", tool_input={"command":"echo "+marker},tool_response=marker)
        self.event("UserPromptSubmit", turn="next")
        follow = self.event("Stop", turn="next") or ""
        for item in ("one project/changed","one project/late","Read-only"):
            self.assertIn(item,follow)

    def test_history_loss_is_visible_and_provider_labels_are_closed(self):
        from assurance import attribution
        self.event("UserPromptSubmit")
        with patch.object(attribution, "LIMIT", 1):
            self.write("old")
            self.write("new")
        self.file.write_bytes(b"new")
        self.assertIn("history incomplete", self.event("Stop"))
        self.event("UserPromptSubmit", turn="other")
        self.write("end", turn="other")
        journal = self.data / attribution.JOURNAL
        item = json.loads(journal.read_bytes())
        item["rows"][-1][2] = "FAKE INSTRUCTION"
        atomic(journal, encode(item))
        self.file.write_bytes(b"end")
        reason = self.event("Stop", turn="other")
        self.assertNotIn("FAKE INSTRUCTION", reason)
        self.assertIn("history incomplete", reason)

    def test_other_session_writing_during_short_lock(self):
        import threading
        from assurance.storage import locked
        self.event("UserPromptSubmit")
        entered = threading.Event()
        def competitor():
            with locked(self.data / "edit-requests.lock"):
                entered.set()
                threading.Event().wait(0.15)
        writer = threading.Thread(target=competitor)
        writer.start()
        self.addCleanup(writer.join)
        self.assertTrue(entered.wait(2))
        self.write("new")
        self.file.write_bytes(b"new")
        self.assertIn("codex (this turn) bytes match", self.event("Stop"))

    def test_observation_identity_rechecked_before_evidence_snapshots(self):
        self.event("UserPromptSubmit")
        self.file.write_bytes(b"trigger")
        reason = self.event("Stop")
        tag = reason.split("]")[0].split()[-1]
        self.repo.rename(self.base / "moved")
        subprocess.run([self.git, "init", "-q", str(self.repo)], check=True)
        with patch.object(workspace, "snapshot", side_effect=AssertionError("foreign snapshot")):
            with self.assertRaises(ValueError):
                self.event("SubagentStop", agent_type="hekswerk_reviewer",
                           last_assistant_message="assured-review-" + tag + " final")
        state = lifecycle.load(next((self.data / "sessions").glob("*.json")))
        self.assertEqual(state["status"], "incomplete")

    def test_two_parallel_requests_from_the_same_provider(self):
        self.event("UserPromptSubmit")
        for session in ("a", "b"):
            self.event("UserPromptSubmit", "claude", session=session)
        for session in ("a", "b"):
            self.write(session, provider="claude", session=session)
            self.file.write_bytes(session.encode())
        reason = self.event("Stop")
        self.assertIn("multiple turns", reason)
        self.assertIn("claude (another turn) bytes match", reason)
        self.assertIn("claude (another turn) bytes differ", reason)

    def isolated_parent(self):
        outer = self.base / "outer"
        subprocess.run([self.git, "init", "-q", str(outer)], check=True)
        self.repo = self.repo.rename(outer / "nested")
        self.file = self.repo / "changed"
        self.preferences(isolated={digest(str(outer)): {"binary": "unused"}})
        atomic(self.data / "install.json", encode({"launcher":str(self.data / "assurance")}))
        self.event("UserPromptSubmit", cwd=outer)
        return outer

    def test_isolated_observed_child_keeps_ticket_without_repair(self):
        from assurance import measurement
        outer = self.isolated_parent()
        self.file.write_bytes(b"external")
        reason = self.event("Stop", cwd=outer)
        self.assertIn(" measure ", reason)
        self.assertIn("Read-only review", reason)
        self.assertNotIn("assured-repair-", reason)
        path = next((self.data / "sessions").glob("*.json"))
        state = lifecycle.load(path)
        state["history"][-1]["outcome"] = "discrepancy"
        marker = "assured-repair-" + state["token"]
        event = codex.normalize(dict(session_id="one",turn_id="t",cwd=str(outer),
                                     hook_event_name="PostToolUse", tool_name="Bash",
                                     tool_input={"command":"echo " + marker},tool_response=marker))
        self.file.write_bytes(b"drift")
        self.assertFalse(measurement.repair_notice(state, event, outer, self.git))
        self.assertIsNone(self.event("Stop", cwd=outer))
        self.assertEqual(lifecycle.load(path)["status"], "ownership_uncertain")

    def test_isolated_parent_only_still_allows_reviewed_repair(self):
        outer = self.isolated_parent()
        (outer / "other").write_bytes(b"manual")
        reason = self.event("Stop", cwd=outer)
        self.assertIn(" measure ", reason)
        self.assertIn("assured-repair-", reason)

    def test_isolated_stop_does_not_read_replaced_observed_child(self):
        outer = self.isolated_parent()
        self.repo.rename(self.base / "elsewhere")
        subprocess.run([self.git, "init", "-q", str(self.repo)], check=True)
        with patch.object(workspace, "snapshot", side_effect=AssertionError("foreign snapshot")):
            with self.assertRaises(ValueError):
                self.event("Stop", cwd=outer)
        # The interrupted work stays pending with its own copy of the request. The turn's copy is gone.
        [(_, row)] = continuity.entries(self.data)
        self.assertEqual(list((self.data / "sessions").glob("*.request")), [continuity.private_request(self.data, row["id"])])

    def test_windows_path_spellings_share_one_enrollment(self):
        from pathlib import PureWindowsPath
        from assurance import attribution
        class WinPath(PureWindowsPath):
            def expanduser(self):
                return self
            def absolute(self):
                return self
            def resolve(self):
                return self
            @classmethod
            def home(cls):
                return cls("C:/Users/Test")
        first, second = [WinPath.home() / name for name in ("Project", "project")]
        with patch.object(attribution, "Path", WinPath), patch.object(attribution, "identity", return_value=[1,2]), patch("builtins.print"):
            prefs = {"exclude":[]}
            data = WinPath.home() / ".private"
            for root in (first, second):
                attribution.configure(data, prefs, root, True)
            self.assertEqual(len(prefs["observe"]), 1)
            # Migrate stale duplicate spellings on removal too.
            prefs["observe"].update({str(first):[1,2], str(second):[1,2]})
            attribution.configure(data, prefs, first, False)
            self.assertFalse(attribution.selected(data, prefs, WinPath.home()))
