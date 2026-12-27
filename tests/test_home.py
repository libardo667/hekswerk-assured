"""Home-started turns may visit more than one checkout. Only snapshot named repositories."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from assurance import codex, lifecycle, workspace
from assurance.storage import atomic, encode


class HomeTurns(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.home = base / "home"
        self.data = self.home / ".private"
        self.repo = self.home / "projects" / "first repo"
        self.other = self.home / "projects" / "other"
        self.outside = base / "outside"
        self.git = shutil.which("git")
        for path in (self.repo, self.other, self.outside, self.home / ".secret"):
            subprocess.run([self.git, "init", "-q", str(path)], check=True)
        env = patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home))
        env.start()
        self.addCleanup(env.stop)

    def send(self, name, **more):
        event = dict(session_id="test", turn_id="t", cwd=str(self.home),
                     hook_event_name=name, stop_hook_active=False, prompt="repair")
        return lifecycle.handle(self.data, "codex", codex, event | more, self.git)

    def before(self, command, **more):
        return self.send("PreToolUse", tool_name="Bash", tool_input={"command": command}, **more)

    def test_home_without_a_checkout_is_visible_and_inert(self):
        self.send("UserPromptSubmit")
        self.before("ls")
        (self.home / "note").touch()
        self.assertIsNone(self.send("Stop"))
        record = lifecycle.load(next((self.data / "sessions").glob("*.json")))
        self.assertEqual(record["status"], "unchanged")
        self.assertNotIn("baseline", record)

    def test_tool_working_directory_can_differ_from_prompt(self):
        for key in ("tool_cwd", "cwd"):
            with self.subTest(key=key):
                self.send("UserPromptSubmit", turn_id=key)
                self.before("touch result", turn_id=key, **{key:str(self.repo)})
                (self.repo/"result").write_text(key)
                reason = self.send("Stop", turn_id=key)
                self.assertIn("projects/first repo/result", reason)

    def test_patch_command_payload_and_review_reentry(self):
        self.send("UserPromptSubmit")
        target = self.repo / "new" / "file"
        body = f"*** Begin Patch\n*** Add File: {target}\n+code\n*** End Patch"
        self.send("PreToolUse", tool_name="apply_patch", tool_input={"command":body})
        target.parent.mkdir()
        target.write_text("code")
        reason = self.send("Stop")
        self.assertIn("projects/first repo/new/file", reason)
        self.send("UserPromptSubmit", prompt=reason, turn_id="resume")
        target.write_text("other writer")
        tag = reason.split("]")[0].split()[-1]
        self.send("SubagentStop", agent_type="hekswerk_reviewer", turn_id="child",
                  last_assistant_message="assured-review-" + tag + " final")
        self.assertIsNone(self.send("Stop", turn_id="resume", stop_hook_active=True))
        state = lifecycle.load(next((self.data/"sessions").glob("*.json")))
        self.assertEqual(state["status"], "ownership_uncertain")

    def test_only_eligible_repos_ever_reach_inventory(self):
        atomic(self.data / "preferences.json", encode({"exclude":[str(self.other / "sub")]}))
        with patch.object(workspace, "snapshot", wraps=workspace.snapshot) as snap:
            self.send("UserPromptSubmit")
            self.before('cd "$HOME/projects/first repo" && make', turn_id="stale")
            self.before(f'cd "{self.other}" && cd "{self.outside}" && make')
            self.before('cd ~/.secret; cd ~; cd /; cd ~/projects; make')
            self.before('cd ~/projects/../../outside; make')
            self.before('git -C "$HOME/projects/first repo" status')  # Looking needs no baseline.
            self.assertFalse(snap.called)
            self.before('make -C "$HOME/projects/first repo"', agent_id="child")
            self.assertEqual([x.args[0] for x in snap.call_args_list], [self.repo])
            self.before("cd ~/projects/other; make")
            (self.other/"excluded").touch()
            self.assertIsNone(self.send("Stop"))
            self.assertEqual({x.args[0] for x in snap.call_args_list}, {self.repo})

    def test_cancel_does_not_reopen_on_another_hint(self):
        self.send("UserPromptSubmit")
        self.before('cd "projects/first repo"; echo change > x')
        (self.repo/"x").touch()
        self.send("Interrupt")
        self.before('cd projects/other')
        (self.other/"y").touch()
        self.assertIsNone(self.send("Stop"))

    def test_git_inspection_options_do_not_promote_a_peer_to_writer(self):
        for i, flags in enumerate(("--no-pager -C projects/other",
                                   "-C projects/other --no-optional-locks",
                                   "-c color.ui=false -C projects/other --no-pager")):
            with self.subTest(flags=flags):
                key = str(i)
                self.send("UserPromptSubmit", session_id=key)
                self.before("git "+flags+" status --short", session_id=key)
                self.before('cd "projects/first repo"; echo change > x', session_id=key)
                (self.repo/"x").write_text(key)
                (self.other/"letter").write_text(key)
                reason = self.send("Stop", session_id=key)
                self.assertIn("projects/first repo/x",reason)
                self.assertNotIn("other/letter",reason)
                self.send("UserPromptSubmit",session_id=key,turn_id="next")
                self.assertNotIsInstance(self.send("Stop",session_id=key,turn_id="next"),str)
                self.send("UserPromptSubmit",session_id=key,turn_id="retry",prompt="[assurance retry]")
                self.assertNotIn("other/letter",self.send("Stop",session_id=key,turn_id="retry"))

    def test_late_edit_in_an_equally_active_checkout_survives_review_interruption(self):
        for i, end in enumerate(("replace", "Interrupt", "Stop")):
            with self.subTest(end=end):
                self.send("UserPromptSubmit",session_id=end)
                def both(turn):
                    for hint in ("projects/first repo","projects/other"):
                        self.before(f'cd "{hint}" && make',session_id=end,turn_id=turn)
                both("t")
                (self.repo/"active").write_text(str(i))
                reason = self.send("Stop",session_id=end)
                self.assertIn("first repo/active",reason)
                self.assertNotIn("other/late",reason)
                (self.other/"late").write_text(str(i))
                if end != "replace":
                    self.assertIsNone(self.send(end,session_id=end,stop_hook_active=True))
                self.send("UserPromptSubmit",session_id=end,turn_id="next")
                both("next")
                fresh = self.send("Stop",session_id=end,turn_id="next")
                for path in ("first repo/active","other/late"):
                    self.assertIn(path,fresh)

    def test_reference_scan_race_preserves_earliest_snapshot(self):
        from assurance import continuity
        self.send("UserPromptSubmit")
        self.before("make -C projects/other")
        self.before('cd "projects/first repo"; echo change > x')
        (self.repo/"x").touch()
        (self.other/"letter").touch()
        original = workspace.snapshot
        def racing(repo, *args, **kw):
            if repo == self.other:
                raise ValueError("file changed while reading")
            return original(repo, *args, **kw)
        with patch.object(workspace,"snapshot",side_effect=racing):
            reason = self.send("Stop")
            self.assertIn("projects/first repo/x",reason)
            self.assertNotIn("other/letter",reason)
            self.assertEqual({row["name"] for _,row in continuity.entries(self.data)},
                             {"projects/first repo", "projects/other"})
        self.send("UserPromptSubmit",turn_id="next",prompt="[assurance retry]")
        self.assertIn("other/letter",self.send("Stop",turn_id="next"))

    def test_indirect_replacement_never_traversed(self):
        for session in ("looked", "worked"):
            self.send("UserPromptSubmit", session_id=session)
            self.before('cd "projects/first repo" && ' + ("ls" if session == "looked" else "make"), session_id=session)
        self.repo.rename(self.repo.with_name("moved"))
        try:
            self.repo.symlink_to(self.outside, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        with patch.object(workspace, "inventory", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "missing workspace"):
                self.send("Stop", session_id="worked")
            self.assertIsNone(self.send("Stop", session_id="looked"))

    def test_git_worktree_instead_of_reference_checkout(self):
        subprocess.run([self.git, "-C", str(self.other), "-c", "user.name=Test", "-c",
                        "user.email=t@example.com", "commit", "--allow-empty", "-qm", "root"], check=True)
        linked = self.home / "projects" / "linked"
        subprocess.run([self.git, "-C", str(self.other), "worktree", "add",
                        "--detach", "-q", str(linked)], check=True)
        self.send("UserPromptSubmit")
        self.before("cd ~/projects/other; ls")
        self.before("cd ~/projects/linked; echo first > file")
        (linked/"file").touch()
        self.send("UserPromptSubmit", prompt="another message")
        self.before("cd ~/projects/linked; ls")
        reason = self.send("Stop")
        self.assertIn("projects/linked/file", reason)
        self.assertNotIn("projects/other", reason)
